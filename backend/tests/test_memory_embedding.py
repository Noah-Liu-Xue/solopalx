# -*- coding: utf-8 -*-
"""memory_embedding 纯函数测试（不连网、不连库）。

运行： python -B <PROJECT_ROOT>\backend\\tests\\test_memory_embedding.py

覆盖：远程开关判定 / 本地哈希向量形态 / 同义改写相似度 > 无关文本 /
cosine 边界（自身=1、零向量=0）/ 未配置远程时 async similarity 仍有效 /
空文本不崩 / 远程故障静默降级（冷却 + 全程不发 HTTP）。
"""
import asyncio
import math
import os
import sys
import time

sys.dont_write_bytecode = True
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
sys.path.insert(0, _TEST_ROOT)

# 测试必须走本地路径：先清空远程配置，再导入模块（模块每次读取环境变量，顺序无关）
for _name in ("MEMORY_EMBED_API_KEY", "MEMORY_EMBED_BASE_URL", "MEMORY_EMBED_MODEL"):
    os.environ.pop(_name, None)

from app.services import memory_embedding as me  # noqa: E402

_TEST_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("PASS  " if cond else "FAIL  ") + name + (f"  ({detail})" if detail else ""))
    if not cond:
        failures.append(name)


NEAR_A = "我下周三要去上海出差"
NEAR_B = "下周三去上海"
FAR = "用户养了一只叫团子的猫"

# ---------- 1. 远程开关（线上默认：没有 key） ----------
check("未配置 key 时 is_remote_enabled() 为 False", me.is_remote_enabled() is False)
os.environ["MEMORY_EMBED_API_KEY"] = "test-key-only"
check("配置 key 后 is_remote_enabled() 为 True", me.is_remote_enabled() is True)
os.environ.pop("MEMORY_EMBED_API_KEY", None)
check("移除 key 后重新为 False", me.is_remote_enabled() is False)

# ---------- 2. 本地向量形态 ----------
vec_a = me.embed_sync(NEAR_A)
vec_b = me.embed_sync(NEAR_B)
check("VECTOR_DIM == 256", me.VECTOR_DIM == 256, f"VECTOR_DIM={me.VECTOR_DIM}")
check("向量长度 == VECTOR_DIM", len(vec_a) == me.VECTOR_DIM and len(vec_b) == me.VECTOR_DIM)
check("向量已 L2 归一化",
      abs(math.sqrt(sum(v * v for v in vec_a)) - 1.0) < 1e-9,
      f"norm={math.sqrt(sum(v * v for v in vec_a)):.12f}")
check("特征哈希确定性（同文本同向量）", me.embed_sync(NEAR_A) == vec_a)
check("向量元素均为 float", all(isinstance(v, float) for v in vec_a))

# ---------- 3. 同义改写相似度 > 无关文本（本地 fallback 核心） ----------
sim_near = me.cosine(vec_a, vec_b)
sim_far = me.cosine(vec_a, me.embed_sync(FAR))
check("同义改写相似度 > 0", sim_near > 0.0, f"sim={sim_near:.3f}")
check("同义改写相似度 > 无关文本相似度", sim_near > sim_far,
      f"近义={sim_near:.3f} 无关={sim_far:.3f}")
check("无关文本相似度接近 0", abs(sim_far) < 0.2, f"sim={sim_far:.3f}")

# ---------- 4. cosine 边界 ----------
check("cosine 自身 == 1.0", me.cosine(vec_a, vec_a) == 1.0)
check("cosine 等值向量 == 1.0", me.cosine(vec_a, list(vec_a)) == 1.0)
zero = me.embed_sync("")
check("cosine 零向量(左) == 0.0", me.cosine(zero, vec_a) == 0.0)
check("cosine 零向量(右) == 0.0", me.cosine(vec_a, zero) == 0.0)
check("cosine 双零向量 == 0.0", me.cosine(zero, zero) == 0.0)
check("cosine 长度不一致 == 0.0", me.cosine([1.0, 0.0], [1.0, 0.0, 0.0]) == 0.0)
check("cosine 空列表 == 0.0", me.cosine([], vec_a) == 0.0 and me.cosine(vec_a, []) == 0.0)
check("cosine 正交向量 == 0.0", me.cosine([1.0, 0.0], [0.0, 1.0]) == 0.0)
check("cosine 结果落在 [-1, 1]", -1.0 <= me.cosine(vec_a, vec_b) <= 1.0)

# ---------- 5. 空文本 / 纯空白不崩 ----------
empty = me.embed_sync("")
check("embed_sync('') 全零且长度正确",
      len(empty) == me.VECTOR_DIM and all(v == 0.0 for v in empty))
blank = me.embed_sync("   \t\n  ")
check("embed_sync(纯空白) 全零", all(v == 0.0 for v in blank))
try:
    sim_empty = asyncio.run(me.similarity("", "x"))
    ok_empty = sim_empty == 0.0
except Exception as exc:  # noqa: BLE001
    ok_empty = False
    sim_empty = f"raised {type(exc).__name__}"
check("similarity('', 'x') 不抛异常且为 0.0", ok_empty, f"sim={sim_empty}")
check("similarity('', '') 为 0.0", asyncio.run(me.similarity("", "")) == 0.0)

# ---------- 6. 未配置远程时 similarity 走本地且不发 HTTP ----------
sim_async_near = asyncio.run(me.similarity(NEAR_A, NEAR_B))
sim_async_far = asyncio.run(me.similarity(NEAR_A, FAR))
check("未配置远程时 similarity 返回有效值(>0)",
      sim_async_near > 0.0, f"sim={sim_async_near:.3f}")
check("未配置远程时 similarity 近义 > 无关",
      sim_async_near > sim_async_far, f"{sim_async_near:.3f} vs {sim_async_far:.3f}")
check("未配置远程时 similarity 与本地 cosine 一致",
      abs(sim_async_near - sim_near) < 1e-12, f"{sim_async_near:.6f} vs {sim_near:.6f}")
check("未配置远程时 embed_remote 返回 None",
      asyncio.run(me.embed_remote([NEAR_A, NEAR_B])) is None)
check("embed_remote([]) 返回空列表", asyncio.run(me.embed_remote([])) == [])


class _NetworkGuard:
    """替身 httpx：一旦被构造立即计数，用来证明测试路径完全没有发 HTTP。"""

    calls = 0

    class AsyncClient:  # noqa: N801 - 只做替身，保持与 httpx 同名
        def __init__(self, *args, **kwargs):
            _NetworkGuard.calls += 1
            raise AssertionError("本地兜底路径不应发起 HTTP 请求")


_original_httpx = me.httpx
me.httpx = _NetworkGuard
try:
    asyncio.run(me.similarity(NEAR_A, NEAR_B))
    asyncio.run(me.embed_remote([NEAR_A]))
    guard_calls = _NetworkGuard.calls
finally:
    me.httpx = _original_httpx
check("未配置远程时全程零 HTTP 调用", guard_calls == 0, f"calls={guard_calls}")

# ---------- 7. 远程响应解析（结构不符 → None，纯函数） ----------
good = {"data": [{"index": 1, "embedding": [0.0, 1.0]}, {"index": 0, "embedding": [1.0, 0.0]}]}
check("_parse_embeddings 正常响应按 index 回位",
      me._parse_embeddings(good, 2) == [[1.0, 0.0], [0.0, 1.0]])
check("_parse_embeddings 非 dict → None", me._parse_embeddings([], 1) is None)
check("_parse_embeddings 缺 data → None", me._parse_embeddings({}, 1) is None)
check("_parse_embeddings 条数不符 → None",
      me._parse_embeddings({"data": [{"embedding": [1.0]}]}, 2) is None)
check("_parse_embeddings embedding 非数值数组 → None",
      me._parse_embeddings({"data": [{"embedding": "x"}]}, 1) is None)
check("_parse_embeddings 维度不一致 → None",
      me._parse_embeddings({"data": [{"embedding": [1.0]}, {"embedding": [1.0, 2.0]}]}, 2) is None)

# ---------- 8. 远程故障：进入冷却、is_remote_enabled 关闭、similarity 仍可用 ----------
os.environ["MEMORY_EMBED_API_KEY"] = "test-key-only"
me._remote_retry_after = 0.0
me._failure_warned = False
check("有 key 且无冷却时远程可用", me.is_remote_enabled() is True)
me._note_failure("selftest")  # 模拟一次远程失败（只记日志，不发 HTTP）
check("失败后 is_remote_enabled() 立即关闭", me.is_remote_enabled() is False)
sim_after_failure = asyncio.run(me.similarity(NEAR_A, NEAR_B))
check("失败冷却期内 similarity 回退本地且有效",
      abs(sim_after_failure - sim_near) < 1e-12, f"sim={sim_after_failure:.6f}")
_remaining = me._remote_retry_after - time.monotonic()
check("冷却窗约为 300 秒", 290.0 < _remaining <= 300.0, f"remaining={_remaining:.1f}s")
# 复位模块状态，避免影响后续可能的复用
os.environ.pop("MEMORY_EMBED_API_KEY", None)
me._remote_retry_after = 0.0
me._failure_warned = False
check("远程配置复位后回到本地模式", me.is_remote_enabled() is False)

# ---------- 9. 远程成功路径（替身 httpx，仍然不连网） ----------
class _FakeResponse:
    """替身响应：status_code + json()。"""

    def __init__(self, status_code: int, payload: object):
        self.status_code = status_code
        self._payload = payload

    def json(self) -> object:
        return self._payload


class _FakeAsyncClient:
    """替身 AsyncClient：记录请求，返回 OpenAI 兼容结构。"""

    requests: list[tuple[str, dict, dict]] = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, json=None, headers=None):
        _FakeAsyncClient.requests.append((url, json, headers))
        count = len(json["input"])
        rows = [
            {"index": i, "embedding": [1.0 if i == j else 0.0 for j in range(4)]}
            for i in range(count)
        ]
        return _FakeResponse(200, {"data": rows})


class _FakeHttpx:
    AsyncClient = _FakeAsyncClient


_original_httpx = me.httpx
_fake_ok = True
try:
    os.environ["MEMORY_EMBED_API_KEY"] = "test-key-only"
    me._remote_retry_after = 0.0
    me._failure_warned = False
    me._remote_cache.clear()
    _FakeAsyncClient.requests = []
    me.httpx = _FakeHttpx

    vectors = asyncio.run(me.embed_remote(["甲", "乙"]))
    url, body, headers = _FakeAsyncClient.requests[0]
    check("远程成功返回 2 条向量", isinstance(vectors, list) and len(vectors) == 2)
    check("请求 URL 为 {base}/embeddings", url == "https://api.siliconflow.cn/v1/embeddings", url)
    check("请求体默认模型 BAAI/bge-m3", body["model"] == "BAAI/bge-m3", str(body.get("model")))
    check("请求体 input 与入参一致", body["input"] == ["甲", "乙"], str(body.get("input")))
    check("携带 Bearer 鉴权头",
          headers.get("Authorization") == "Bearer test-key-only", str(headers.get("Authorization")))
    check("远程成功后缓存生效（同样入参不再请求）",
          asyncio.run(me.embed_remote(["甲"])) is not None and len(_FakeAsyncClient.requests) == 1,
          f"requests={len(_FakeAsyncClient.requests)}")
    check("远程可用时 similarity 用远程向量（甲 vs 甲 = 1.0）",
          asyncio.run(me.similarity("甲", "甲")) == 1.0)

    # 非 200：静默降级为 None，并进入冷却（全程不发真实网络请求）
    class _FailingClient(_FakeAsyncClient):
        async def post(self, url, json=None, headers=None):
            return _FakeResponse(500, {})

    class _FailingHttpx:
        AsyncClient = _FailingClient

    me.httpx = _FailingHttpx
    me._remote_retry_after = 0.0
    me._remote_cache.clear()
    check("非 200 时 embed_remote 返回 None", asyncio.run(me.embed_remote(["丙", "丁"])) is None)
    check("非 200 后进入冷却，is_remote_enabled() 为 False", me.is_remote_enabled() is False)
    check("非 200 后 similarity 回退本地并保持有效",
          asyncio.run(me.similarity(NEAR_A, NEAR_B)) > 0.0)
except Exception as _exc:  # noqa: BLE001
    _fake_ok = False
    check("远程替身测试未抛异常", False, f"{type(_exc).__name__}: {_exc}")
finally:
    me.httpx = _original_httpx
    me._remote_cache.clear()
    me._remote_retry_after = 0.0
    me._failure_warned = False
    os.environ.pop("MEMORY_EMBED_API_KEY", None)
check("远程替身测试整体执行完毕", _fake_ok)

print()
if failures:
    print(f"FAILED: {len(failures)} -> {failures}")
    sys.exit(1)
print("ALL PASS")
