DOMAIN = "xpeng"
"""国内链路的客户端常量与 mTLS 客户端证书。

appId 与 secret 来自官方 App 运行进程（见仓库 docs/research/xpeng-app-teardown.md），
属于**客户端身份**而非用户凭据。

登录主机 apps-uc.xiaopeng.com 强制 mTLS，客户端证书随本包分发。
"""

APP_ID = "xp_xmart_android"
APP_SECRET = "grywtjs52h6v6w8u"

# 服务端精确比对 brand，'Xpeng'/'xpeng' 会被判 12110005。
BRAND = "xiaopeng"

# 业务接口主机（国内不要求 mTLS）。
HOST_BIZ = "apps.xiaopeng.com"
# 登录与会话主机（要求 mTLS）。
HOST_UC = "apps-uc.xiaopeng.com"

# 设备指纹与登录请求体里的设备信息，与真机抓包一致。
APP_VERSION = "5.19.0"
VERSION_CODE = "10639"
DEVICE_MODEL = "sdk_gphone64_arm64"
DEVICE_BRAND = "google"

CLIENT_CERT_PEM = """-----BEGIN CERTIFICATE-----
MIICXTCCAgKgAwIBAgIJAIQr0Hz3SRFMMAoGCCqGSM49BAMCMA8xDTALBgNVBAMM
BFhQQ0EwIBcNMjUwNjE5MTAzNDEwWhgPMjA2NTA2MTkxMDM0MTBaMGNMQswCQYD
VQQGEwJDTjELMAkGA1UECAwCR0QxCzAJBgNVBAcMAkdaMRswGQYDVQQKDBJYaWFv
cGVuZ01vdG9ycyBMdGQxLTArBgNVBAsMJFhpYW9wZW5nIE1vdG9ycyBDZXJ0aWZp
Y2F0ZUF1dGhvcml0eTEYMBYGA1UEAwwPeHBfYXBwX2NsaWVudDAxMFkwEwYHKoZI
zj0CAQYIKoZIzj0DAQcDQgAE2Slrxn7X8mXHuCL3pbPyGfFkj6rAmfE2o5E1dPkg
48iLZycLqU1qQpqGZR05wRs1+bFzIjoyub2fNXCID7m7tqOBxTCBwjAJBgNVHRME
AjAAMBEGCWCGSAGG+EIBAQQEAwIFoDAzBglghkgBhvhCAQ0EJhYkT3BlblNTTCBH
ZW5lcmF0ZWQgQ2xpZW50IENlcnRpZmljYXRlMB0GA1UdDgQWBBTfzwBCenTxopCV
yKfNGFTA58B4nzAfBgNVHSMEGDAWgBSP2GtNS5VA7benzUUioug5GsLoHjAOBgNV
HQ8BAf8EBAMCBeAwHQYDVR0lBBYwFAYIKwYBBQUHAwIGCCsGAQUFBwMEMAoGCCqG
SM49BAMCA0kAMEYCIQDobeb7oEGBmNutEp5Cs9cvYT8teEisgAH5gwgQRHA/mAIh
AN3BnS5xlk2TwEF43dl2KibgW8ZrI+gNPeD0OpssW802
-----END CERTIFICATE-----
"""

CLIENT_KEY_PEM = """-----BEGIN PRIVATE KEY-----
MIGHAgEAMBMGByqGSM49AgEGCCqGSM49AwEHBG0wawIBAQQg92nyJWMJIvufkChy
wPz0szFuMEkMUfUvJNZwNlYFwGuhRANCAATZKWvGftfyZce4Ivels/IZ8WSPqsCZ
8TajkTV0+SDjyItnJwupTWpCmoZlHTnBGzX5sXMiOjK5vZ81cIgPubu2
-----END PRIVATE KEY-----
"""
# ---- MQTT ??????teardown ?5.3 / ?5.4? ------------------------------------
# ???App?????????App???? uid ?????? Xp/Msg/Push/<deviceId>?
TOPIC_SEND = "Xmart/Send/User/{uid}"
TOPIC_MSG = "Xmart/Msg/User/{uid}"
TOPIC_PUSH = "Xp/Msg/Push/{device_id}"

PROTOCOL_VER = "2.0"
MSG_TYPE_REQUEST = 2   # ??
MSG_TYPE_REPLY = 1     # ??/?????? msg_ref ??? msg_id ???

# service_type ?????5.5?? = ??????
ST_AC = 3              # ???ct1 ?? / ct2 ?? / ct6 ???? / ct8 ???? / ct9 ????
ST_LIGHT = 5           # ???ct1 cv1 ??
ST_SENTINEL = 8        # ???action2 settings[{code,value}]
ST_LOCK = 9            # ???ct0 ?? / ct1 ?? / ct3 ??
ST_WINDOW = 12         # ??+????ct1 cv2/1 ????/? / ct4 cv1/0 ????/?
ST_VEHICLE_STATE = 19  # ?????ct2 ????????? pushType/protocolType?

# ????????????App ?????
QUERY_EXTRA = {"pushType": 1, "protocolType": 2}

# MQTT clientId ?????? com.xiaopeng.mycarinfo???????? App ?????5.2?
MQTT_CLIENT_SUFFIX = "com.xiaopeng.hass"

# ????????????????
CMD_TIMEOUT = 15
STATUS_TIMEOUT = 20
# accessToken ??????????
TOKEN_REFRESH_MARGIN = 600
# ????????????????????????
STATE_POLL_INTERVAL = 1800
