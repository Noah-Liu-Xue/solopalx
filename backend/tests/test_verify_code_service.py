# -*- coding: utf-8 -*-
"""verify_code_service 全流程行为测试（mock SMTP，不连网、不连库）。

运行： python -B <PROJECT_ROOT>\backend\\tests\\test_verify_code_service.py

覆盖：发码/验码一次性、错误次数上限、过期、60s 重发间隔、每目的地日限额、
全站小时/日限额、用途隔离（reset 的码不能用于 login）、邮箱归一化、SMTP 未配置。
"""
import os
import sys
import time

sys.path.insert(0, _TEST_ROOT)
sys.dont_write_bytecode = True

from app.services import verify_code_service as v  # noqa: E402

_TEST_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

sent_log = []


def _fake_smtp(dest, code, purpose):
    sent_log.append((dest, purpose, code))
    return True, "ok"


v._smtp_send = _fake_smtp          # 短路真实 SMTP


def reset_state():
    v._codes.clear()
    v._send_gate.clear()
    v._ip_gate.clear()
    sent_log.clear()
    v._gh_key = ""
    v._gh_n = 0
    v._gd_key = ""
    v._gd_n = 0
    v.GLOBAL_HOURLY_LIMIT = 30
    v.GLOBAL_DAILY_LIMIT = 100
    v.IP_HOURLY_LIMIT = 6
    v.IP_DAILY_LIMIT = 20
    # 测试前提：SMTP「已配置」（_smtp_send 已被 mock，不会真发）；第 9 例会临时清空再恢复
    v.settings.smtp_host = "smtp.qq.com"
    v.settings.smtp_user = "test@example.com"


def fresh_code(dest, purpose, **kw):
    """发一条码并直接返回码值（测试用）。"""
    ok, msg = v.send_code(dest, purpose, **kw)
    assert ok, f"发送失败: {msg}"
    return sent_log[-1][2]


def main():
    print("== 1) 正常发码/验码，一次性消费 ==")
    reset_state()
    code = fresh_code("User@Test.COM ", "reset")
    # 归一化：大小写与首尾空格不影响验证
    ok, msg = v.verify_and_consume(" user@test.com ", "reset", code)
    assert ok, msg
    # 一次性：同一个码再用必须失败
    ok, msg = v.verify_and_consume("user@test.com", "reset", code)
    assert not ok and "请先获取" in msg, f"应已消费: {msg}"
    print("  OK  发码→验码成功；二次使用被拒（一次性）")

    print("== 2) 错误码 5 次后作废 ==")
    reset_state()
    code = fresh_code("a@b.com", "reset")
    for i in range(5):
        ok, msg = v.verify_and_consume("a@b.com", "reset", "000000" if code != "000000" else "111111")
        assert not ok
    ok, msg = v.verify_and_consume("a@b.com", "reset", code)   # 即便第 6 次输对也作废
    assert not ok and "重新获取" in msg, f"应已作废: {msg}"
    print("  OK  错 5 次后即便输对也作废")

    print("== 3) 过期作废 ==")
    reset_state()
    code = fresh_code("a@b.com", "login")
    key = ("a@b.com", "login")
    v._codes[key]["expire"] = time.monotonic() - 1        # 人为过期
    ok, msg = v.verify_and_consume("a@b.com", "login", code)
    assert not ok and "过期" in msg, msg
    print("  OK  过期码被拒")

    print("== 4) 用途隔离：reset 的码不能用于 login/bind ==")
    reset_state()
    code = fresh_code("a@b.com", "reset")
    for other in ("login", "bind"):
        ok, msg = v.verify_and_consume("a@b.com", other, code)
        assert not ok and "请先获取" in msg, f"{other} 不应通过: {msg}"
    print("  OK  跨用途验证被拒")

    print("== 5) 60 秒重发间隔 ==")
    reset_state()
    ok, _ = v.send_code("a@b.com", "reset")
    assert ok
    ok, msg = v.send_code("a@b.com", "reset")
    assert not ok and "频繁" in msg, msg
    # 把上次发送时间拨回 61 秒前 → 可以再发
    dest = "a@b.com"
    last_at, day, count = v._send_gate[dest]
    v._send_gate[dest] = (last_at - 61, day, count)
    ok, msg = v.send_code(dest, "reset")
    assert ok, msg
    print("  OK  60s 内拒绝、超时后放行")

    print("== 6) 每目的地每天 10 条上限 ==")
    reset_state()
    for i in range(10):
        ok, msg = v.send_code("a@b.com", "reset")
        assert ok, f"第{i+1}条不应被拒: {msg}"
        # 只测「日限额」，把 60s 重发间隔拨回去（保留当日计数）
        last_at, day, count = v._send_gate["a@b.com"]
        v._send_gate["a@b.com"] = (last_at - 61, day, count)
    ok, msg = v.send_code("a@b.com", "reset")
    assert not ok and "次数已用完" in msg, msg
    print("  OK  第 11 条被拒（每日上限）")

    print("== 7) 全站小时限额（默认 30）==")
    reset_state()
    v.GLOBAL_HOURLY_LIMIT = 3        # 测试时调小
    ok1 = v.send_code("a@b.com", "reset")[0]
    v._send_gate["a@b.com"] = (0, "1970-01-01", 0)   # 绕过 60s/日限额，只测全站
    ok2 = v.send_code("b@b.com", "reset")[0]
    v._send_gate["b@b.com"] = (0, "1970-01-01", 0)
    ok3 = v.send_code("c@b.com", "reset")[0]
    v._send_gate["c@b.com"] = (0, "1970-01-01", 0)
    ok4, msg4 = v.send_code("d@b.com", "reset")
    assert ok1 and ok2 and ok3, "前 3 条应成功"
    assert not ok4 and "频繁" in msg4, f"第 4 条应触发全站小时限额: {msg4}"
    print("  OK  全站第 4 条（限额 3）被拒")

    print("== 8) 全站日限额跨小时仍然生效 ==")
    reset_state()
    v.GLOBAL_DAILY_LIMIT = 2
    v._gh_key, _ = "x", 0            # 强制换小时窗口，验证日限额独立生效
    ok1 = v.send_code("a@b.com", "reset")[0]
    v._send_gate["a@b.com"] = (0, "1970-01-01", 0)
    ok2 = v.send_code("b@b.com", "reset")[0]
    v._send_gate["b@b.com"] = (0, "1970-01-01", 0)
    ok3, msg3 = v.send_code("c@b.com", "reset")
    assert ok1 and ok2 and not ok3, f"日限额应独立生效: {msg3}"
    print("  OK  换了小时窗口，日限额仍拦截")

    print("== 9) SMTP 未配置 ==")
    reset_state()
    v.settings.smtp_host = ""        # 临时清空
    ok, msg = v.send_code("a@b.com", "reset")
    assert not ok and "未配置" in msg, msg
    v.settings.smtp_host = "smtp.qq.com"
    print("  OK  未配置时给出明确提示")

    print("== 10) 邮箱格式校验 ==")
    reset_state()
    for bad in ("no-at-sign", "a@b", "中文@qq.com", ""):
        ok, msg = v.send_code(bad, "reset")
        assert not ok, f"{bad!r} 不应通过"
    print("  OK  非法邮箱全部被拒")

    print("== 11) 每来源 IP 限额（本例设为 2/小时）==")
    reset_state()
    v.IP_HOURLY_LIMIT = 2
    ok, msg = v.send_code("a@b.com", "reset", ip="1.2.3.4")
    assert ok, msg
    last_at, day, count = v._send_gate["a@b.com"]
    v._send_gate["a@b.com"] = (last_at - 61, day, count)   # 绕过 60s 间隔，只测 IP 维度
    ok, msg = v.send_code("b@b.com", "reset", ip="1.2.3.4")
    assert ok, msg
    last_at, day, count = v._send_gate["b@b.com"]
    v._send_gate["b@b.com"] = (last_at - 61, day, count)
    ok, msg = v.send_code("c@b.com", "reset", ip="1.2.3.4")
    assert not ok and "过于频繁" in msg, f"同 IP 第 3 条应被拒: {msg}"
    ok, msg = v.send_code("d@b.com", "reset", ip="5.6.7.8")   # 换 IP 不受影响
    assert ok, msg
    print("  OK  同 IP 第 3 条被拒（限额 2），换 IP 不受影响")

    print("== 12) 伪造 XFF 换 IP 绕过本层，全站限额仍兜底 ==")
    reset_state()
    v.GLOBAL_HOURLY_LIMIT = 2
    for i, dest in enumerate(("a@b.com", "b@b.com")):
        ok, _ = v.send_code(dest, "reset", ip=f"10.0.0.{i}")
        assert ok
        last_at, day, count = v._send_gate[dest]
        v._send_gate[dest] = (last_at - 61, day, count)
    ok, msg = v.send_code("c@b.com", "reset", ip="10.0.0.99")
    assert not ok and "频繁" in msg, msg
    print("  OK  换 IP 绕过按 IP 层后，全站小时限额兜底")

    print("VERIFY_CODE_SERVICE_ALL_OK")


main()
