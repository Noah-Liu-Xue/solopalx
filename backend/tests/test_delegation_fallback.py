# -*- coding: utf-8 -*-
"""「模型没产出内容 → 不伪造、不落库」的行为测试（零 DB、零 LLM）。

运行： python -B <PROJECT_ROOT>\backend\\tests\\test_delegation_fallback.py

覆盖两条链路：
  1) 委派（delegation_service._apply_decision）：`reply_to_user` 为空时必须**不发消息**、
     任务标记 cancelled；有内容时照常回复；确定性前置话术（硬红线等）不受影响。
  2) 主聊天（websocket/handler）：正文为空时不得再把兜底文案伪造成 AI 回复落库；
     基础预算应已是 4096（推理模型 reasoning 计入 max_tokens，预算不够会正文 0 字）。
"""
import asyncio
import os
import sys
import types

sys.path.insert(0, _TEST_ROOT)
sys.dont_write_bytecode = True

from app.services import delegation_service as d  # noqa: E402

_TEST_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_sent: list[str] = []
_executed: list[str] = []


async def _fake_reply(db, task, content):  # 替代真正落库+广播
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


def _mk(defer_count: int = 0):
    return types.SimpleNamespace(
        id=1, private_room_id=2, user_id=9, character_id=3, defer_count=defer_count,
        original_request="帮我去群里问问大家周末有没有空",
        decision_status="evaluating", decision_reason=None, decision_confidence=None,
        evaluated_at=None, scheduled_at=None, refusal_message=None, alternative=None,
    )


async def _apply(decision: str, defer_count: int = 0, **kw):
    _sent.clear()
    _executed.clear()
    task = _mk(defer_count)
    await d._apply_decision(None, task, decision=decision, reason="t", score=0.5,
                            confidence=0.5, **kw)
    return task


async def test_delegation_failure_does_not_persist():
    """reply_to_user 为空 → 不发消息、不落库、任务 cancelled。"""
    for decision in ("refused", "counter_offer", "clarified", "deferred"):
        task = await _apply(decision)
        assert not _sent, f"{decision} 仍发出了消息：{_sent}"
        assert task.decision_status == "cancelled", f"{decision} 状态应为 cancelled，实为 {task.decision_status}"
        assert task.decision_reason, f"{decision} 应留下失败原因"
        print(f"  OK  {decision:<14} 发送 0 条，status=cancelled（{task.decision_reason}）")

    # 延后超限 + 无回复：同样不落库、也不排期
    task = await _apply("deferred", defer_count=2)
    assert not _sent and task.decision_status == "cancelled"
    assert task.scheduled_at is None, "失败时不该偷偷排期"
    print("  OK  deferred超限   发送 0 条，status=cancelled，未排期")


async def test_delegation_success_still_replies():
    """reply_to_user 有内容 → 照常回复（不能把正常路径也掐了）。"""
    task = await _apply("clarified", reply_to_user="你是指哪个群呀？")
    assert _sent == ["你是指哪个群呀？"] and task.decision_status == "clarified"
    print(f"  OK  clarified      发送 {_sent[0]!r}")

    task = await _apply("deferred", reply_to_user="我晚点再帮你问。")
    assert _sent == ["我晚点再帮你问。"] and task.defer_count == 1 and task.scheduled_at is not None
    print(f"  OK  deferred       发送 {_sent[0]!r}，defer_count=1，已排期")

    # counter_offer：alternative 也是模型输出，可作为兜底（但绝不落到硬编码文案）
    await _apply("counter_offer", alternative="要不我在群里提一嘴？")
    assert _sent == ["要不我在群里提一嘴？"]
    print(f"  OK  counter_offer  使用模型给出的 alternative：{_sent[0]!r}")


async def test_deterministic_copy_untouched():
    """确定性前置检查传入的产品文案（硬红线等）照常回复。"""
    await _apply("refused", refusal_message=d._REFUSE_HARD_MSG)
    assert _sent == [d._REFUSE_HARD_MSG], _sent
    print(f"  OK  硬红线 refuse   仍回复（{d._REFUSE_HARD_MSG[:14]}…）")

    await _apply("accepted")
    assert _executed and not _sent, "accepted 应走群内执行、不经私聊回复"
    print("  OK  accepted       走群内执行，私聊发送 0 条")


def test_source_guards():
    """源码级回归守卫：被移除的伪造文案不得复活，主聊天预算不得被改回 2048。"""
    deleg = open(os.path.join(_TEST_ROOT, "app/services/delegation_service.py")), encoding="utf-8").read()
    for dead in ("我不直接去群里问，但可以在群里提一嘴",
                 "你是想问哪个群呀？还是想问哪件事",
                 "现在群里在聊别的，我晚点再帮你问。",
                 "我试着去问了，但一时没想好怎么开口"):
        assert dead not in deleg, f"委派里又出现了伪造文案：{dead}"
    print("  OK  委派源码已无 4 处伪造文案")

    handler = open(os.path.join(_TEST_ROOT, "app/websocket/handler.py")), encoding="utf-8").read()
    assert 'or "嗯…没听清' not in handler, "handler 又在伪造 AI 回复"
    assert "EMPTY_REPLY" in handler, "handler 缺 EMPTY_REPLY 分支"
    assert "max_tokens=4096" in handler, "主聊天基础预算应已提到 4096"
    assert handler.count("on_ai_reply_done") == 4, "失败路径未复位群导演"
    print("  OK  handler：空正文不落库 / EMPTY_REPLY / 预算 4096 / 群导演复位")

    dsc = open(os.path.join(_TEST_ROOT, "app/services/deepseek_client.py")), encoding="utf-8").read()
    assert "_MAX_RETRY_TOKENS = 8192" in dsc, "流式重试上限应放到 8192（否则 4096 基础预算下重试失效）"
    assert "_stream_once" in dsc, "流式空正文重试缺失"
    print("  OK  deepseek_client：流式空正文重试 + 重试上限 8192")


async def main():
    print("== 委派：失败不落库 ==")
    await test_delegation_failure_does_not_persist()
    print("== 委派：正常路径不被误伤 ==")
    await test_delegation_success_still_replies()
    print("== 委派：确定性产品文案保留 ==")
    await test_deterministic_copy_untouched()
    print("== 源码级回归守卫 ==")
    test_source_guards()
    print("DELEGATION_FALLBACK_OK")


if __name__ == "__main__":
    asyncio.run(main())
