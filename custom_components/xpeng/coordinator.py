"""数据协调器：车辆列表、状态缓存、MQTT 保活、token 续期。

职责：
1. 启动时拉车辆列表（``/biz/v5/vehicle/v2/myVehicles``），建每车一个 coordinator；
2. 每车一条 MQTT 长连接（凭据按需签发、失效自动重签）；
3. ``st=19`` 全量查询 + 车辆主动推送按子域合并进状态缓存；
4. accessToken 到期前用 refreshToken 续期（90 天滑动）；
5. 迟到/重放旧快照按「ttcc 越旧越丢」策略过滤（teardown §5.4 实测）。
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from .api import XpengApi, XpengApiError
from .mqtt import XpengMqtt, XpengMqttError, merge_status
from .session import Session, is_relogin_required

_LOGGER = logging.getLogger(__name__)


class XpengVehicle:
    """一辆车的运行时状态。"""

    def __init__(self, data: dict, coordinator: "XpengDataCoordinator"):
        self.raw: dict = data
        self.coordinator = coordinator
        self.vin: str = data["vin"]
        self.plate_no: str = data.get("plateNo") or ""
        self.vehicle_type_code: str = data.get("vehicleTypeCode") or ""
        self.vehicle_type_name: str = data.get("vehicleTypeName") or ""
        self.total_mileage: float = data.get("totalMileage") or 0
        # 能力表：决定哪些控件可见，不要硬编码（vehicles.ts 注释）
        self.functions: dict = data.get("function") or {}
        # 状态缓存（st=19 的 msg_content：instant/interval/…）
        self.status: dict = {}
        self.status_ts: float = 0.0
        self.mqtt: XpengMqtt | None = None
        self._last_ttcc: int = 0

    # -- 状态读取 -----------------------------------------------------------


    @property
    def name(self) -> str:
        """Vehicle display name."""
        return self.plate_no or self.vehicle_type_name or self.vin[-6:]

    @property
    def model(self) -> str:
        """Vehicle model name."""
        return self.vehicle_type_name or "XPeng"


    async def send_command(self, vin: str, command: str, **kwargs) -> dict:
        """Route a high-level command to the vehicle's send method."""
        veh = self.vehicles.get(vin)
        if not veh:
            raise ValueError(f"Vehicle {vin} not found")
        # Map high-level command names to MQTT payloads
        # This is a simplified mapping; real implementation would use const.py
        cmd_map = {
            "lock": ({"action": 1}, 9),
            "unlock": ({"action": 0}, 9),
            "sentry_on": ({"action": 2, "settings": [{"code": 1, "value": 1}]}, 8),
            "sentry_off": ({"action": 2, "settings": [{"code": 1, "value": 0}]}, 8),
            "sunshade_open": ({"cv": 1}, 12),
            "sunshade_close": ({"cv": 0}, 12),
            "windows_open": ({"cv": 2}, 12),
            "windows_close": ({"cv": 1}, 12),
            "ac_on": ({"ct": 1}, 3),
            "ac_off": ({"ct": 2}, 3),
            "ac_cool": ({"ct": 1, "cv": 6}, 3),
            "ac_heat": ({"ct": 1, "cv": 8}, 3),
        }
        if command not in cmd_map:
            raise ValueError(f"Unknown command: {command}")
        msg_content, service_type = cmd_map[command]
        # Apply any extra kwargs
        msg_content.update(kwargs)
        return await veh.send(msg_content, service_type)
    @property
    def data(self) -> dict:
        """Return current status snapshot."""
        return self.status
    def get(self, *path: str, default: Any = None) -> Any:
        """按子域路径取状态字段，如 get('instant','door','driver_door_lock_st')。"""
        node: Any = self.status
        for key in path:
            if not isinstance(node, dict):
                return default
            node = node.get(key)
            if node is None:
                return default
        return node

    @property
    def is_online(self) -> bool:
        return self.mqtt is not None and self.mqtt.connected

    # -- 状态更新 -----------------------------------------------------------

    def apply_status(self, msg_content: dict) -> None:
        """合并一份 st=19 报文（全量回执或增量推送）。

        旧快照过滤：车辆重放的旧帧 ttcc 较小（teardown §5.4 实测 331 < 0 的
        旧快照盖回旧值案例），仅当 ttcc 不小于已见值才接受。
        """
        ttcc = msg_content.get("ttcc")
        if isinstance(ttcc, (int, float)):
            if ttcc < self._last_ttcc:
                _LOGGER.debug(
                    "丢弃旧快照 ttcc=%s < 已见 %s（%s）", ttcc, self._last_ttcc, self.vin
                )
                return
            self._last_ttcc = int(ttcc)
        self.status = merge_status(self.status, msg_content)
        self.status_ts = time.time()
        # 车辆列表里的总里程也随状态刷新（odometer.total_mileage 更常新）
        odom = self.get("instant", "odometer", "total_mileage")
        if isinstance(odom, (int, float)) and odom > 0:
            self.total_mileage = float(odom)

    # -- MQTT ---------------------------------------------------------------

    async def ensure_mqtt(self) -> None:
        """确保 MQTT 已连接；凭据失效自动重签一次。"""
        if self.mqtt is not None and self.mqtt.connected:
            return
        creds = await self.coordinator.get_mqtt_credentials(self)
        loop = self.coordinator.loop
        self.mqtt = XpengMqtt(self.coordinator.session.uid, loop)
        try:
            await self.mqtt.connect(creds, on_message=self._on_push)
        except XpengMqttError:
            # 凭据可能已作废（AT 会话失效连坐），重签一次再试
            _LOGGER.info("MQTT 凭据失效，重新签发（%s）", self.vin)
            creds = await self.coordinator.get_mqtt_credentials(self, force=True)
            self.mqtt = XpengMqtt(self.coordinator.session.uid, loop)
            await self.mqtt.connect(creds, on_message=self._on_push)

    async def _on_push(self, payload: dict) -> None:
        """车辆主动推送的 st=19 增量状态。"""
        mc = payload.get("msg_content")
        if not isinstance(mc, dict) or "instant" not in mc:
            return
        self.apply_status(mc)
        self.coordinator.async_update_listeners()

    async def send(self, msg_content: dict, service_type: int, timeout: float = 15) -> dict:
        """下发指令：确保连接 → 发送 → 等回执 → 合并回执字段进缓存。"""
        await self.ensure_mqtt()
        assert self.mqtt is not None
        reply = await self.mqtt.send_command(msg_content, service_type, self.vin, timeout)
        code = (reply.get("msg_content") or {}).get("code")
        if code not in (200, None):
            raise XpengMqttError(f"车端拒绝（code={code}）: {str(reply)[:200]}")
        # 回执只含动作相关字段，按子域合并（不能整体替换）
        mc = reply.get("msg_content") or {}
        flat = {k: v for k, v in mc.items() if k not in ("code", "msg_ref", "msg_id")}
        if flat:
            self.status = merge_status(self.status, {"instant": {"_reply": flat}})
            # _reply 只是暂存位，实体直接读回执更直接；清掉避免污染
            instant = self.status.get("instant") or {}
            instant.pop("_reply", None)
        self.coordinator.async_update_listeners()
        return reply


class XpengDataCoordinator:
    """集成级协调器：一个账号、多辆车。"""

    def __init__(self, hass, api: XpengApi, session: Session, loop: asyncio.AbstractEventLoop):
        self.hass = hass
        self.api = api
        self.session = session
        self.loop = loop
        self.vehicles: dict[str, XpengVehicle] = {}
        self._update_listeners: list = []
        self._token_task: asyncio.Task | None = None

    # -- 启动 ----------------------------------------------------------------



    async def send_command(self, vin: str, command: str, **kwargs) -> dict:
        """Route a high-level command to the vehicle's send method."""
        veh = self.vehicles.get(vin)
        if not veh:
            raise ValueError(f"Vehicle {vin} not found")
        # Map high-level command names to MQTT payloads
        # This is a simplified mapping; real implementation would use const.py
        cmd_map = {
            "lock": ({"action": 1}, 9),
            "unlock": ({"action": 0}, 9),
            "sentry_on": ({"action": 2, "settings": [{"code": 1, "value": 1}]}, 8),
            "sentry_off": ({"action": 2, "settings": [{"code": 1, "value": 0}]}, 8),
            "sunshade_open": ({"cv": 1}, 12),
            "sunshade_close": ({"cv": 0}, 12),
            "windows_open": ({"cv": 2}, 12),
            "windows_close": ({"cv": 1}, 12),
            "ac_on": ({"ct": 1}, 3),
            "ac_off": ({"ct": 2}, 3),
            "ac_cool": ({"ct": 1, "cv": 6}, 3),
            "ac_heat": ({"ct": 1, "cv": 8}, 3),
        }
        if command not in cmd_map:
            raise ValueError(f"Unknown command: {command}")
        msg_content, service_type = cmd_map[command]
        # Apply any extra kwargs
        msg_content.update(kwargs)
        return await veh.send(msg_content, service_type)
    @property
    def data(self) -> dict:
        """Return vehicle data keyed by VIN for platform access."""
        return {vin: veh.data for vin, veh in self.vehicles.items()}
    async def async_setup(self) -> None:
        """拉车辆列表 + 起 token 保活任务。"""
        await self._fetch_vehicles()
        self._token_task = asyncio.ensure_future(self._token_keepalive(), loop=self.loop)

    async def async_shutdown(self) -> None:
        if self._token_task:
            self._token_task.cancel()
        for v in self.vehicles.values():
            if v.mqtt:
                await v.mqtt.disconnect()

    # -- 车辆列表 -------------------------------------------------------------

    async def _fetch_vehicles(self) -> None:
        def _call():
            return self.api.call(
                "/biz/v5/vehicle/v2/myVehicles",
                body={},
                uid=self.session.uid,
                access_token=self.session.access_token,
            )

        res = await asyncio.get_running_loop().run_in_executor(None, _call)
        data = res.get("data") or []
        if isinstance(data, dict):
            data = data.get("vehicles") or data.get("list") or []
        for item in data:
            vin = item.get("vin")
            if not vin:
                continue
            veh = XpengVehicle(item, self)
            self.vehicles[vin] = veh
        _LOGGER.info("加载 %d 辆车", len(self.vehicles))

    @property
    def vehicle_list(self) -> list[XpengVehicle]:
        return list(self.vehicles.values())

    # -- token 保活 -----------------------------------------------------------

    async def _token_keepalive(self) -> None:
        """每 30 分钟检查一次，accessToken 临期就续。"""
        while True:
            try:
                await asyncio.sleep(1800)
                if self.session.needs_refresh():
                    def _refresh():
                        self.session.refresh()

                    await asyncio.get_running_loop().run_in_executor(None, _refresh)
                    _LOGGER.info("accessToken 已续期")
            except asyncio.CancelledError:
                return
            except Exception as e:  # noqa: BLE001
                if is_relogin_required(e):
                    _LOGGER.error("refreshToken 已失效，需要重新配置集成: %s", e)
                    self.async_set_reauth()
                    return
                _LOGGER.warning("token 续期失败（保留当前会话）: %s", e)

    def async_set_reauth(self) -> None:
        from homeassistant.helpers import issue_registry as ir

        ir.async_create_issue(
            self.hass,
            "xpeng",
            "relogin",
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key="relogin",
        )

    # -- MQTT 凭据 -------------------------------------------------------------

    async def get_mqtt_credentials(self, vehicle: XpengVehicle, force: bool = False) -> dict:
        """取 MQTT 凭据（缓存到 HA 存储；7 天上限，AT 失效即作废）。"""
        from homeassistant.helpers import storage

        store = storage.Store(self.hass, 1, "xpeng_mqtt_creds")
        saved = await store.async_load() or {}
        key = f"{self.session.uid}:{vehicle.vin}"
        entry = saved.get(key)
        now_ms = time.time() * 1000
        if (
            not force
            and entry
            and entry.get("password")
            and entry.get("expireTime", 0) > now_ms + 86_400_000
        ):
            return entry

        def _call():
            return self.api.call(
                "/biz/v5/mqtt/createMqttAccount/app",
                body={},
                uid=self.session.uid,
                access_token=self.session.access_token,
            )

        res = await asyncio.get_running_loop().run_in_executor(None, _call)
        creds = res["data"]
        saved[key] = creds
        await store.async_save(saved)
        return creds

    # -- 状态查询与监听 -----------------------------------------------------------

    async def async_refresh_status(self, vehicle: XpengVehicle) -> None:
        """主动 st=19 全量查询。"""
        await vehicle.ensure_mqtt()
        assert vehicle.mqtt is not None
        mc = await vehicle.mqtt.query_status(vehicle.vin)
        vehicle.apply_status(mc)
        self.async_update_listeners()

    def async_add_update_listener(self, listener) -> None:
        self._update_listeners.append(listener)

    def async_update_listeners(self) -> None:
        for listener in self._update_listeners:
            try:
                self.hass.async_add_executor_job(listener)
            except Exception:  # noqa: BLE001
                _LOGGER.exception("状态更新监听器异常")