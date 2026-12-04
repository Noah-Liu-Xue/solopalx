"""只读复现：用「房间 owner 的真实 Key」跑一次主编评审（与线上完全同一客户端的同一调用）。"""
import asyncio
import json
import sys

sys.path.insert(0, "/opt/solopalx/backend")

from app.database import async_session  # noqa: E402
from app.services.chat_service import ChatService  # noqa: E402
from app.services.story_service import StoryService  # noqa: E402

ROOM = 2


async def main():
    async with async_session() as db:
        client = await ChatService(db)._client_for_room(ROOM)
        print("client:", type(client).__name__, "model:", getattr(client, "model", None))

        svc = StoryService(db, api_client=client)
        pend = await svc._get_pending_candidates(ROOM)
        state = await svc._get_or_create_state(ROOM)
        room = await svc._get_room(ROOM)
        chapters = await svc._get_chapters_meta(ROOM, room.character_id if room else None)
        lines = [
            {"candidate_id": c.id, "event_type": c.event_type, "summary": c.summary,
             "keywords": json.loads(c.keywords) if c.keywords else [], "emotion": c.emotion,
             "relation_advance": c.relation_advance, "first_time": c.first_time,
             "promise": c.promise, "future_plan": c.future_plan}
            for c in pend
        ]
        prompt = svc._editor_prompt(lines, chapters, state)
        try:
            raw, usage = await client.call_meta([{"role": "user", "content": prompt}],
                                                max_tokens=1600, temperature=0.2)
        except Exception as e:
            print("CALL RAISED:", type(e).__name__, str(e)[:300])
            return
        print("RAW_LEN=", len(raw or ""), "usage=", usage)
        print("RAW_HEAD=", repr((raw or "")[:300]))
        parsed = svc._parse_editor_json(raw, lines)
        ids = [p.get("candidate_id") for p in parsed if isinstance(p, dict)]
        pend_ids = [c.id for c in pend]
        print("PARSED n=", len(parsed), "ids=", ids)
        print("PEND  ids=", pend_ids)
        print("命中 =", len([i for i in ids if i in pend_ids]))
        print("decisions =", [p.get("decision") for p in parsed if isinstance(p, dict)])
    print("USERKEY_DONE")


asyncio.run(main())
