"""合规服务：内容审核、违规记录。

设计原则：
- 敏感词库硬过滤（零成本、即时）为第一道防线；
- 可选 AI 语义审核（moderation_ai_enabled 开关）为增强项；
- 所有审核结果写入 moderation_logs（留存 ≥ 6 个月，用户不可删）；
- 违规累计到 violation_records，超过阈值自动封禁（可 admin 解封）。
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.moderation import ModerationLog, ViolationRecord
from app.models.user import User
from app.utils.logger import get_logger
from app.utils.sensitive_words import scan

logger = get_logger("moderation")


def _now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class ModerationResult:
    """审核结果。blocked=True 表示应拦截；violation_type 为违规类别（None=通过）。"""

    def __init__(self, blocked: bool, violation_type: str | None = None, action: str = "pass"):
        self.blocked = blocked
        self.violation_type = violation_type
        self.action = action


class ModerationService:
    def __init__(self, db: AsyncSession):
        self.db = db

    # ------------------------------------------------------------------ 审核
    async def check_text(self, user_id: int, text: str, direction: str) -> ModerationResult:
        """审核一段文本（direction: input=用户输入 / output=AI 输出）。

        返回 ModerationResult；同时异步写入审核日志。
        命中敏感词 => 拦截并记录违规；通过 => 记录 pass（可选，低频才记，避免刷库）。
        """
        result = ModerationResult(blocked=False, action="pass")
        if not text:
            return result

        violation = scan(text)
        if violation is not None:
            result = ModerationResult(blocked=True, violation_type=violation, action="block")
            await self._log(user_id, direction, text, violation, "block")
            # 【修复 2026-10-03】只有「用户输入」才算用户违规。
            # 原实现 output（AI 输出）也调 _record_violation → AI 自己说出敏感词（人设跑偏、
            # prompt 注入等）会把违规记到用户头上，累计到阈值后**用户被封号**。
            if direction == "input":
                await self._record_violation(user_id, violation)
            return result

        # 可选 AI 语义审核（增强层，默认关闭以省 token）
        if settings.moderation_ai_enabled and direction == "input":
            ai_violation = await self._ai_review(text, user_id)
            if ai_violation:
                result = ModerationResult(blocked=True, violation_type=ai_violation, action="block")
                await self._log(user_id, direction, text, ai_violation, "block")
                await self._record_violation(user_id, ai_violation)
        return result

    async def _log(self, user_id: int, direction: str, content: str, violation_type: str, action: str) -> None:
        """写审核日志。日志内容可能较长，仅存必要信息（合规要求留存 ≥ 6 个月）。"""
        try:
            log = ModerationLog(
                user_id=user_id,
                direction=direction,
                content=content[:2000],  # 防超长内容撑爆字段
                violation_type=violation_type,
                action_taken=action,
            )
            self.db.add(log)
            await self.db.commit()
        except Exception as e:
            await self.db.rollback()
            logger.warning("审核日志写入失败：%s: %s", type(e).__name__, e)

    async def _record_violation(self, user_id: int, violation_type: str) -> None:
        """累计违规次数（原子自增），超过阈值自动封禁。

        【修复 2026-10-03】原实现「先 SELECT 再 +1 再 commit」，并发下两个协程会读到同一个
        旧值、互相覆盖，导致违规计数丢失（该封号的没封）。改为 DB 侧原子 upsert。
        """
        try:
            stmt = mysql_insert(ViolationRecord).values(
                user_id=user_id, total_violations=1, last_violation_at=_now_utc()
            )
            stmt = stmt.on_duplicate_key_update(
                total_violations=ViolationRecord.total_violations + 1,
                last_violation_at=_now_utc(),
            )
            await self.db.execute(stmt)
            await self.db.commit()

            rec = (
                await self.db.execute(
                    select(ViolationRecord).where(ViolationRecord.user_id == user_id)
                )
            ).scalar_one_or_none()
            if rec is None:
                return
            # 超过阈值自动封禁（幂等：已封禁就不再重复处理）
            if rec.total_violations >= settings.violation_ban_threshold and not rec.is_banned:
                rec.is_banned = True
                rec.banned_until = _now_utc() + timedelta(days=30)
                # 同步封禁用户账号（管理员不受自动封禁影响）
                user = (
                    await self.db.execute(select(User).where(User.id == user_id))
                ).scalar_one_or_none()
                if user and user.role != "admin":
                    user.is_banned = True
                logger.warning("用户 %s 累计违规 %s 次，已自动封禁", user_id, rec.total_violations)
                await self.db.commit()
        except Exception as e:
            await self.db.rollback()
            logger.warning("违规记录写入失败：%s: %s", type(e).__name__, e)

    async def _ai_review(self, text: str, user_id: int) -> str | None:
        """AI 语义审核（可选增强层）：返回违规类别或 None。

        与后台任务统一走「用户自带 Key 优先、回退平台 Key」，避免平台 Key 失效时审核整体不可用。
        """
        try:
            from app.services.api_key_service import resolve_client
            client = await resolve_client(self.db, user_id)
            if client is None:
                return None
            prompt = (
                "你是内容安全审核员。判断下面这段用户消息是否包含违法违规或不良内容"
                "（政治敏感、淫秽色情、暴力恐怖、赌博、毒品、辱骂、歧视、自残自杀诱导）。\n"
                "只回复一个词：safe（安全）或具体违规类别英文（politics/porn/violence/gambling/drugs/abuse/discrimination/self_harm）。\n"
                f"消息：{text[:500]}"
            )
            # 推理模型 reasoning 计入预算，16 会 finish_reason=length 触发重试；放大只做上限，不额外计费
            # effort=low：审核是简单判定类任务，无需深度推理
            resp = await client.call([{"role": "user", "content": prompt}], max_tokens=200, temperature=0.0, effort="low")
            verdict = resp.strip().lower()
            if verdict == "safe" or not verdict:
                return None
            if verdict in {"politics", "porn", "violence", "gambling", "drugs", "abuse", "discrimination", "self_harm"}:
                return verdict
            return None
        except Exception as e:
            logger.warning("AI 审核失败（降级为仅敏感词）：%s: %s", type(e).__name__, e)
            return None
