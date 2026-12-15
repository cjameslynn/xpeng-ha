"""小鹏汽车（国内）Home Assistant 集成。

基于 dale0525/XPeng 仓库的逆向协议实现：
- HTTP 双层签名 API（apps.xiaopeng.com）
- MQTT 车控通道（iot-app.xiaopeng.com:8883）
- accessToken 自动续期（refreshToken，90 天滑动）
"""