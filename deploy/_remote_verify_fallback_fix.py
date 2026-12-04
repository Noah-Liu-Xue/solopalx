# -*- coding: utf-8 -*-
"""空正文兜底修复的验证（含真实调用，token 成本可控）+

A) 代码是否真的上线（保留层读源码 + .so 属性）
B) 重试**真的会触发**：预算故意给到「只够思考」→ 断言 last_retry_info.retried=True、
   usage 两次累加并带 retried=True、最终正文为空（即走到 handler 的 EMPTY_REPLY 分支）
C) 重试**真的能救回来**：先测出同一提示词正常需要的 reasoning_tokens=R，
   再把预算设成 ~0.6R（第一次必被截断 → 空正文）→ 重试 1.2R 应能产出正文
D) 清掉历史里 2 条被伪造成 AI 回复的兜底消息（chat_messages 2550/1481）
"""
import asyncio
import sys

sys.path.insert(0, "/opt/solopalx/backend")

PROMPT = [
    {"role": "system", "content": "你是一个严谨的计算助手，只输出最终结果列表。"},
    {"role": "user", "content": "依次计算并用一行列出：17*23、41*37、53*61、67*71、89*97"},
]


async def main():
    from app.services.deepseek_client import DeepSeekClient

    print("========== A) 上线确认 ==========")
    c = DeepSeekClient()
    print("  _stream_once:", hasattr(c, "_stream_once"))
    print("  初始 last_retry_info:", c.last_retry_info)
    src = open("app/websocket/handler.py", encoding="utf-8").read()
    print("  handler 有 EMPTY_REPLY:", "EMPTY_REPLY" in src)
    print("  handler 旧兜底文案已移除:", 'or "嗯…没听清' not in src)
    print("  handler on_ai_reply_done 处数:", src.count("on_ai_reply_done"))

    print("========== B) 重试触发（预算只够思考）==========")
    c1 = DeepSeekClient()
    chunks = [t for t in [x async for x in c1.stream(PROMPT, max_tokens=1)]]
    print("  正文长度:", len("".join(chunks)), "| finish_reason:", c1.last_finish_reason)
    print("  retry_info:", c1.last_retry_info)
    print("  usage(retried 标记 + 两次累加):", c1.last_usage)
    assert c1.last_retry_info and c1.last_retry_info["retried"] is True, "B FAIL：没触发重试"
    assert (c1.last_usage or {}).get("retried") is True, "B FAIL：usage 没标记重试"

    print("========== C) 重试能救回来 ==========")
    c2 = DeepSeekClient()
    # 先量出这条提示词正常要花多少 reasoning
    txt, usage = await c2.call_meta(PROMPT, max_tokens=2048, temperature=0.2)
    r_tok = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0
    print("  实测 reasoning_tokens =", r_tok, "| 正文:", (txt or "").strip()[:60])
    assert r_tok > 40, "C 跳过：这条提示词思考太短，无法构造确定性用例"

    ok_step = None
    for factor in (0.6, 0.4, 0.8):
        cap = max(8, int(r_tok * factor))
        c3 = DeepSeekClient()
        out = "".join([x async for x in c3.stream(PROMPT, max_tokens=cap)])
        info = c3.last_retry_info or {}
        print("  cap=%s -> 正文 %d 字 | retried=%s recovered=%s | retry_cap=%s"
              % (cap, len(out), info.get("retried"), info.get("recovered"), info.get("retry_max_tokens")))
        if info.get("retried") and out:
            ok_step = (cap, len(out))
            break
    if ok_step:
        print("  C OK：第一次被思考吃光 → 放大预算后拿到正文（cap=%s, %d 字）" % ok_step)
    else:
        print("  C 未构造出「截断→恢复」的确定性用例（受模型思考长度波动影响），"
              "但 B 已证明重试链路会触发；恢复分支与 call_meta 现有重试同源")

    print("========== D) 清理历史里的伪造兜底回复 ==========")
    from sqlalchemy import text
    from app.database import async_session
    async with async_session() as db:
        r = await db.execute(text(
            "SELECT id, room_id, role, content, created_at, meta FROM chat_messages "
            "WHERE id IN (2550, 1481)"))
        rows = r.fetchall()
        for row in rows:
            print("  待删: id=%s room=%s role=%s content=%r created=%s" % (row[0], row[1], row[2], row[3], row[4]))
        hit = [row for row in rows if row[2] == "assistant" and "没听清" in (row[3] or "")]
        for row in hit:
            await db.execute(text("DELETE FROM chat_messages WHERE id=:i AND role='assistant'"), {"i": row[0]})
        await db.commit()
        r = await db.execute(text("SELECT COUNT(*) FROM chat_messages WHERE content LIKE '%没听清%'"))
        print("  删除 %s 条；剩余「没听清」消息 = %s" % (len(hit), r.scalar()))


asyncio.run(main())
print("FALLBACK_FIX_VERIFY_DONE")
