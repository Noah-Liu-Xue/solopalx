from collections import defaultdict

from fastapi import WebSocket

from app.utils.logger import get_logger

logger = get_logger("ws_manager")


class ConnectionManager:
    def __init__(self):
        self._rooms: dict[int, set[WebSocket]] = defaultdict(set)
        # 用户级连接（跨房间「全局通知」通道）：user_id -> set[WebSocket]
        # 用于把任意房间的 AI 主动消息推给用户，实现「微信式」跨房间提醒
        self._user_conns: dict[int, set[WebSocket]] = defaultdict(set)
        # 用户在线状态：引用计数（同一用户可能同时打开多个房间/标签页）
        self._online_users: dict[int, int] = defaultdict(int)

    async def connect(self, room_id: int, ws: WebSocket):
        await ws.accept()
        self._rooms[room_id].add(ws)

    def disconnect(self, room_id: int, ws: WebSocket):
        room_set = self._rooms.get(room_id)
        if room_set is not None:
            room_set.discard(ws)
            if not room_set:
                self._rooms.pop(room_id, None)

    # ---- 用户在线状态（供 AI 自主聊天判断：用户不在线不触发，省 token） ----
    def user_online(self, user_id: int):
        """ws 连接建立时调用：引用计数 +1。"""
        self._online_users[user_id] += 1

    def user_offline(self, user_id: int):
        """ws 断开时调用：引用计数 -1，归零表示用户已离线。"""
        if self._online_users.get(user_id, 0) > 0:
            self._online_users[user_id] -= 1
            if self._online_users[user_id] <= 0:
                self._online_users.pop(user_id, None)

    def is_user_online(self, user_id: int) -> bool:
        return self._online_users.get(user_id, 0) > 0

    async def broadcast_to_room(self, room_id: int, message: dict):
        dead = []
        # 先做快照：循环体内 await 期间其它协程可能 connect/disconnect 修改该 set，
        # 直接迭代原 set 会抛 RuntimeError: Set changed size during iteration（导致 WS 循环崩溃）。
        for ws in list(self._rooms.get(room_id, ())):
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)
        room_set = self._rooms.get(room_id)
        if room_set is not None:
            for ws in dead:
                room_set.discard(ws)

    async def send_personal(self, ws: WebSocket, message: dict):
        try:
            await ws.send_json(message)
        except Exception:
            pass

    # ---- 全局通知通道（用户级，跨房间）----

    async def connect_user(self, user_id: int, ws: WebSocket):
        await ws.accept()
        self._user_conns[user_id].add(ws)

    def disconnect_user(self, user_id: int, ws: WebSocket):
        s = self._user_conns.get(user_id)
        if s is not None:
            s.discard(ws)
            if not s:
                self._user_conns.pop(user_id, None)

    async def push_to_user(self, user_id: int | None, message: dict):
        """把消息推给该用户的所有全局通知连接（用于跨房间的 AI 主动消息提醒）。"""
        if not user_id:
            return
        conns = list(self._user_conns.get(user_id, ()))
        delivered = 0
        for ws in conns:
            try:
                await ws.send_json(message)
                delivered += 1
            except Exception:
                s = self._user_conns.get(user_id)
                if s is not None:
                    s.discard(ws)
        # 投递诊断：0 连接=设备离线（靠客户端离线补拉兜底）；>0=实时送达（前台则由 App 内横幅承接）
        if delivered:
            logger.info("[notify] 已实时推送 user=%s 连接=%d type=%s", user_id, delivered, message.get("type"))
        else:
            logger.info("[notify] user=%s 离线无连接，未实时推送（等客户端补拉）type=%s", user_id, message.get("type"))


manager = ConnectionManager()
