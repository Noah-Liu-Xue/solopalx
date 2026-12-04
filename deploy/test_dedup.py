# -*- coding: utf-8 -*-
"""验证 prepare_messages 的 exclude_msg_id 去重（在服务器上以 venv python 运行）。

复现场景：handler 收到用户消息后「即时落库」→ 历史查询把它读出来 →
prepare_messages 末尾又追加一次 user_input → 同一条消息进 prompt 两遍。
本脚本用假 room/假 history 离线跑通，不触碰任何数据库。
"""
import asyncio
import sys
from types import SimpleNamespace

sys.path.insert(0, "/opt/solopalx/backend")

from app.services.chat_service import ChatService  # noqa: E402


class FakeSvc(ChatService):
    """绕过 __init__（不需要 DB / 天气 / LLM 客户端）。"""

    def __init__(self):
        self.db = None
        self.deepseek = None
        self.weather = None


async def main() -> None:
    svc = FakeSvc()
    # private + 无角色 + 无场景：走最简分支，全程不发 DB 查询
    room = SimpleNamespace(type="private", scene_id=None, character_id=None, owner_id=None)

    TURN = "我怀疑发一条消息你会收到两条"
    history = [
        SimpleNamespace(id=1, role="user", content="在吗", image_url=None, created_at=None, sender_id=None),
        SimpleNamespace(id=2, role="assistant", content="在的呀", image_url=None, created_at=None, sender_id=None),
        # 本轮用户消息的「落库副本」，必须被剔除
        SimpleNamespace(id=3, role="user", content=TURN, image_url=None, created_at=None, sender_id=None),
    ]

    async def _get_room(_room_id):
        return room

    async def _get_memories(_room_id):
        return []

    async def _get_history(_room_id):
        return list(history)

    async def _get_user(_uid):
        return None

    async def _none():
        return None

    async def _weather(_city):
        return ""

    svc._get_room = _get_room
    svc._get_memories = _get_memories
    svc._get_history = _get_history
    svc._get_user = _get_user
    svc._none = _none
    svc._weather_or_fallback = _weather
    svc._build_system_prompt = lambda *a, **k: "SYS"

    msgs = await svc.prepare_messages(1, TURN, None, None, exclude_msg_id=3)
    print("===== 修复后（exclude_msg_id=3） =====")
    for m in msgs:
        print(f'  {m["role"]:8s} | {m["content"]}')
    users = [m for m in msgs if m["role"] == "user"]
    hits = [m for m in users if m["content"] == TURN]
    assert len(users) == 2, f"期望 2 条 user（在吗 + 本轮），实际 {len(users)}"
    assert len(hits) == 1, f"本轮消息应只出现 1 次，实际 {len(hits)} 次"
    print("  -> OK：本轮消息只出现 1 次，新签名 exclude_msg_id 在 .so 中可用\n")

    msgs2 = await svc.prepare_messages(1, TURN, None, None)
    print("===== 修复前行为（不传 exclude_msg_id） =====")
    for m in msgs2:
        print(f'  {m["role"]:8s} | {m["content"]}')
    hits2 = [m for m in msgs2 if m["role"] == "user" and m["content"] == TURN]
    print(f"  -> 本轮消息出现 {len(hits2)} 次（这就是 AI 收到两条相同消息的原因）")

    assert len(hits2) == 2, "复现失败：旧路径下本应重复"
    print("\n全部断言通过。")


asyncio.run(main())
