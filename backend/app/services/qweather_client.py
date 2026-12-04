"""和风天气（QWeather）唯一客户端封装 —— 硬性防付费接口。

设计目标：杜绝误调付费接口产生费用/欠款。多道防线：
1. 路径绝对白名单（常量集中定义，禁止拼接用户输入作为路径）；
2. `_request` 底层拦截：path 不在白名单立即抛异常，不发 HTTP 请求；
3. 全代码库只允许本文件出现 qweather 域名（集成测试兜底校验）；
4. 错误处理：403/402/NO_CREDIT/OVER_LIMIT 等计费/权限错误不重试、记日志、降级；
5. 进程内 TTL 缓存 + 频率限制，超限直接回缓存/占位，不打 API。

说明：项目当前无 Redis（uvicorn 单进程），缓存/限流用进程内实现，键语义与
Redis 方案完全对齐（weather:now/forecast/city），后续上 Redis 可平滑替换。
"""
from __future__ import annotations

import time
from typing import Optional

import httpx

from app.config import settings
from app.utils.logger import get_logger

logger = get_logger("qweather")

# ============================================================================
# 一、路径绝对白名单（唯一允许调用的接口，其余一律禁止）
# ============================================================================
# GeoAPI（城市查询）
PATH_GEO_LOOKUP = "/geo/v2/city/lookup"
# Weather API
PATH_NOW = "/v7/weather/now"
PATH_FORECAST_3D = "/v7/weather/3d"
PATH_FORECAST_7D = "/v7/weather/7d"

# 允许的路径集合：_request 只认这个集合，命中不了直接拦截
_ALLOWED_PATHS = frozenset(
    {
        PATH_GEO_LOOKUP,
        PATH_NOW,
        PATH_FORECAST_3D,
        PATH_FORECAST_7D,
    }
)

# 显式禁止的路径前缀（付费/计费接口，即使未来误拼也能被识别并给出明确告警）
_FORBIDDEN_PREFIXES = (
    "/v7/tropical/",      # 热带气旋（付费）
    "/v7/ocean/",         # 海洋数据（付费）
    "/v7/historical/",    # 历史天气（付费）
    "/v7/minutely/",      # 分钟级降水（付费）
    "/v7/grid/",          # 格点天气（付费）
    "/v7/indices/",       # 天气指数（付费）
    "/v7/air/",           # 空气质量（付费）
)

# 允许的预报天数（forecast 只允许 3 或 7）
_ALLOWED_FORECAST_DAYS = (3, 7)

# 计费/权限类错误信号：命中即停止重试，降级
_CREDIT_ERROR_CODES = {"402", "NO_CREDIT", "OVER_LIMIT", "OVERDUE"}
_PERMISSION_ERROR_CODES = {"403", "FORBIDDEN", "UNAUTHORIZED"}
_HTTP_NO_RETRY = {402, 403, 401}

# 降级占位文案
_FALLBACK = "我不确定你那里的天气"
_UNAVAILABLE = "天气服务暂不可用"

# 缓存 TTL（秒）
_TTL_NOW = 10 * 60          # 实况 10 分钟
_TTL_FORECAST = 60 * 60     # 预报 60 分钟
_TTL_CITY = 7 * 24 * 3600   # 城市查询 7 天

# 频率限制窗口（秒）
_WIN_HOUR = 3600
_WIN_DAY = 24 * 3600
_WIN_QPS = 1.0

# 频率限制阈值
_AI_PER_HOUR_MAX = 10       # 每 AI 每小时
_USER_PER_DAY_MAX = 50      # 每用户每天
_GLOBAL_QPS_MAX = 5         # 全局 QPS（保守取 5，远低于免费额度，防打爆）


class QWeatherForbiddenPath(RuntimeError):
    """路径不在白名单时抛出，绝不发起 HTTP 请求。"""


class QWeatherCreditError(RuntimeError):
    """余额不足/超额等计费错误。"""


class QWeatherPermissionError(RuntimeError):
    """无权限/认证失败等权限错误。"""


def _now_ts() -> float:
    return time.monotonic()


class _TTLCache:
    """进程内 TTL 缓存（替代 Redis，键语义对齐 weather:now/forecast/city）。"""

    def __init__(self) -> None:
        self._store: dict[str, tuple[float, object]] = {}

    def get(self, key: str) -> Optional[object]:
        item = self._store.get(key)
        if item is None:
            return None
        exp, val = item
        if exp < _now_ts():
            self._store.pop(key, None)
            return None
        return val

    def set(self, key: str, val: object, ttl: int) -> None:
        self._store[key] = (_now_ts() + ttl, val)


class _RateLimiter:
    """进程内令牌桶（全局 QPS）+ 固定窗口计数（AI/用户）。"""

    def __init__(self, qps: float) -> None:
        self.qps = qps
        self._tokens = qps
        self._last = _now_ts()
        self._ai_counts: dict[str, list[float]] = {}
        self._user_counts: dict[str, list[float]] = {}

    def allow_qps(self) -> bool:
        now = _now_ts()
        self._tokens = min(self.qps, self._tokens + (now - self._last) * self.qps)
        self._last = now
        if self._tokens >= 1.0:
            self._tokens -= 1.0
            return True
        return False

    def allow_bucket(self, store: dict[str, list[float]], key: str, limit: int, window: float) -> bool:
        now = _now_ts()
        hits = [t for t in store.get(key, []) if now - t < window]
        if len(hits) >= limit:
            store[key] = hits
            return False
        hits.append(now)
        store[key] = hits
        return True

    def allow_ai(self, key: str) -> bool:
        return self.allow_bucket(self._ai_counts, key, _AI_PER_HOUR_MAX, _WIN_HOUR)

    def allow_user(self, key: str) -> bool:
        return self.allow_bucket(self._user_counts, key, _USER_PER_DAY_MAX, _WIN_DAY)


class QWeatherClient:
    """和风天气唯一请求入口。全项目只允许通过它访问 qweather 域名。"""

    def __init__(self):
        self.api_key = settings.weather_api_key
        # 专属 API Host：形如 kp487v8y2e.re.qweatherapi.com（不带协议/斜杠）
        self.api_host = (
            (settings.weather_api_host or "")
            .strip()
            .replace("https://", "")
            .replace("http://", "")
            .rstrip("/")
        )
        self._cache = _TTLCache()
        self._limiter = _RateLimiter(_GLOBAL_QPS_MAX)

    # ------------------------------------------------------------------
    # 对外暴露的三个方法（唯一合法入口）
    # ------------------------------------------------------------------
    async def lookup_city(self, city_name: str) -> Optional[str]:
        """城市名 → LocationID。失败/未命中返回 None。"""
        key = f"weather:city:{city_name}"
        cached = self._cache.get(key)
        if cached is not None:
            self._log("geo", city_name, "lookup_city", True, "cache")
            return cached  # type: ignore[return-value]
        if not self.api_key:
            return None
        data = await self._request(PATH_GEO_LOOKUP, {"location": city_name}, "geo")
        if data is None:
            return None
        locs = data.get("location") or []
        if not locs:
            return None
        loc_id = str(locs[0]["id"])
        self._cache.set(key, loc_id, _TTL_CITY)
        return loc_id

    async def get_weather_now(self, location_id: str) -> str:
        """实时天气文本。"""
        key = f"weather:now:{location_id}"
        cached = self._cache.get(key)
        if cached is not None:
            self._log("now", location_id, "get_weather_now", True, "cache")
            return cached  # type: ignore[return-value]
        data = await self._request(PATH_NOW, {"location": location_id}, "now")
        if data is None:
            return _UNAVAILABLE
        now = data.get("now") or {}
        text = (now.get("text") or "").strip()
        temp = (now.get("temp") or "").strip()
        if not text and not temp:
            return _FALLBACK
        result = f"{text} {temp}°C" if text and temp else (text or f"{temp}°C")
        self._cache.set(key, result, _TTL_NOW)
        return result

    async def get_weather_forecast(self, location_id: str, days: int) -> str:
        """预报天气（days 只允许 3 或 7）。"""
        if days not in _ALLOWED_FORECAST_DAYS:
            raise ValueError(f"forecast days 只允许 3 或 7，收到 {days}")
        path = PATH_FORECAST_3D if days == 3 else PATH_FORECAST_7D
        key = f"weather:forecast:{days}:{location_id}"
        cached = self._cache.get(key)
        if cached is not None:
            self._log("forecast", location_id, "get_weather_forecast", True, "cache")
            return cached  # type: ignore[return-value]
        data = await self._request(path, {"location": location_id}, "forecast")
        if data is None:
            return _UNAVAILABLE
        daily = data.get("daily") or []
        if not daily:
            return _FALLBACK
        # 取明日预报简要描述
        d = daily[0] if len(daily) > 1 else daily[0]
        text_day = (d.get("textDay") or "").strip()
        t_min = d.get("tempMin")
        t_max = d.get("tempMax")
        if not text_day and t_min is None and t_max is None:
            return _FALLBACK
        if t_min is not None and t_max is not None:
            result = f"{text_day} {t_min}~{t_max}°C" if text_day else f"{t_min}~{t_max}°C"
        else:
            result = text_day
        self._cache.set(key, result, _TTL_FORECAST)
        return result

    # ------------------------------------------------------------------
    # 底层请求（唯一真正发起 HTTP 的地方）
    # ------------------------------------------------------------------
    async def _request(self, path: str, params: dict, kind: str) -> Optional[dict]:
        # 1) 路径白名单拦截（第一道代码防线）
        if path not in _ALLOWED_PATHS:
            logger.error("QWEATHER_FORBIDDEN_PATH path=%s kind=%s", path, kind)
            raise QWeatherForbiddenPath(f"禁止调用非白名单路径: {path}")

        # 显式付费前缀额外提示（双保险，正常走不到这里）
        if any(path.startswith(p) for p in _FORBIDDEN_PREFIXES):
            logger.error("QWEATHER_FORBIDDEN_PATH(path=paid-prefix) path=%s", path)
            raise QWeatherForbiddenPath(f"禁止调用付费接口路径: {path}")

        # 2) 全局 QPS 限制
        if not self._limiter.allow_qps():
            logger.warning("QWEATHER_RATE_LIMIT qps 超限，跳过本次请求 path=%s", path)
            return None

        # 3) AI 级频率限制（以默认位置/角色维度，此处用进程内全局 AI 计数）
        if not self._limiter.allow_ai("ai-global"):
            logger.warning("QWEATHER_RATE_LIMIT AI 每小时超限，跳过 path=%s", path)
            return None

        start = time.perf_counter()
        url = f"https://{self.api_host}{path}" if self.api_host else self._legacy_url(path)
        headers = {"X-QW-Api-Key": self.api_key} if self.api_host else {}
        query = dict(params)
        if not self.api_host:
            query["key"] = self.api_key

        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(url, params=query, headers=headers)
        except Exception as e:
            self._log(path, str(params.get("location")), kind, False, f"network_error:{type(e).__name__}", time.perf_counter() - start)
            return None

        elapsed = time.perf_counter() - start
        code = str(resp.status_code)

        # 4) 计费/权限错误：不重试，记严重日志，降级
        if resp.status_code in _HTTP_NO_RETRY:
            self._log(path, str(params.get("location")), kind, False, f"http_{code}", elapsed)
            if resp.status_code == 403:
                logger.error("QWEATHER_PERMISSION_ERROR path=%s http=403", path)
            elif resp.status_code in (402, 401):
                logger.error("QWEATHER_CREDIT_ERROR path=%s http=%s", path, code)
            return None

        try:
            data = resp.json()
        except Exception:
            self._log(path, str(params.get("location")), kind, False, "bad_json", elapsed)
            return None

        biz_code = str(data.get("code", ""))
        if biz_code != "200":
            # 业务层计费/权限错误
            if biz_code in _CREDIT_ERROR_CODES:
                logger.error("QWEATHER_CREDIT_ERROR path=%s code=%s", path, biz_code)
            elif biz_code in _PERMISSION_ERROR_CODES:
                logger.error("QWEATHER_PERMISSION_ERROR path=%s code=%s", path, biz_code)
            self._log(path, str(params.get("location")), kind, False, f"code_{biz_code}", elapsed)
            return None

        self._log(path, str(params.get("location")), kind, False, "200", elapsed)
        return data

    def _legacy_url(self, path: str) -> str:
        # 兼容未配置专属 Host 的老 key（公共域名官方已停服，仅兜底）
        if path == PATH_GEO_LOOKUP:
            return "https://geoapi.qweather.com/v2/city/lookup"
        return f"https://devapi.qweather.com{path}"

    def _log(self, path: str, location: str, kind: str, hit_cache: bool, code: str, elapsed: float = 0.0) -> None:
        logger.info(
            "QWEATHER_CALL path=%s location=%s type=%s cache_hit=%s code=%s cost_ms=%.1f",
            path, location, kind, hit_cache, code, elapsed * 1000,
        )


# 进程级单例，全项目共享缓存与限流状态
qweather_client = QWeatherClient()
