"""小鹏国内链路 HTTP API：双层签名 + 密钥池 + WEEB/sData 信封。

服务端认两层签名，两层都用 app secret 做 HMAC-SHA256：
- 内层 ``xpSign``：canonical 串由**请求头**决定，密文装进 ``Xp-Authorization``；
- 外层 ``Xp-Signature``：canonical 串里含 ``Xp-Authorization`` 本身。

三个必须记住的约束（仓库实测结论）：
1. 密钥池每次请求现取，不能复用（复用 → 12110009 信封解不开）；
2. ``Xp-Uid`` 必须是 token 所属账号，且在算内层签名之前设好；
3. 信封不带 ``tee_id`` 段（带了 → 12110009）。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import random
import re
import socket
import ssl
import tempfile
import time
import uuid

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .const import (
    APP_ID,
    APP_SECRET,
    BRAND,
    CLIENT_CERT_PEM,
    CLIENT_KEY_PEM,
    DEVICE_BRAND,
    DEVICE_MODEL,
    HOST_BIZ,
    HOST_UC,
    VERSION_CODE,
    APP_VERSION,
)

_LOGGER = logging.getLogger(__name__)


class XpengApiError(Exception):
    """业务层错误：``code`` 是服务端返回码，``desc`` 是它的中文描述。"""

    def __init__(self, code: int, desc: str, path: str):
        super().__init__(f"{path} 失败: {code} {desc}")
        self.code = code
        self.desc = desc
        self.path = path


# ---------------------------------------------------------------------------
# 字节工具
# ---------------------------------------------------------------------------

def _strip_pkcs7(data: bytes) -> bytes:
    p = data[-1]
    if 1 <= p <= 16 and data[-p:] == bytes([p]) * p:
        return data[:-p]
    return data


def _md5_hex(s: str) -> str:
    return hashlib.md5(s.encode()).hexdigest()


# ---------------------------------------------------------------------------
# 签名
# ---------------------------------------------------------------------------

def _canon(method: str, body: str, headers: dict) -> str:
    """签名用的 canonical 串：``METHOD & 排序后的 XP-* 头 & body 的 md5``。"""
    picked = {}
    for k, v in headers.items():
        up = k.upper()
        if up.startswith("XP-") and up != "XP-SIGNATURE":
            picked[up] = v
    tail = _md5_hex(body) if body and method in ("POST", "PUT") else ""
    return (
        method
        + "&"
        + "&".join(f"{k}={v}" for k, v in sorted(picked.items()))
        + "&"
        + tail
    )


def _client_fingerprint(device_id: str) -> str:
    return (
        f"ve={APP_VERSION};br={DEVICE_BRAND};mo={DEVICE_MODEL};st=1;sv=17;no=null;"
        f"pn=com.xiaopeng.mycarinfo;cn=gw;re=1080x2209;ma=;ro=Other;me=4.10G;"
        f"cp=0;cr=1;rvc=0;pvc=;nt=WIFI;t=0;gp=;di={device_id}"
    )


def _base_headers(device_id: str, uid: str = "0") -> dict:
    ts = int(time.time() * 1000)
    return {
        "Xp-Appid": APP_ID,
        "Xp-Brand": BRAND,
        "Xp-Client-Encoding": "None",
        "Xp-Client-Type": "1",
        "Xp-Uid": str(uid),
        "Xp-Client": _client_fingerprint(device_id),
        "Xp-Nonce": f"{ts}0001",
        "Xp-Encryption-Type": "2",
        "Xp-Tee-Version": "2",
        "appVersion": APP_VERSION,
        "versionCode": VERSION_CODE,
    }


def _build_auth(
    device_id: str,
    key_index: int,
    key: bytes,
    plain: str,
    version: int = 2,
    nonce_length: int = 36,
    ts_ms: int | None = None,
    iv: bytes | None = None,
) -> str:
    """构造 ``Xp-Authorization`` 信封。

    布局：``XA`` + ver + keyIndex + devlen + deviceId + nonceLen + 8B ts + ivLen + iv + AES-GCM 密文。
    ``tee_id`` 传空（不写 tee_len 段）——实测这是唯一能被服务端解开的形式。
    """
    ts_ms = ts_ms or int(time.time() * 1000)
    iv = iv or os.urandom(12)
    ct = AESGCM(key).encrypt(iv, plain.encode(), None)
    raw = bytearray()
    raw += b"XA"
    raw.append(version & 0xFF)
    raw.append(key_index & 0xFF)
    raw.append(len(device_id))
    raw += device_id.encode()
    raw.append(nonce_length & 0xFF)
    raw += ts_ms.to_bytes(8, "big")
    raw.append(len(iv))
    raw += iv
    raw += ct
    return base64.b64encode(bytes(raw)).decode()


def _inner_plain(
    body: str,
    headers: dict,
    access_token: str | None = None,
    refresh_token: str | None = None,
) -> tuple[str, int]:
    """组装内层明文：``UUID + base64({"xpSign":…})`` + 可选 token 后缀。"""
    xp_sign = hmac.new(
        APP_SECRET.encode(), _canon("POST", body, headers).encode(), hashlib.sha256
    ).hexdigest()
    nonce = str(uuid.uuid4())
    b64 = base64.b64encode(
        json.dumps({"xpSign": xp_sign}, separators=(",", ":")).encode()
    ).decode()
    plain = nonce + b64
    if access_token:
        plain += "&accessToken=" + access_token
    if refresh_token:
        plain += "&refreshToken=" + refresh_token
    return plain, len(nonce)


def _with_outer_signature(body: str, headers: dict) -> dict:
    """给一组头补上外层 ``Xp-Signature``。"""
    sig = hmac.new(
        APP_SECRET.encode(), _canon("POST", body, headers).encode(), hashlib.sha256
    ).hexdigest()
    out = dict(headers)
    out["Xp-Signature"] = sig
    return out


# ---------------------------------------------------------------------------
# 信封解开（服务端 → 客户端）
# ---------------------------------------------------------------------------

def unwrap_envelope(b64: str, pool: dict) -> bytes:
    """解开 WEEB/sData 信封，返回去掉 32 B 随机前缀的明文。

    keyIndex 直接就是密钥槽的槽位号，用哪把密钥由信封自己带。
    """
    raw = base64.b64decode(b64)
    if len(raw) < 60:
        raise XpengApiError(0, f"信封太短: {len(raw)} B", "unwrap")
    if raw[:2] != b"XA":
        raise XpengApiError(0, f"信封标记不是 XA: {raw[:2]!r}", "unwrap")
    key_index = raw[3]
    iv_len = raw[46]
    iv = raw[47 : 47 + iv_len]
    ct = raw[47 + iv_len :]
    key = pool.get(key_index)
    if not key:
        raise XpengApiError(0, f"keyIndex={key_index} 不在密钥池", "unwrap")
    pt = AESGCM(key).decrypt(iv, ct, None)
    return _strip_pkcs7(pt)[32:]


def unwrap_json(b64: str, pool: dict):
    return json.loads(unwrap_envelope(b64, pool).decode("utf-8", "replace"))


def unwrap_jwt(b64: str, pool: dict) -> str:
    payload = unwrap_envelope(b64, pool)
    jwt = payload.decode("utf-8", "replace")
    if not jwt.startswith("eyJ"):
        raise XpengApiError(0, f"明文不是 JWT: {jwt[:20]!r}", "unwrap")
    return jwt


# ---------------------------------------------------------------------------
# 密钥池
# ---------------------------------------------------------------------------

def _parse_key_pool(secrete_key_b64: str, device_id: str) -> dict:
    """secreteKey → {index: 16 字节 AES 密钥}。密钥是 md5(device_id) 的 AES-ECB。"""
    key = hashlib.md5(device_id.encode()).digest()
    ct = base64.b64decode(secrete_key_b64)
    dec = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
    pt = _strip_pkcs7(dec.update(ct) + dec.finalize()).decode("utf-8")
    pool = {}
    for m in re.finditer(r'(\d+):\{"index":\d+,"key":"([^"]+)"\}', pt):
        pool[int(m.group(1))] = base64.b64decode(m.group(2))
    return pool


# ---------------------------------------------------------------------------
# HTTP 层（裸 socket + TLS，与仓库 probe.py 同款；mTLS 证书写临时文件）
# ---------------------------------------------------------------------------

_CERT_FILE: str | None = None
_KEY_FILE: str | None = None


def _ensure_cert_files() -> tuple[str, str]:
    global _CERT_FILE, _KEY_FILE
    if _CERT_FILE is None:
        fd, _CERT_FILE = tempfile.mkstemp(prefix="xpeng-cert-", suffix=".pem")
        with os.fdopen(fd, "w") as f:
            f.write(CLIENT_CERT_PEM)
        fd, _KEY_FILE = tempfile.mkstemp(prefix="xpeng-key-", suffix=".pem")
        with os.fdopen(fd, "w") as f:
            f.write(CLIENT_KEY_PEM)
    return _CERT_FILE, _KEY_FILE


def _ctx(mtls: bool) -> ssl.SSLContext:
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    c.check_hostname = False
    c.verify_mode = ssl.CERT_NONE
    if mtls:
        cert, key = _ensure_cert_files()
        c.load_cert_chain(cert, key)
    return c


def _http(host: str, path: str, headers: dict, body: str = "{}", mtls: bool = False) -> str:
    hdr = (
        f"POST {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n"
        f"Content-Type: application/json; charset=utf-8\r\nContent-Length: {len(body.encode())}\r\n"
    )
    for k, v in headers.items():
        hdr += f"{k}: {v}\r\n"
    hdr += "\r\n"
    with socket.create_connection((host, 443), timeout=20) as s:
        with _ctx(mtls).wrap_socket(s, server_hostname=host) as ss:
            ss.sendall(hdr.encode() + body.encode())
            data = b""
            while True:
                b = ss.recv(16384)
                if not b:
                    break
                data += b
    return data.decode("utf-8", "replace")


def _dechunk(raw: str) -> str:
    """HTTP/1.1 分块响应 → 纯 body。"""
    if "\r\n\r\n" not in raw:
        return raw
    head, rest = raw.split("\r\n\r\n", 1)
    if "transfer-encoding: chunked" not in head.lower():
        return rest
    out = []
    while rest:
        line, _, rest = rest.partition("\r\n")
        try:
            n = int(line.strip() or "0", 16)
        except ValueError:
            break
        if n == 0:
            break
        out.append(rest[:n])
        rest = rest[n + 2 :]
    return "".join(out)


def _parse_json(raw: str):
    """从响应里取第一个完整 JSON 对象（服务端偶尔在 JSON 后追加杂字节）。"""
    s = _dechunk(raw)
    depth = start = -1
    for i, ch in enumerate(s):
        if ch == "{":
            if depth == -1:
                start = i
            depth += 1
        elif ch == "}":
            if depth == 0:
                return json.loads(s[start : i + 1])
            depth -= 1
        if depth == 0:
            return json.loads(s[start : i + 1])
    return None


def _parse_set_cookies(raw: str) -> list[str]:
    """从原始 HTTP 响应里提取 Set-Cookie 行。"""
    cookies = []
    for line in raw.split("\r\n"):
        if line.lower().startswith("set-cookie:"):
            cookies.append(line.split(":", 1)[1].strip())
    return cookies


# ---------------------------------------------------------------------------
# API 封装
# ---------------------------------------------------------------------------

class XpengApi:
    """所有请求都走「现取密钥池 → 双层签名 → 带 accessToken」。"""

    def __init__(self, device_id: str):
        self.device_id = device_id

    def keys(self) -> dict:
        """取一套当次有效的密钥池。**不要缓存。**"""
        body = "{}"
        headers = _with_outer_signature(body, _base_headers(self.device_id, "0"))
        raw = _http(HOST_BIZ, "/biz/v5/secure/teeIndiv4App", headers, body)
        res = _parse_json(raw)
        if not res or res.get("code") != 200:
            code = res.get("code") if res else -1
            desc = (res.get("desc") or res.get("msg") or "") if res else "无响应"
            raise XpengApiError(code, desc, "/biz/v5/secure/teeIndiv4App")
        return _parse_key_pool(res["data"]["secreteKey"], self.device_id)

    def post(
        self,
        host: str,
        path: str,
        body: str,
        *,
        uid: str = "0",
        access_token: str | None = None,
        refresh_token: str | None = None,
        key_index: int = 7,
        mtls: bool | None = None,
        extra_headers: dict | None = None,
    ) -> dict:
        """打一个带完整双层签名的接口，返回 {"json": …, "pool": …, "set_cookie": …}。"""
        pool = self.keys()
        headers = _base_headers(self.device_id, uid)
        if extra_headers:
            headers.update(extra_headers)
        plain, nonce_length = _inner_plain(body, headers, access_token, refresh_token)
        headers["Xp-Authorization"] = _build_auth(
            self.device_id, key_index, pool[key_index], plain, nonce_length=nonce_length
        )
        signed = _with_outer_signature(body, headers)
        use_mtls = mtls if mtls is not None else host == HOST_UC
        raw = _http(host, path, signed, body, mtls=use_mtls)
        res = _parse_json(raw)
        if res is None:
            raise XpengApiError(-1, "响应不是 JSON", path)
        set_cookies = _parse_set_cookies(raw)
        return {"json": res, "pool": pool, "raw": raw, "set_cookie": set_cookies}

    def post_uc(
        self,
        path: str,
        body: str,
        *,
        key_index: int = 3,
        xid: str | None = None,
        uid: str = "0",
    ) -> dict:
        """走 UC 主机（mTLS）的请求，用于登录流程。返回 {"json": …, "pool": …, "set_cookie": …}。"""
        extra = {"Xp-Xid": xid} if xid else None
        return self.post(
            HOST_UC,
            path,
            body,
            uid=uid,
            key_index=key_index,
            mtls=True,
            extra_headers=extra,
        )

    def call(self, path: str, body: dict | None = None, **opts) -> dict:
        """打一个业务接口，code != 200 抛 XpengApiError。"""
        body_str = json.dumps(body or {}, separators=(",", ":"))
        res = self.post(HOST_BIZ, path, body_str, **opts)
        j = res["json"]
        if j.get("code") != 200:
            raise XpengApiError(
                j.get("code", -1), j.get("desc") or j.get("msg") or "", path
            )
        return j

    def unwrap_json(self, b64: str, pool: dict):
        return unwrap_json(b64, pool)