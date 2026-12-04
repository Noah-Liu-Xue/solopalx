"""天气服务门面：对上层提供简洁接口，内部统一走 QWeatherClient。

- 保持对外方法签名不变（get_weather / get_weather_async），chat_service 无需改动；
- 所有真实请求一律经 QWeatherClient（唯一白名单入口）；
- 城市名自动转 LocationID，然后取实况天气；
- 频率限制（每 AI 每小时 / 每用户每天）由 QWeatherClient 内部令牌桶统一控制，
  超限直接返回降级占位，不打 API；
- 未配置 key / 失败 / 计费错误 → 优雅降级，绝不编造假天气。
"""
from app.config import settings
from app.services.qweather_client import qweather_client
from app.utils.logger import get_logger
import time

logger = get_logger("weather_service")

_FALLBACK = "我不确定你那里的天气"
_UNAVAILABLE = "天气服务暂不可用"

# 进程内「天气文本」缓存（键=城市名，TTL 与 QWeatherClient 的实况缓存对齐）。
# 存在的意义：让 prompt 组装**永不因天气阻塞首字**——命中直接用，未命中立刻返回占位 + 后台刷新。
# ⚠️ 模块级字典不写注解（Cython 会把「模块级 + 数值值类型」的字典当类型化容器，
#    .get() 未命中的 None 会被强转成 C double 抛 must be real number, not NoneType）。
_weather_text_cache = {}
_WEATHER_TEXT_TTL_S = 600


class WeatherService:
    def __init__(self):
        self.client = qweather_client
        self.default_location = settings.weather_default_location or "北京"

    @staticmethod
    def _cache_key(city: str | None) -> str:
        return ((city or "").strip() or "default").lower()

    async def get_weather_async(self, city: str | None) -> str:
        """拉取当前天气文本（会真的发请求）。city 为空时用默认位置。失败/降级返回占位。"""
        location = (city or "").strip() or self.default_location
        if not self.client.api_key:
            return _FALLBACK

        # 城市名（非纯数字）先查 LocationID
        if location.isdigit():
            loc_id = location
        else:
            loc_id = await self.client.lookup_city(location)
            if not loc_id:
                return _FALLBACK

        result = await self.client.get_weather_now(loc_id)
        # 计费/权限错误降级为「暂不可用」，网络/无数据降级为中性占位
        text = result if result != _UNAVAILABLE else _UNAVAILABLE
        # 只有拿到真实天气才写缓存——占位/降级不缓存，避免把「不确定」固化 10 分钟
        if text and text not in (_UNAVAILABLE, _FALLBACK):
            _weather_text_cache[self._cache_key(location)] = (time.monotonic() + _WEATHER_TEXT_TTL_S, text)
        return text

    def get_weather_cached(self, city: str | None) -> str | None:
        """**纯读内存、不发任何请求**：命中且未过期返回天气文本，否则 None。"""
        item = _weather_text_cache.get(self._cache_key(city))
        if not item:
            return None
        expire_at, text = item
        if time.monotonic() >= expire_at:
            return None
        return text

    async def refresh_weather(self, city: str | None) -> None:
        """后台预热缓存（上层在返回占位后 fire-and-forget 调用）。异常静默。"""
        try:
            await self.get_weather_async(city)
        except Exception as e:  # noqa: BLE001
            logger.warning("[weather] 后台预热失败：%s: %s", type(e).__name__, e)

    def get_weather(self, city: str | None) -> str:
        """同步占位：Prompt 组装是同步函数，这里返回中性占位；
        真实天气由异步 get_weather_async 提供，由上层注入。"""
        return _FALLBACK
