# -*- coding: utf-8 -*-
"""部署后验证：委派「失败不落库」+ 主聊天预算 4096 + 流式重试（零 DB，LLM 用量极小）。

A) 上线确认（.so 常量 / 源码断言）
B) 在**线上编译后的 .so** 上重跑委派分支用例（stub 掉落库/审计，零 DB、零 LLM）
C) 流式：max_tokens=1 → 确认重试仍会触发（cap=2）；再用 4096 正常调一次确认不受影响
"""
import asyncio
import sys
import types

sys.path.insert(0, "/opt/solopalx/backend")

from app.services import delegation_service as d  # noqa: E402

_sent, _executed = [], []


async def _fake_reply(db, task, content):
    _sent.append(content)


async def _fake_log(db, task, decision, reason, score, usage=None):
    return None


async def _fake_exec(db, task, question, decision):
    _executed.append(question)


def _fake_schedule(*a, **k):
    async def _c():
        return None
    return _c()


d._log_decision = _fake_log
d._reply_private = _fake_reply
d._execute_in_group = _fake_exec
d.schedule_task = _fake_schedule

CANNED_DEAD = ("我不直接去群里问，但可以在群里提一嘴",
               "你是想问哪个群呀？还是想问哪件事",
               "现在群里在聊别的，我晚点再帮你问。",
               "我试着去问了，但一时没想好怎么开口")


def _mk(defer_count=0):
    return types.SimpleNamespace(
        id=1, private_room_id=2, user_id=9, character_id=3, defer_count=defer_count,
        original_request="帮我去群里问问大家周末有没有空",
        decision_status="evaluating", decision_reason=None, decision_confidence=None,
        evaluated_at=None, scheduled_at=None, refusal_message=None, alternative=None)


async def _apply(decision, defer_count=0, **kw):
    _sent.clear(); _executed.clear()
    t = _mk(defer_count)
    await d._apply_decision(None, t, decision=decision, reason="t", score=0.5, confidence=0.5, **kw)
    return t


async def main():
    print("========== A) 上线确认 ==========")
    import app.services.deepseek_client as dsc
    print("  _MAX_RETRY_TOKENS =", dsc._MAX_RETRY_TOKENS)
    print("  _stream_once:", hasattr(dsc.DeepSeekClient, "_stream_once"))
    deleg_src = open("app/services/delegation_service.py", encoding="utf-8").read() \
        if __import__("os").path.exists("app/services/delegation_service.py") else ""
    if not deleg_src:
        print("  (delegation_service.py 已被 clean 删除，按 .so 属性判断)")
    else:
        print("  委派源码已无伪造文案:", all(x not in deleg_src for x in CANNED_DEAD))
        print("  有 _mark_reply_failed:", "_mark_reply_failed" in deleg_src)
    print("  .so 有 _mark_reply_failed:", hasattr(d, "_mark_reply_failed"))
    h = open("app/websocket/handler.py", encoding="utf-8").read()
    print("  handler: 预算4096=%s EMPTY_REPLY=%s 无旧兜底=%s 导演复位处数=%s"
          % ("max_tokens=4096" in h, "EMPTY_REPLY" in h,
             'or "嗯…没听清' not in h, h.count("on_ai_reply_done")))
    assert dsc._MAX_RETRY_TOKENS == 8192, "A FAIL：重试上限不是 8192"
    assert hasattr(d, "_mark_reply_failed"), "A FAIL：.so 未更新"

    print("========== B) 委派分支（在线上 .so 上跑）==========")
    for dec in ("refused", "counter_offer", "clarified", "deferred"):
        t = await _apply(dec)
        assert not _sent, f"B FAIL：{dec} 仍发了消息 {_sent}"
        assert t.decision_status == "cancelled", f"B FAIL：{dec} 状态 {t.decision_status}"
        print("  %-14s 发送 0 条 | status=cancelled | %s" % (dec, t.decision_reason))
    t = await _apply("deferred", defer_count=2)
    assert not _sent and t.decision_status == "cancelled" and t.scheduled_at is None
    print("  %-14s 发送 0 条 | status=cancelled | 未排期" % "deferred超限")
    t = await _apply("clarified", reply_to_user="你是指哪个群呀？")
    assert _sent == ["你是指哪个群呀？"] and t.decision_status == "clarified"
    print("  %-14s 正常回复 %r" % ("clarified", _sent[0]))
    await _apply("refused", refusal_message=d._REFUSE_HARD_MSG)
    assert _sent == [d._REFUSE_HARD_MSG]
    print("  %-14s 硬红线产品文案仍回复" % "refused")
    print("  B OK")

    print("========== C) 流式重试与预算 ==========")
    tiny = [{"role": "user", "content": "你好"}]
    c1 = dsc.DeepSeekClient()
    out = "".join([x async for x in c1.stream(tiny, max_tokens=1)])
    print("  max_tokens=1 -> 正文 %d 字 | retried=%s retry_cap=%s"
          % (len(out), (c1.last_retry_info or {}).get("retried"),
             (c1.last_retry_info or {}).get("retry_max_tokens")))
    assert (c1.last_retry_info or {}).get("retried") is True, "C FAIL：重试没触发"
    assert (c1.last_retry_info or {}).get("retry_max_tokens") == 2, "C FAIL：重试预算不对"

    c2 = dsc.DeepSeekClient()
    out2 = "".join([x async for x in c2.stream(tiny, max_tokens=4096)])
    print("  max_tokens=4096 -> 正文 %d 字 | retried=%s | completion_tokens=%s"
          % (len(out2), (c2.last_usage or {}).get("retried"),
             (c2.last_usage or {}).get("completion_tokens")))
    assert out2, "C FAIL：4096 基础预算下正常调用却拿不到正文"
    print("  C OK")


asyncio.run(main())
print("POST_DEPLOY_VERIFY_DONE")
