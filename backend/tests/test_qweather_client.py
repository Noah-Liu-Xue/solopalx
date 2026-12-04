"""QWeatherClient 单元测试 + 集成校验。

运行：在 backend 目录下
    python -m pytest tests/test_qweather_client.py -v
（无 pytest 时：pip install pytest；或直接 python tests/test_qweather_client.py 跑纯断言版本）

覆盖需求：
- 用例1：白名单接口成功；
- 用例2：非白名单路径抛异常且不发 HTTP 请求；
- 用例3：403 / NO_CREDIT 停止重试并记录日志；
- 集成：代码库无绕过 QWeatherClient 的直接 qweather 域名调用。
"""
import asyncio
import os
import re
import sys
from pathlib import Path
from unittest import mock

# 保证能 import app.*
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.qweather_client import (  # noqa: E402
    QWeatherClient,
    QWeatherForbiddenPath,
    _ALLOWED_PATHS,
    _FORBIDDEN_PREFIXES,
    PATH_NOW,
    PATH_GEO_LOOKUP,
    PATH_FORECAST_3D,
    PATH_FORECAST_7D,
)


def _make_client(**kw):
    c = QWeatherClient.__new__(QWeatherClient)
    c.api_key = "test-key"
    c.api_host = "kp487v8y2e.re.qweatherapi.com"
    c._cache = mock.Mock()
    c._cache.get.return_value = None
    c._limiter = mock.Mock()
    c._limiter.allow_qps.return_value = True
    c._limiter.allow_ai.return_value = True
    c._limiter.allow_user.return_value = True
    for k, v in kw.items():
        setattr(c, k, v)
    return c


# ---------------------------------------------------------------------------
# 用例 1：白名单接口成功
# ---------------------------------------------------------------------------
def test_whitelist_path_success():
    async def run():
        c = _make_client()
        ok_data = {"code": "200", "now": {"text": "晴", "temp": "20"}}
        m = mock.AsyncMock(return_value=ok_data)
        with mock.patch.object(c, "_request", m):
            assert "晴 20°C" == await c.get_weather_now("101010100")
            m.assert_called_once()
    asyncio.run(run())


def test_forecast_days_validation():
    async def run():
        c = _make_client()
        try:
            await c.get_weather_forecast("101010100", 5)
            assert False, "应当抛 ValueError"
        except ValueError as e:
            assert "3 或 7" in str(e)
    asyncio.run(run())


# ---------------------------------------------------------------------------
# 用例 2：非白名单路径必须抛异常且不发请求
# ---------------------------------------------------------------------------
def test_forbidden_path_raises_without_request():
    async def run():
        c = _make_client()
        # 用真实 HTTP mock：拦截发生时绝不能发起 HTTP 请求
        FakeClient, calls = _mock_http(status_code=200, json_body={"code": "200"})
        with mock.patch("httpx.AsyncClient", FakeClient):
            for bad in ["/v7/tropical/storm", "/v7/air/now", "/v7/ocean/currents", "/evil/path"]:
                try:
                    await c._request(bad, {"location": "1"}, "test")
                    assert False, f"应当拦截 {bad}"
                except QWeatherForbiddenPath:
                    pass
        assert calls["n"] == 0, "白名单拦截必须发生在发起 HTTP 请求之前"
    asyncio.run(run())


def test_allowlist_contents():
    # 白名单只允许这四个路径
    assert _ALLOWED_PATHS == {PATH_GEO_LOOKUP, PATH_NOW, PATH_FORECAST_3D, PATH_FORECAST_7D}
    # 付费前缀全部在禁止列表
    for p in ("/v7/tropical/", "/v7/ocean/", "/v7/historical/", "/v7/minutely/", "/v7/grid/", "/v7/indices/", "/v7/air/"):
        assert p in _FORBIDDEN_PREFIXES


# ---------------------------------------------------------------------------
# 用例 3：403 / NO_CREDIT 停止重试并记录日志
# ---------------------------------------------------------------------------
def _mock_http(status_code=200, json_body=None, side_effect=None):
    """构造一个假的 httpx.AsyncClient，其 get 返回可控响应，并记录调用次数。"""
    calls = {"n": 0}

    class FakeResp:
        def __init__(self, sc):
            self.status_code = sc

        def json(self):
            return json_body if json_body is not None else {}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, *args, **kwargs):
            calls["n"] += 1
            if side_effect is not None:
                raise side_effect
            return FakeResp(status_code)

    return FakeClient, calls


def test_403_permission_error_no_retry():
    async def run():
        c = _make_client()
        FakeClient, calls = _mock_http(status_code=403)
        with mock.patch("httpx.AsyncClient", FakeClient):
            with mock.patch("app.services.qweather_client.logger") as log:
                result = await c._request(PATH_NOW, {"location": "1"}, "now")
                assert result is None
                # 必须记录权限错误日志
                assert any("QWEATHER_PERMISSION_ERROR" in str(a[0]) for a, _ in log.error.call_args_list)
                # 只请求了一次（不重试）
                assert calls["n"] == 1
    asyncio.run(run())


def test_no_credit_stops_retry():
    async def run():
        c = _make_client()
        FakeClient, calls = _mock_http(status_code=200, json_body={"code": "NO_CREDIT"})
        with mock.patch("httpx.AsyncClient", FakeClient):
            with mock.patch("app.services.qweather_client.logger") as log:
                result = await c._request(PATH_FORECAST_3D, {"location": "1"}, "forecast")
                assert result is None
                assert any("QWEATHER_CREDIT_ERROR" in str(a[0]) for a, _ in log.error.call_args_list)
                assert calls["n"] == 1
    asyncio.run(run())


# ---------------------------------------------------------------------------
# 集成校验：代码库无绕过 QWeatherClient 的直接 qweather 域名调用
# ---------------------------------------------------------------------------
def test_no_direct_qweather_domain_outside_client():
    backend = Path(__file__).resolve().parents[1]
    # 只匹配真正的域名请求（域名后紧跟路径/引号），排除注释里的域名说明
    pattern = re.compile(r"(devapi\.qweather\.com|geoapi\.qweather\.com|qweatherapi\.com)/")
    offenders = []
    for p in backend.rglob("*.py"):
        if "__pycache__" in str(p):
            continue
        if "tests" in p.parts:
            continue  # 测试代码本身允许引用域名做 mock
        if p.name == "qweather_client.py":
            continue
        lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
        for i, line in enumerate(lines, 1):
            # 排除纯注释行（# 开头）
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if pattern.search(line):
                offenders.append(f"{p}:{i}: {stripped}")
    assert not offenders, f"以下位置存在绕过 QWeatherClient 的直接 qweather 域名调用：{offenders}"


if __name__ == "__main__":
    # 无 pytest 时的纯断言运行方式
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"PASS  {fn.__name__}")
    print(f"\n全部 {len(fns)} 个测试通过")
