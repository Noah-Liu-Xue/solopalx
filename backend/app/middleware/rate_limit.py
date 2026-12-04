"""简单的内存滑动窗口限流（单进程内有效，适合轻量部署）。

用于登录/注册等敏感接口，防暴力破解。多 worker 部署时各进程独立计数，
如需精确限流应改用 Redis 等共享存储。
"""
import time
from collections import defaultdict, deque

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse


class RateLimitMiddleware(BaseHTTPMiddleware):
    """按 (路径, 客户端IP) 维度限流。paths 为需要限制的路径前缀列表。"""

    def __init__(self, app, limit: int = 10, window_seconds: int = 60, paths: list[str] | None = None):
        super().__init__(app)
        self.limit = limit
        self.window = window_seconds
        self.paths = paths or []
        self._hits: dict[str, deque] = defaultdict(deque)

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if not any(path.startswith(p) for p in self.paths):
            return await call_next(request)

        # 反代（nginx）后 request.client.host 恒为 127.0.0.1，会让所有用户共用一个桶、
        # 正常用户被误伤；因此优先取 X-Forwarded-For。
        # 【修复 2026-10-03】必须取**最后一段**而不是第一段：nginx 用
        # `proxy_add_x_forwarded_for`（= "$http_x_forwarded_for, $remote_addr"），
        # 若客户端自带伪造的 XFF，会拼在最左；只有最右一段是紧邻我们的代理（本机 nginx）
        # 追加的真实来源 IP，不可伪造。取第一段会让攻击者每请求换一个伪造 IP 来绕过限流。
        fwd = request.headers.get("x-forwarded-for")
        if fwd:
            client_ip = fwd.split(",")[-1].strip() or "unknown"
        else:
            client_ip = request.client.host if request.client else "unknown"

        key = f"{path}:{client_ip}"
        now = time.monotonic()
        q = self._hits[key]
        # 剔除窗口外的旧记录
        while q and now - q[0] > self.window:
            q.popleft()
        if len(q) >= self.limit:
            return JSONResponse(status_code=429, content={"code": 429, "msg": "请求过于频繁，请稍后再试"})
        q.append(now)
        # 字典淘汰：窗口过去后 key 会一直留在 dict 导致内存无界增长；超阈值时清理空桶
        if len(self._hits) > 2048:
            self._sweep(now)
        return await call_next(request)

    def _sweep(self, now: float) -> None:
        """清理所有已过期/空的桶，控制内存占用。"""
        for k in list(self._hits.keys()):
            dq = self._hits[k]
            while dq and now - dq[0] > self.window:
                dq.popleft()
            if not dq:
                self._hits.pop(k, None)
