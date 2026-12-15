"""MQTT 车控通道封装。

协议要点（仓库 teardown §5.2–§5.5 实测）：
- 凭据由 ``POST /biz/v5/mqtt/createMqttAccount/app`` 签发（7 天上限，
  但 AT 失效后凭据立即作废——``expireTime`` 只是上限不是保证）；
- broker 只校验 username/password，clientId 任意 → 用独立后缀不会把官方 App 挤下线；
- 上行 ``Xmart/Send/User/<uid>``，下行回执/推送 ``Xmart/Msg/User/<uid>``；
- ``msg_content`` 必须是 JSON 字段（字符串拼接格式车辆端解析失败、零回执）；
- 回执带 ``msg_ref`` 与请求 ``msg_id`` 配对；车辆还会主动推 ``st=19`` 增量状态，
  ``msg_ref`` 与我们的请求配对不上，按子域合并进缓存；
- 迟到/重放的旧快照（``ttcc`` 非 0 的旧帧）会盖回旧值，必须按
  「收到即最新」丢弃策略处理（见 coordinator）。

paho 客户端跑在自带线程里，通过 ``asyncio.run_coroutine_threadsafe`` 把
消息投递回 HA 的事件循环。
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import ssl
import threading
import time
from typing import Any, Callable, Coroutine

import paho.mqtt.client as mqtt

from .const import (
    CMD_TIMEOUT,
    MSG_TYPE_REQUEST,
    MSG_TYPE_REPLY,
    MQTT_CLIENT_SUFFIX,
    PROTOCOL_VER,
    QUERY_EXTRA,
    ST_VEHICLE_STATE,
    STATUS_TIMEOUT,
    TOPIC_MSG,
    TOPIC_SEND,
)

_LOGGER = logging.getLogger(__name__)

MessageHandler = Callable[[dict], Coroutine[Any, Any, None]]


class XpengMqttError(Exception):
    """MQTT 层错误：连接失败、凭据失效、指令超时。"""


class XpengMqtt:
    """一条到小鹏 broker 的长连接。

    用法::

        m = XpengMqtt(uid, loop)
        await m.connect(creds, on_message)
        await m.send_command({"cmd_type": 1}, service_type=9)
        await m.disconnect()
    """

    def __init__(self, uid: str, loop: asyncio.AbstractEventLoop):
        self.uid = str(uid)
        self.loop = loop
        self._client: mqtt.Client | None = None
        self._on_message: MessageHandler | None = None
        # msg_id -> Future[dict]：请求/回执配对
        self._pending: dict[str, asyncio.Future] = {}
        self._lock = threading.Lock()
        self.connected = False

    # -- 连接管理 ----------------------------------------------------------

    def _full_client_id(self, base_client_id: str) -> str:
        """官方格式 ``xmart:app:<uid>:<deviceId>``，尾部换成我们的包名。

        broker 只校验 username/password（§5.2），换后缀可连且不会挤掉 App。
        """
        parts = base_client_id.split(":")
        if len(parts) >= 4:
            parts[-1] = MQTT_CLIENT_SUFFIX
            return ":".join(parts)
        return f"{base_client_id}:{MQTT_CLIENT_SUFFIX}"

    async def connect(self, creds: dict, on_message: MessageHandler | None = None) -> None:
        """建立连接；凭据失效（rc=5 Not authorized）时抛 XpengMqttError。"""
        self._on_message = on_message
        host, port = creds["serverSsl"].split(":")
        client_id = self._full_client_id(creds["clientId"])

        client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=client_id,
            protocol=mqtt.MQTTv311,
        )
        client.username_pw_set(creds["username"], creds["password"])
        client.tls_set(cert_reqs=ssl.CERT_NONE)
        client.tls_insecure_set(True)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message_raw

        result: dict = {"rc": None}

        def _do_connect():
            try:
                client.connect(host, int(port), keepalive=60)
                client.loop_start()
            except Exception as e:  # noqa: BLE001
                result["error"] = e

        await asyncio.get_running_loop().run_in_executor(None, _do_connect)

        # 等 CONNACK（最多 10 秒）
        for _ in range(100):
            if result.get("rc") is not None:
                break
            await asyncio.sleep(0.1)
        rc = result.get("rc")
        if result.get("error"):
            raise XpengMqttError(f"MQTT 连接异常: {result['error']}") from result["error"]
        if rc != 0:
            try:
                client.loop_stop()
                client.disconnect()
            except Exception:  # noqa: BLE001
                pass
            raise XpengMqttError(
                f"MQTT 连接被拒 rc={rc}（凭据可能已随 accessToken 会话失效，需重新签发）"
            )
        self._client = client
        self.connected = True
        # 订阅下行：回执 + 车辆主动推送
        client.subscribe(TOPIC_MSG.format(uid=self.uid), qos=1)
        client.subscribe(TOPIC_MSG.format(uid=self.uid) + "/#", qos=1)
        _LOGGER.info("MQTT 已连接 %s（uid=%s）", creds["serverSsl"], self.uid)

    async def disconnect(self) -> None:
        self.connected = False
        if self._client is None:
            return

        def _stop():
            try:
                self._client.loop_stop()
                self._client.disconnect()
            except Exception:  # noqa: BLE001
                pass

        await asyncio.get_running_loop().run_in_executor(None, _stop)
        self._client = None

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        self._connect_rc = getattr(reason_code, "value", reason_code)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None):
        self.connected = False
        rc = getattr(reason_code, "value", reason_code)
        if rc not in (0, None):
            _LOGGER.warning("MQTT 断开 rc=%s", rc)

    # -- 消息分发 ----------------------------------------------------------

    def _on_message_raw(self, client, userdata, msg):
        """paho 线程回调：解析 JSON 后投递回事件循环。"""
        try:
            payload = json.loads(msg.payload.decode("utf-8", "replace"))
        except (ValueError, UnicodeDecodeError):
            _LOGGER.debug("MQTT 收到非 JSON 报文，忽略: %r", msg.payload[:100])
            return
        self.loop.call_soon_threadsafe(self._dispatch, payload)

    def _dispatch(self, payload: dict) -> None:
        """在事件循环里：先配对待定回执，再交给上层 handler。"""
        msg_id = str(payload.get("msg_id") or "")
        msg_ref = str(payload.get("msg_ref") or "")
        with self._lock:
            fut = self._pending.pop(msg_ref, None) if msg_ref else None
        if fut is not None and not fut.done():
            fut.set_result(payload)
            return
        # 配对不上：主动推送（车辆状态增量）或无关消息，交上层合并
        if self._on_message is not None:
            try:
                coro = self._on_message(payload)
                task = asyncio.ensure_future(coro, loop=self.loop)
                task.add_done_callback(self._log_handler_error)
            except Exception:  # noqa: BLE001
                _LOGGER.exception("MQTT 消息处理协程创建失败")

    @staticmethod
    def _log_handler_error(task: asyncio.Future) -> None:
        if task.cancelled():
            return
        exc = task.exception()
        if exc:
            _LOGGER.error("MQTT 消息处理失败: %s", exc)

    # -- 报文构造与收发 ------------------------------------------------------

    @staticmethod
    def build_msg_id(uid: str) -> str:
        """``10`` + uid + 毫秒时间戳(13) + 2 位随机 = 25 位（§5.4）。"""
        return (
            "10"
            + str(uid)
            + str(int(time.time() * 1000))
            + f"{random.randint(10, 99)}"
        )

    def _build_payload(self, msg_content: dict, service_type: int, msg_id: str) -> str:
        return json.dumps(
            {
                "protocol_ver": PROTOCOL_VER,
                "msg_id": msg_id,
                "target_id": None,  # 由调用方填 VIN（send_command 参数）
                "service_type": service_type,
                "msg_type": MSG_TYPE_REQUEST,
                "msg_content": msg_content,
            },
            separators=(",", ":"),
        )

    async def _request(
        self, msg_content: dict, service_type: int, timeout: float, vin: str | None = None
    ) -> dict:
        """发一条请求并等待回执（msg_ref 配对）。"""
        if self._client is None or not self.connected:
            raise XpengMqttError("MQTT 未连接")
        msg_id = self.build_msg_id(self.uid)
        content = dict(msg_content)
        if vin:
            content.setdefault("target_id", vin)
        payload = json.dumps(
            {
                "protocol_ver": PROTOCOL_VER,
                "msg_id": msg_id,
                "target_id": vin or "",
                "service_type": service_type,
                "msg_type": MSG_TYPE_REQUEST,
                "msg_content": content,
            },
            separators=(",", ":"),
        )
        fut: asyncio.Future = self.loop.create_future()
        with self._lock:
            self._pending[msg_id] = fut
        info = self._client.publish(TOPIC_SEND.format(uid=self.uid), payload, qos=1)
        try:
            await asyncio.wait_for(
                asyncio.shield(fut) if False else fut, timeout=timeout
            )
        except asyncio.TimeoutError:
            with self._lock:
                self._pending.pop(msg_id, None)
            raise XpengMqttError(
                f"指令等待回执超时（service_type={service_type} msg_id={msg_id}）"
            ) from None
        finally:
            _ = info  # paho 的 publish 句柄，qos1 由库重发
        return fut.result() if fut.done() else await fut

    async def send_command(
        self, msg_content: dict, service_type: int, vin: str, timeout: float = CMD_TIMEOUT
    ) -> dict:
        """下发车控指令并等待回执。

        回执 ``msg_content`` 只含该动作涉及的字段（如开遮阳帘只回遮阳帘位置），
        不含 ``instant``——不要把这种回执当全量状态。
        """
        content = dict(msg_content)
        return await self._request(content, service_type, timeout, vin=vin)

    async def query_status(self, vin: str, timeout: float = STATUS_TIMEOUT) -> dict:
        """st=19 / ct=2 查询全车状态（只读、80+ 字段、无需车辆上电）。

        回执把整包状态直接放 ``msg_content`` 顶层（判据：有 ``instant``）。
        """
        content = {"cmd_type": 2, **QUERY_EXTRA}
        reply = await self._request(content, ST_VEHICLE_STATE, timeout, vin=vin)
        mc = reply.get("msg_content") or {}
        if "instant" not in mc:
            raise XpengMqttError(f"st=19 回执不含 instant: {str(reply)[:200]}")
        return mc


def merge_status(current: dict | None, incoming: dict) -> dict:
    """按子域合并状态增量。

    车辆主动推送只带变化的子域（开遮阳帘时只有 ``window``），直接替换会清空
    其它子域；这里逐子域 update。返回合并后的完整状态字典。
    """
    merged = dict(current) if current else {}
    for key, value in incoming.items():
        if key in ("instant", "interval") and isinstance(value, dict):
            sub = dict(merged.get(key) or {})
            for sub_key, sub_value in value.items():
                if isinstance(sub_value, dict) and isinstance(sub.get(sub_key), dict):
                    merged_sub = dict(sub[sub_key])
                    merged_sub.update(sub_value)
                    sub[sub_key] = merged_sub
                else:
                    sub[sub_key] = sub_value
            merged[key] = sub
        else:
            merged[key] = value
    return merged