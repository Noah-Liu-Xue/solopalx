# -*- coding: utf-8 -*-
"""后端部署：上传改动 → Cython 编译 → 迁移（幂等 ALTER）→ 重启 → 验证，失败自动回滚 .so。

顺序刻意做成「先编译并验证 import → 迁移 → 重启并验证服务 → 确认健康后才 clean 删源码」，
任何一步失败都能用备份的 .so 回滚，不会让服务起不来。

结果写 <PROJECT_ROOT>/deploy_result_backend.json，成功打印 DEPLOY_BACKEND_DONE_<nonce>。
"""
import base64
import json
import os
import sys
import time

import paramiko

# 仓库根目录（脚本位于 <repo>/deploy/ 下）
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

HOST = "YOUR_SERVER_IP"
PORT = 22
USER = "root"
PASSWORD = "<REDACTED_PASSWORD>"
BACKEND = "/opt/solopalx/backend"
RESULT = os.path.join(_ROOT, "deploy_result_backend.json")
NONCE = "BKD4M7"

# 固定上传：部署工具自身 + 迁移脚本（幂等，每次都要最新）。
# ⚠️ 其余文件一律在命令行显式声明（如 `deploy_backend.py app/services/x.py`）——
#    每个部署自解释改了什么，也避免「上传了可编译层的 .py 但不在本次编译目标里、
#    随后被 clean 删掉却没重编」这种自相矛盾的情况。
UPLOADS = [
    (os.path.join(_ROOT, "backend/migrate.py"), f"{BACKEND}/migrate.py"),
    (os.path.join(_ROOT, "deploy/build_cython.py"), f"{BACKEND}/build_cython.py"),
]

# 命令行追加的额外文件：传「相对 backend 的路径」，如
#   python deploy_backend.py app/services/chat_service.py
# 本地路径自动映射为 <PROJECT_ROOT>/backend/<相对路径>
LOCAL_BACKEND = os.path.join(_ROOT, "backend")
# 可编译层 = schemas/services/utils/middleware（与 build_cython.py 的 KEEP_PY_DIRS 互为补集）
COMPILABLE_DIRS = ("app/schemas/", "app/services/", "app/utils/", "app/middleware/")
# ⚠️ app/ 根目录下的单文件模块（config.py / database.py / main.py …）同样在可编译层
#    （build_cython.py 只排除 routers/websocket/models 三个**目录**），但它们不在上面任何
#    目录前缀下 → 必须单独列出，否则会「上传了 .py 却不重编 .so」：
#    Python 导入时 .so 优先于 .py，改动完全不生效（而且 clean 会把 .py 删掉，看着像没改）。
COMPILABLE_FILES = ("app/config.py", "app/database.py", "app/main.py")


def _is_compilable(rel: str) -> bool:
    return rel in COMPILABLE_FILES or rel.startswith(COMPILABLE_DIRS)


# 本次命令行传入的「可编译层」文件 → 只增量编译这些（全量编译实测约 11 分钟，增量几十秒）
ARGV_COMPILABLE = []
for _rel in sys.argv[1:]:
    _rel = _rel.replace("\\", "/").lstrip("/")
    UPLOADS.append((os.path.join(LOCAL_BACKEND, _rel.replace("/", os.sep)), f"{BACKEND}/{_rel}"))
    if _rel.endswith(".py") and _is_compilable(_rel):
        ARGV_COMPILABLE.append(_rel)
# 命令行只传了非可编译层（如 models/*.py、migrate.py）时，没有任何 .so 需要重建 → 跳过编译步骤
SKIP_COMPILE = bool(sys.argv[1:]) and not ARGV_COMPILABLE

# 本次会被重新编译覆盖的 .so（回滚用）：从上传列表动态推导
SO_TARGETS = []
for _local, _remote in UPLOADS:
    _rel = _remote[len(BACKEND) + 1:]
    if _rel.endswith(".py") and _is_compilable(_rel):
        SO_TARGETS.append(_rel[:-3] + "*.so")

result = {"steps": [], "ok": False}


def step(name, ok, detail=""):
    result["steps"].append({"name": name, "ok": bool(ok), "detail": str(detail)[:600]})
    print(f"[{'OK' if ok else 'FAIL'}] {name}: {detail}")


def main():
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, port=PORT, username=USER, password=PASSWORD, timeout=30,
              banner_timeout=30, auth_timeout=30, allow_agent=False, look_for_keys=False)
    step("ssh_connect", True, "connected")

    def run(cmd, timeout=600):
        _i, o, e = c.exec_command(cmd, timeout=timeout)
        out = o.read().decode("utf-8", "ignore")
        err = e.read().decode("utf-8", "ignore")
        return o.channel.recv_exit_status(), out, err

    def run_py(code, timeout=180):
        """在服务器 venv 里跑一段 Python。

        用 base64 管道传代码，彻底避开「多层引号 + 中文 + 换行」在 shell 里被吃掉的问题
        （历史上直接内联 -c 曾因引号被吞而校验结果全为 0）。
        """
        b64 = base64.b64encode(code.encode("utf-8")).decode("ascii")
        return run(
            f"cd {BACKEND} && echo {b64} | base64 -d | venv/bin/python - 2>&1 | tail -12",
            timeout=timeout,
        )

    ts = int(time.time())

    # 1) 上传
    sftp = c.open_sftp()
    for local, remote in UPLOADS:
        sftp.put(local, remote)
    sftp.close()
    step("upload", True, f"{len(UPLOADS)} files")

    # 2) 备份将被覆盖的 .so（保留目录结构，回滚时整体还原）
    backup_dir = f"{BACKEND}/so_bak_{ts}"
    backup_cmds = []
    for t in SO_TARGETS:
        d = os.path.dirname(t)
        backup_cmds.append(f"mkdir -p {backup_dir}/{d} && cp -a {t} {backup_dir}/{d}/ 2>/dev/null || true")
    if backup_cmds:
        rc, out, err = run(
            f"mkdir -p {backup_dir} && cd {BACKEND} && "
            + " ; ".join(backup_cmds)
            + f" ; find {backup_dir} -name '*.so' | wc -l"
        )
        step("backup_so", rc == 0, f"backup_dir={backup_dir} targets={SO_TARGETS} files={out.strip()}")
    else:
        # 本次只改了保留层（models/routers/websocket/migrate 等），没有 .so 会被覆盖 → 无需备份
        step("backup_so", True, "no .so targets (仅保留层改动，跳过备份)")

    def rollback(reason):
        r, o, e = run(
            f"cd {BACKEND} && cp -a {backup_dir}/. . 2>/dev/null || true; "
            f"rm -f build_cython.py; systemctl restart solopalx; sleep 4; systemctl is-active solopalx"
        )
        step("rollback", "active" in o, f"reason={reason} out={o.strip()[:200]}")

    # 3) 编译（.so 就地生成）
    # 增量模式：命令行只传了部分可编译文件时，只重编这些（几十秒）；
    # 全量模式（未传参）才会重编所有 .py，实测约 11 分钟——上一轮 clean 删掉了
    # cython_build 中间目录，所有 .c 都要重新生成。超时给到 1800s 兜底，
    # 若真被通道超时打断，编译其实已完成，用 recover_backend.py 续跑即可。
    if SKIP_COMPILE:
        step("cython_compile", True, "本次仅改动非可编译层（models/migrate 等），跳过编译")
    else:
        _targets = (" " + " ".join(ARGV_COMPILABLE)) if ARGV_COMPILABLE else ""
        # ⚠️ 输出用 tail -60 而不是 tail -25：Cython 的报错是「Error compiling Cython file +
        # 源码上下文 + 行号」这一整块，后面还跟着 Python traceback。tail 截得太短会把真正
        # 有用的那块（`undeclared name not builtin: ms` 之类）截掉，只剩无信息量的 traceback 尾。
        # 同时全量落盘到 /tmp/cython_compile.log，失败后可直接去服务器上翻。
        rc, out, err = run(
            f"cd {BACKEND} && venv/bin/python build_cython.py compile{_targets} 2>&1 "
            f"| tee /tmp/cython_compile.log | tail -60",
            timeout=1800,
        )
        ok = rc == 0 and "编译完成" in out
        step("cython_compile", ok, f"targets={ARGV_COMPILABLE or 'ALL'} rc={rc} {(out or err)[-1200:]}")
        if not ok:
            rollback("compile failed")
            raise RuntimeError("cython compile failed")

    # 4) import 冒烟：编译后的模块能否被 Python 正常加载（比直接重启更早暴露问题）
    #    除了老模块，额外校验记忆互通改造的接口是否真的编进了 .so
    #    （历史教训：「改完没生效」只有做一次真实调用/属性检查才暴露得出来）。
    rc, out, err = run_py(
        "import app.models.character, app.schemas.character, app.services.speech_service\n"
        "import app.models.role_memory, app.models.long_term_memory\n"
        "import app.services.cross_session as cs, app.services.layered_memory as lm, app.services.chat_service\n"
        "import app.services.director_service, app.services.autonomy\n"
        "from app.services.speech_service import strip_stage_directions as s\n"
        "print('IMPORT_OK')\n"
        "print('STRIP:', s('嗨（轻轻抱了抱你）在吗'))\n"
        "assert hasattr(cs, 'build_group_shared_memories'), 'build_group_shared_memories missing'\n"
        "assert hasattr(lm, 'search_long_term'), 'search_long_term missing'\n"
        "assert 'visibility' in app.models.role_memory.RoleMemory.__table__.columns, 'role_memories.visibility missing'\n"
        "assert 'last_seen_at' in app.models.role_memory.RoleMemory.__table__.columns, 'role_memories.last_seen_at missing'\n"
        "assert 'visibility' in app.models.long_term_memory.LongTermMemory.__table__.columns, 'ltm.visibility missing'\n"
        # 验证码服务：**不发真邮件**的签名自检。
        # 防一类隐蔽坑：async def 被 asyncio.to_thread 调用若写错（把协程函数丢进线程池），
        # 返回的是未执行的 coroutine 而不是元组，接口表现为 500——import 冒烟查不出来。
        # ① 同步入口喂一个非法邮箱（格式校验先失败，不会真的发信）→ 应返回 (False, 提示)；
        # ② 调用 send_code_async 应返回「协程对象」。
        # ⚠️ 别用 inspect.iscoroutinefunction/iscoroutine 判：Cython 编译出的协程**不被它们识别**
        #    （实测 hasattr(协程对象,'__await__')==True 而 iscoroutine==False），会误判回滚。
        "_vc = __import__('app.services.verify_code_service', fromlist=['send_code_async'])\n"
        "_c = _vc.send_code_async('not-an-email', 'reset')\n"
        "assert hasattr(_c, '__await__') and hasattr(_c, 'send'), f'send_code_async 未返回协程: {type(_c)}'\n"
        "_c.close()\n"
        "print('VERIFY_CODE_OK')\n"
        "print('MEM_API_OK')\n"
        # ---- 2026-10-05 故事链路修复：确认改动真的编进了 .so（不是只上传了 .py）----
        "import inspect\n"
        "import app.config as cfg\n"
        "assert 'db_password' in cfg.Settings.model_fields, 'config.db_password missing'\n"
        "assert cfg.settings.db_password, 'db_password 为空：DB_PASSWORD/DB_PASS 都没读到'\n"
        "print('CFG_OK db_password_len=%d' % len(cfg.settings.db_password))\n"
        "import app.services.story_service as ss\n"
        "import app.services.promise_service as ps\n"
        "assert hasattr(ss.StoryService, 'delete_owned_chapter'), 'delete_owned_chapter missing'\n"
        "assert hasattr(ss.StoryService, '_pending_count'), '_pending_count missing'\n"
        "assert hasattr(ss.StoryService, '_get_pending_candidates'), 'cand getter missing'\n"
        "assert ss.REVIEW_BATCH_LIMIT == 10 and ss.MAX_BATCHES_PER_REVIEW == 3 and ss.DAILY_REVIEW_QUOTA == 8, 'story quota consts wrong'\n"
        "assert ss.FALLBACK_CHAPTER_SCORE == 5, 'FALLBACK_CHAPTER_SCORE wrong'\n"
        "assert hasattr(app.services.chat_service.ChatService, '_group_story_owner'), '_group_story_owner missing'\n"
        "assert 'character_id' in inspect.signature(ps.maybe_extract_promise).parameters, 'promise character_id missing'\n"
        "_dummy = object.__new__(ss.StoryService)\n"
        "_dec = ss.StoryService._local_fallback_decision_from_dicts(_dummy, [\n"
        "    {'candidate_id': 1, 'event_type': '约定', 'promise': True, 'relation_advance': True},\n"
        "    {'candidate_id': 2, 'event_type': '和解', 'relation_advance': True},\n"
        "])\n"
        "print('FALLBACK:', _dec[0]['decision'], _dec[1]['decision'])\n"
        "assert _dec[0]['decision'] == 'chapter' and _dec[1]['decision'] == 'fragment', 'fallback thresholds wrong'\n"
        "print('STORY_API_OK')\n"
        # ---- 2026-10-05 空正文兜底修复：确认「思考吃光预算 → 重试」逻辑真的编进 .so ----
        "import app.services.deepseek_client as dsc\n"
        "assert hasattr(dsc.DeepSeekClient, '_stream_once'), '_stream_once missing'\n"
        "assert dsc._add_usage({'a': 1, 'b': {'c': 2}}, {'a': 2, 'b': {'c': 3}}) == {'a': 3, 'b': {'c': 5}}, '_add_usage wrong'\n"
        "import inspect as _ins\n"
        "_s = dsc.DeepSeekClient.stream\n"
        "assert 'max_tokens' in _ins.signature(_s).parameters, 'stream signature changed'\n"
        "print('STREAM_RETRY_API_OK')\n"
        # handler 是保留 .py 的层：风险是「忘了上传」，所以直接读线上源码断言改动已到位
        "_h = open('app/websocket/handler.py', encoding='utf-8').read()\n"
        "assert 'EMPTY_REPLY' in _h, 'handler 缺 EMPTY_REPLY 分支（未上传？）'\n"
        "assert 'or \"嗯…没听清' not in _h, 'handler 还在伪造兜底回复并落库'\n"
        "assert _h.count('on_ai_reply_done') == 4, 'handler 失败路径没复位群导演'\n"
        "print('HANDLER_OK')\n",
        timeout=240,
    )
    ok = ("IMPORT_OK" in out and "MEM_API_OK" in out
          and "CFG_OK" in out and "STORY_API_OK" in out
          and "STREAM_RETRY_API_OK" in out and "HANDLER_OK" in out)
    step("import_smoke", ok, (out or err)[-600:])
    if not ok:
        rollback("import smoke failed")
        raise RuntimeError("import smoke failed")

    # 5) 迁移（幂等：加 voice 列 + 记忆可见性/最近提起时间 + 回填 + 索引）
    rc, out, err = run(f"cd {BACKEND} && venv/bin/python migrate.py 2>&1 | tail -20", timeout=300)
    step("migrate", rc == 0, (out or err)[-500:])

    # 5b) 迁移结果落到 DB 才算数：直查 information_schema 确认列/索引真的建好了
    #     （ORM 模型里有列 ≠ 数据库里有列，NULL 迁移会静默通过）
    rc, out, err = run_py(
        "import asyncio\n"
        "from sqlalchemy import text\n"
        "from app.database import engine\n"
        "async def _main():\n"
        "    async with engine.connect() as conn:\n"
        "        r = await conn.execute(text(\n"
        "            \"SELECT TABLE_NAME, COLUMN_NAME FROM information_schema.COLUMNS \"\n"
        "            \"WHERE TABLE_SCHEMA=DATABASE() AND ((TABLE_NAME='role_memories' \"\n"
        "            \"AND COLUMN_NAME IN ('visibility','last_seen_at')) OR \"\n"
        "            \"(TABLE_NAME='long_term_memories' AND COLUMN_NAME='visibility') OR \"\n"
        "            \"(TABLE_NAME='story_candidates' AND COLUMN_NAME='source_type'))\"\n"
        "        ))\n"
        "        cols = {f'{t}.{c}' for t, c in r.fetchall()}\n"
        "        idx = await conn.execute(text(\n"
        "            \"SELECT DISTINCT INDEX_NAME FROM information_schema.STATISTICS \"\n"
        "            \"WHERE TABLE_SCHEMA=DATABASE() AND INDEX_NAME IN \"\n"
        "            \"('idx_role_mem_char_vis_id','idx_ltm_char_vis','idx_candidate_srcmsg')\"\n"
        "        ))\n"
        "        indexes = {x[0] for x in idx.fetchall()}\n"
        "        print('COLS:', sorted(cols))\n"
        "        print('IDX:', sorted(indexes))\n"
        "        need = {'role_memories.visibility', 'role_memories.last_seen_at', 'long_term_memories.visibility',\n"
        "                'story_candidates.source_type'}\n"
        "        need_idx = {'idx_role_mem_char_vis_id', 'idx_ltm_char_vis', 'idx_candidate_srcmsg'}\n"
        "        assert need <= cols, '缺少列: %s' % (need - cols)\n"
        "        assert need_idx <= indexes, '缺少索引: %s' % (need_idx - indexes)\n"
        "        print('DB_SCHEMA_OK')\n"
        "asyncio.run(_main())\n",
        timeout=120,
    )
    ok = "DB_SCHEMA_OK" in out
    step("db_schema_verify", ok, (out or err)[-400:])
    if not ok:
        rollback("db schema verify failed")
        raise RuntimeError("db schema verify failed")

    # 6) 重启并验证服务
    #    ⚠️ 重启后 uvicorn 要先做 DB/scheduler 初始化，**约 12~14 秒**才监听端口；
    #    只 sleep 5 会把「正常启动中」误判成失败（历史上曾因此认为 HTTP:000）。
    rc, out, err = run("systemctl restart solopalx && sleep 12 && systemctl is-active solopalx", timeout=180)
    step("restart", "active" in out, out.strip())
    rc2, out2, err2 = run(
        "journalctl -u solopalx --since '-60s' --no-pager | grep -iE 'traceback|error|exception' | tail -8"
        " ; echo '---LOG_END---'", timeout=60)
    log_bad = "Traceback" in out2
    step("log_check", not log_bad, (out2.strip()[:400] or "(no errors)"))

    if "active" not in out or log_bad:
        rollback("service unhealthy after restart")
        raise RuntimeError("service unhealthy")

    # 7) 确认健康后才删源码（clean）+ 清理编译脚本
    rc, out, err = run(f"cd {BACKEND} && venv/bin/python build_cython.py clean 2>&1 | tail -6 && rm -f build_cython.py", timeout=300)
    step("clean", rc == 0, (out or err)[-300:])

    # 8) 最终验证：服务 active + 接口可访问（带重试，避免刚重启还在监听前就判失败）
    rc, out, err = run(
        "systemctl is-active solopalx ; "
        "code=000; for i in $(seq 1 15); do "
        "code=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/) ; "
        "if [ \"$code\" = \"200\" ]; then break; fi; sleep 2; done; echo \"HTTP:$code\" ; "
        f"ls {BACKEND}/app/services/chat_service* {BACKEND}/app/services/cross_session* "
        f"{BACKEND}/app/models/role_memory* {BACKEND}/app/models/long_term_memory*",
        timeout=120,
    )
    step("final_check", "active" in out and "HTTP:200" in out, out.strip()[:500])

    c.close()
    result["ok"] = all(s["ok"] for s in result["steps"])
    with open(RESULT, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"DEPLOY_BACKEND_DONE_{NONCE} ok={result['ok']}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        result["ok"] = False
        result["error"] = repr(e)
        with open(RESULT, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print(f"DEPLOY_BACKEND_ERROR_{NONCE} {e!r}")
        raise SystemExit(1)
