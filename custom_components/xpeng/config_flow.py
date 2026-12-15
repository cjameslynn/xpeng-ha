"""Config flow for XPeng integration."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .api import XpengApi, XpengApiError, unwrap_jwt, unwrap_json
from .session import Session

_LOGGER = logging.getLogger(__name__)

# 易盾验证码 ID（来自官方 App 运行时内存，2026-10-31 取证）
CAPTCHA_ID = "f6c14777879d4a75b683b29be6709db6"
SMS_TYPE = "11"  # 登录场景
SECOND_DRAG_SCENE = "LGN"  # 第二道滑块场景

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required("mobile"): str,
        vol.Optional("validate_send"): str,  # 发码滑块票据（可选，不给则复用 App 会话）
        vol.Optional("xid"): str,  # 官方 App 发码会话的 XP-Xid（可选）
    }
)


class _NeedSecondSlider(Exception):
    """内部信号：需要第二道滑块。"""
    pass


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for XPeng."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize flow."""
        self._mobile: str | None = None
        self._xid: str | None = None
        self._api: XpengApi | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle the initial step: mobile + optional slider ticket."""
        errors: dict[str, str] = {}

        if user_input is not None:
            self._mobile = user_input["mobile"]
            validate = user_input.get("validate_send")
            xid = user_input.get("xid")

            # 创建 API 实例（需要 device_id，这里用 mobile 派生一个稳定的）
            device_id = hashlib.md5(f"ha-xpeng-{self._mobile}".encode()).hexdigest()
            self._api = XpengApi(device_id)

            try:
                if xid:
                    # 复用官方 App 的发码会话
                    self._xid = xid
                    return await self.async_step_code()
                elif validate:
                    # 有滑块票据，走完整发码流程
                    self._xid = await self._send_code_with_slider(validate)
                    return await self.async_step_code()
                else:
                    errors["base"] = "need_xid_or_validate"
            except _NeedSecondSlider:
                return await self.async_step_slider()
            except Exception as err:
                _LOGGER.exception("Login step failed: %s", err)
                errors["base"] = "login_failed"

        return self.async_show_form(
            step_id="user",
            data_schema=STEP_USER_DATA_SCHEMA,
            errors=errors,
        )

    async def async_step_code(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle SMS code verification."""
        errors: dict[str, str] = {}

        if user_input is not None:
            code = user_input["code"]
            try:
                # 校验验证码
                await self._verify_code(code)
                # 换 token（可能需要第二道滑块）
                session = await self._finish_login()
                return self.async_create_entry(
                    title=f"XPeng {self._mobile}",
                    data={
                        "mobile": self._mobile,
                        "access_token": session.access_token,
                        "refresh_token": session.refresh_token,
                        "uid": session.uid,
                    },
                )
            except _NeedSecondSlider:
                return await self.async_step_slider()
            except Exception as err:
                _LOGGER.exception("Code verification failed: %s", err)
                errors["base"] = "code_failed"

        return self.async_show_form(
            step_id="code",
            data_schema=vol.Schema({vol.Required("code"): str}),
            errors=errors,
        )

    async def async_step_slider(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle second slider (LGN scene)."""
        errors: dict[str, str] = {}

        if user_input is not None:
            validate = user_input["validate"]
            try:
                session = await self._finish_login_with_slider(validate)
                return self.async_create_entry(
                    title=f"XPeng {self._mobile}",
                    data={
                        "mobile": self._mobile,
                        "access_token": session.access_token,
                        "refresh_token": session.refresh_token,
                        "uid": session.uid,
                    },
                )
            except Exception as err:
                _LOGGER.exception("Second slider failed: %s", err)
                errors["base"] = "slider_failed"

        return self.async_show_form(
            step_id="slider",
            data_schema=vol.Schema({vol.Required("validate"): str}),
            errors=errors,
        )

    # -- 内部方法 ------------------------------------------------------------

    async def _send_code_with_slider(self, validate: str) -> str:
        """发码：先建会话，过滑块，再发码。返回 xid。"""
        # 1. 建会话（预期 12040101，但 cookie 会下发）
        body = json.dumps({"mobile": self._mobile, "smsType": SMS_TYPE}, separators=(",", ":"))
        first = await self._api.post_uc("/verification/app/v5/sms/code", body, key_index=3)
        xid = self._extract_xid(first)
        if not xid:
            raise HomeAssistantError("发码接口没有下发 XP-Xid，无法建立会话")

        # 2. 校验滑块票据
        drag_body = json.dumps({
            "sceneType": "SMS",
            "mobile": self._mobile,
            "captchaId": CAPTCHA_ID,
            "validate": validate,
        }, separators=(",", ":"))
        drag = await self._api.post_uc("/verification/app/v3/drag/validate", drag_body, key_index=3, xid=xid)
        if drag["json"].get("code") != 200 or not drag["json"].get("data", {}).get("valid"):
            raise HomeAssistantError("滑块票据未通过（只能用一次）")

        # 3. 同一会话发码
        sent = await self._api.post_uc("/verification/app/v5/sms/code", body, key_index=3, xid=xid)
        if sent["json"].get("code") != 200:
            raise HomeAssistantError(f"发码失败: {sent['json'].get('code')} {sent['json'].get('desc', '')}")
        return self._extract_xid(sent) or xid

    async def _verify_code(self, code: str) -> None:
        """校验验证码。"""
        body = json.dumps({"mobile": self._mobile, "smsType": SMS_TYPE, "code": code}, separators=(",", ":"))
        r = await self._api.post_uc("/verification/app/v3/sms/validate", body, key_index=3, xid=self._xid)
        if r["json"].get("code") != 200:
            raise HomeAssistantError(f"验证码校验失败: {r['json'].get('code')} {r['json'].get('desc', '')}")

    async def _finish_login(self) -> Session:
        """尝试换 token；如果返回 12040101 则需要第二道滑块。"""
        body = json.dumps({
            "ext": "",
            "deviceUserName": None,
            "mobile": self._mobile,
            "deviceModel": "sdk_gphone64_arm64",
            "deviceBrand": "google",
        }, separators=(",", ":"))

        # 先试 v5
        r = await self._api.post_uc("/sso/app/v5/smsLogin", body, key_index=3, xid=self._xid)
        if r["json"].get("code") == 200:
            return self._extract_session(r)
        if r["json"].get("code") == 12040101:
            raise _NeedSecondSlider()
        if r["json"].get("code") != 200:
            # 试 v3
            r3 = await self._api.post_uc("/sso/app/v3/smsLogin", body, key_index=3, xid=self._xid)
            if r3["json"].get("code") == 200:
                return self._extract_session(r3)
            if r3["json"].get("code") == 12040101:
                raise _NeedSecondSlider()
            raise HomeAssistantError(f"登录失败: {r['json'].get('code')} {r['json'].get('desc', '')}")
        return self._extract_session(r)

    async def _finish_login_with_slider(self, validate: str) -> Session:
        """用第二道滑块票据换 token。"""
        drag_body = json.dumps({
            "sceneType": SECOND_DRAG_SCENE,
            "mobile": self._mobile,
            "captchaId": CAPTCHA_ID,
            "validate": validate,
        }, separators=(",", ":"))
        drag = await self._api.post_uc("/verification/app/v3/drag/validate", drag_body, key_index=3, xid=self._xid)
        if drag["json"].get("code") != 200 or not drag["json"].get("data", {}).get("valid"):
            raise HomeAssistantError("第二道滑块未通过")

        body = json.dumps({
            "ext": "",
            "deviceUserName": None,
            "mobile": self._mobile,
            "deviceModel": "sdk_gphone64_arm64",
            "deviceBrand": "google",
        }, separators=(",", ":"))
        # 试 v3 和 v5
        for v in (3, 5):
            r = await self._api.post_uc(f"/sso/app/v{v}/smsLogin", body, key_index=3, xid=self._xid)
            if r["json"].get("code") == 200:
                return self._extract_session(r)
        raise HomeAssistantError("滑块已通过但换 token 失败")

    def _extract_xid(self, r: dict) -> str | None:
        """从响应里提取 XP-Xid。"""
        cookies = r.get("set_cookie", [])
        for c in cookies:
            name, _, rest = c.partition("=")
            if name.strip().lower().endswith("xid"):
                return rest.split(";")[0].strip()
        return None

    def _extract_session(self, r: dict) -> Session:
        """从 smsLogin 响应里提取 token。"""
        data = r["json"].get("data", {})
        pool = r.get("pool", {})

        # 兼容两种结构：直接 accessToken 或 sData 信封
        if "sData" in data:
            inner = unwrap_json(data["sData"], pool)
        else:
            inner = data

        if not inner.get("accessToken"):
            raise HomeAssistantError(f"登录返回 200 但取不到 token：keys={list(data.keys())}")

        at = unwrap_jwt(inner["accessToken"], pool)
        rt = unwrap_jwt(inner["refreshToken"], pool)
        uid = str(inner.get("uid", ""))

        session = Session(self._api, uid)
        session.access_token = at
        session.refresh_token = rt
        return session