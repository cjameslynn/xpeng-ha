"""登录会话与 token 生命周期。

三套凭据（仓库实测）：
  accessToken   ~2.5 h   业务接口与申请 MQTT 凭据
  refreshToken  90 天    换新 accessToken（响应是 WEEB 信封，不可直接当 token 用）
  MQTT 凭据     7 天     全部车控

续期链路：refreshToken → /sso/app/v3/token/refresh → WEEB 信封 → 当次密钥池解开
→ 新的 accessToken + refreshToken。

只有 refresh 明确返回 1201xxxx（认证/令牌拒收码）才要求重新登录；
超时、网络抖动等瞬时故障保留当前登录态。
"""
from __future__ import annotations

import logging
import time

from .api import XpengApi, XpengApiError, unwrap_jwt
from .const import HOST_BIZ

_LOGGER = logging.getLogger(__name__)

CODE_OK = 200
CODE_TOKEN_EXPIRED = 12010101
PATH_TOKEN_REFRESH = "/sso/app/v3/token/refresh"


class Session:
    """一次登录的完整会话。"""

    def __init__(self, api: XpengApi, uid: str):
        self.api = api
        self.uid = str(uid)
        self.access_token: str | None = None
        self.refresh_token: str | None = None
        self.expires_at: float = 0.0
        self.refresh_expires_at: float = 0.0

    # -- 状态判定 ---------------------------------------------------------

    def needs_refresh(self, margin: float = 600.0) -> bool:
        """accessToken 建议过期时刻前 margin 秒就该续期。"""
        return self.access_token is not None and time.time() >= self.expires_at - margin

    def refresh_expired(self) -> bool:
        return self.refresh_token is None or time.time() >= self.refresh_expires_at

    # -- 续期 -------------------------------------------------------------

    def refresh(self) -> None:
        """用 refreshToken 换一对新 token。

        响应里的信封只能用**本次请求**的密钥池解开，api.post 已把池一并返回。
        """
        if not self.refresh_token:
            raise XpengApiError(0, "没有 refreshToken，需要重新配置", PATH_TOKEN_REFRESH)
        res = self.api.post(
            HOST_BIZ,
            PATH_TOKEN_REFRESH,
            "{}",
            uid=self.uid,
            refresh_token=self.refresh_token,
            key_index=7,
        )
        j = res["json"]
        if j.get("code") != CODE_OK:
            raise XpengApiError(j.get("code", -1), j.get("desc", ""), PATH_TOKEN_REFRESH)
        d = j["data"]
        pool = res["pool"]
        now = time.time()
        self.access_token = unwrap_jwt(d["accessToken"], pool)
        self.refresh_token = unwrap_jwt(d["refreshToken"], pool)
        if not self.access_token.startswith("eyJ"):
            raise XpengApiError(0, "refresh ????? accessToken ?? JWT", PATH_TOKEN_REFRESH)
        self.expires_at = now + float(d.get("expiresIn", 7200))
        self.refresh_expires_at = now + float(d.get("refreshExpiresIn", 90 * 86400))
        _LOGGER.info("token 续期成功，新 accessToken 尾=%s", self.access_token[-12:])

    # -- 序列化 -----------------------------------------------------------

    def to_dict(self) -> dict:
        return {
            "uid": self.uid,
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_at": self.expires_at,
            "refresh_expires_at": self.refresh_expires_at,
        }

    @classmethod
    def from_dict(cls, api: XpengApi, d: dict) -> "Session":
        s = cls(api, str(d.get("uid", "0")))
        s.access_token = d.get("access_token")
        s.refresh_token = d.get("refresh_token")
        s.expires_at = float(d.get("expires_at", 0))
        s.refresh_expires_at = float(d.get("refresh_expires_at", 0))
        return s


def is_relogin_required(err: Exception) -> bool:
    """续期失败后的处置：只有 refresh 接口明确返回 1201xxxx 才要求重新登录。"""
    if not isinstance(err, XpengApiError):
        return False
    if err.path != PATH_TOKEN_REFRESH:
        return False
    return 12010000 <= err.code < 12020000


def load_tokens_from_files(at_path: str, rt_path: str) -> tuple[str, str]:
    """从仓库 work/live/ 落盘的 token 文件读取。

    文件里是 968 B JWT（登录/续期响应已解开信封后的值）。
    """
    at = open(at_path, encoding="utf-8").read().strip()
    rt = open(rt_path, encoding="utf-8").read().strip()
    if not at.startswith("eyJ") or not rt.startswith("eyJ"):
        raise ValueError(
            "token 文件内容不是 JWT（eyJ 开头）。如果是旧版本落盘的 WEEB 信封，"
            "请在手机上重新登录一次并用 unseal-token.py --save 重新导出。"
        )
    return at, rt