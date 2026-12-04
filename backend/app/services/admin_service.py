from sqlalchemy import select, func, desc
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.models.character import Character
from app.models.chat_room import ChatRoom
from app.models.message import ChatMessage
from app.models.story import StoryChapter
from app.models.admin_audit_log import AdminAuditLog
from app.models.user_api_key import UserApiKey
from app.models.moderation import ModerationLog, ViolationRecord, Complaint
from app.config import settings
from app.utils.time import utc_iso as _iso, CHINA_TZ


class AdminService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def audit(
        self,
        admin: User,
        action: str,
        target_type: str | None = None,
        target_id: int | None = None,
        detail: dict | None = None,
        ip: str | None = None,
    ) -> None:
        """写一条审计日志（不阻塞主流程，异常只告警）。"""
        try:
            self.db.add(
                AdminAuditLog(
                    admin_id=admin.id,
                    admin_username=admin.username,
                    action=action,
                    target_type=target_type,
                    target_id=target_id,
                    detail=detail,
                    ip=ip,
                )
            )
            await self.db.commit()
        except Exception:
            await self.db.rollback()

    async def stats(self) -> dict:
        """平台统计：用户数、角色数、会话数、消息数、故事章节数、今日新增用户/消息。"""
        total_users = (await self.db.execute(select(func.count(User.id)))).scalar() or 0
        total_characters = (await self.db.execute(select(func.count(Character.id)))).scalar() or 0
        total_rooms = (await self.db.execute(select(func.count(ChatRoom.id)))).scalar() or 0
        total_messages = (await self.db.execute(select(func.count(ChatMessage.id)))).scalar() or 0
        total_chapters = (await self.db.execute(select(func.count(StoryChapter.id)))).scalar() or 0
        total_api_keys = (await self.db.execute(select(func.count(UserApiKey.user_id)))).scalar() or 0
        banned = (await self.db.execute(
            select(func.count(User.id)).where(User.is_banned == True)  # noqa: E712
        )).scalar() or 0
        admins = (await self.db.execute(
            select(func.count(User.id)).where(User.role == "admin")
        )).scalar() or 0

        # 今日新增（按「中国时区当天 0 点」换算成 naive UTC 边界）
        # 【BUG 修复 2026-10-03】原用 datetime.now().date()（服务器时区 UTC 的日期），
        # 与中国用户认知的「今天」差 8 小时（北京 0:00~8:00 的新增会被算到前一天）。
        from datetime import datetime, time as _time, timezone
        china_midnight = datetime.combine(datetime.now(CHINA_TZ).date(), _time.min, tzinfo=CHINA_TZ)
        today_start = china_midnight.astimezone(timezone.utc).replace(tzinfo=None)
        today_users = (await self.db.execute(
            select(func.count(User.id)).where(User.created_at >= today_start)
        )).scalar() or 0
        today_messages = (await self.db.execute(
            select(func.count(ChatMessage.id)).where(ChatMessage.created_at >= today_start)
        )).scalar() or 0

        return {
            "total_users": total_users,
            "total_admins": admins,
            "banned_users": banned,
            "total_characters": total_characters,
            "total_rooms": total_rooms,
            "total_messages": total_messages,
            "total_chapters": total_chapters,
            "total_api_keys": total_api_keys,
            "today_users": today_users,
            "today_messages": today_messages,
        }

    async def list_users(self, page: int = 1, page_size: int = 20, keyword: str | None = None) -> dict:
        q = select(User)
        if keyword:
            like = f"%{keyword}%"
            q = q.where(User.username.like(like) | User.nickname.like(like))
        total = (await self.db.execute(select(func.count()).select_from(q.subquery()))).scalar() or 0
        rows = (
            await self.db.execute(
                q.order_by(desc(User.created_at)).offset((page - 1) * page_size).limit(page_size)
            )
        ).scalars().all()
        items = []
        for u in rows:
            msg_count = (await self.db.execute(
                select(func.count(ChatMessage.id)).where(ChatMessage.sender_id == u.id)
            )).scalar() or 0
            items.append({
                "id": u.id,
                "username": u.username,
                "nickname": u.nickname,
                "role": u.role,
                "is_banned": u.is_banned,
                "avatar_url": u.avatar_url,
                "message_count": msg_count,
                "created_at": _iso(u.created_at),
            })
        return {"total": total, "page": page, "page_size": page_size, "items": items}

    async def get_user_detail(self, user_id: int) -> dict | None:
        u = (await self.db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        if u is None:
            return None
        characters = (
            await self.db.execute(
                select(Character).where(Character.owner_id == user_id).order_by(desc(Character.created_at))
            )
        ).scalars().all()
        rooms = (
            await self.db.execute(
                select(ChatRoom).where(ChatRoom.owner_id == user_id).order_by(desc(ChatRoom.created_at))
            )
        ).scalars().all()
        msg_count = (await self.db.execute(
            select(func.count(ChatMessage.id)).where(ChatMessage.sender_id == user_id)
        )).scalar() or 0
        api_key = (await self.db.execute(
            select(UserApiKey).where(UserApiKey.user_id == user_id)
        )).scalar_one_or_none()

        return {
            "id": u.id,
            "username": u.username,
            "nickname": u.nickname,
            "role": u.role,
            "is_banned": u.is_banned,
            "avatar_url": u.avatar_url,
            "city": u.city,
            "birthday": _iso(u.birthday),
            "created_at": _iso(u.created_at),
            "message_count": msg_count,
            "character_count": len(characters),
            "room_count": len(rooms),
            "api_key_hint": api_key.key_hint if api_key else None,
            "characters": [
                {"id": c.id, "name": c.name, "identity": c.identity, "is_active": c.is_active}
                for c in characters
            ],
        }

    async def set_ban(self, user_id: int, banned: bool) -> bool:
        u = (await self.db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        if u is None:
            return False
        # 不允许封禁/降级其他管理员
        if u.role == "admin":
            return False
        u.is_banned = banned
        await self.db.commit()
        return True

    async def set_role(self, user_id: int, role: str) -> bool:
        u = (await self.db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        if u is None:
            return False
        if role not in ("user", "admin"):
            return False
        u.role = role
        await self.db.commit()
        return True

    async def delete_user(self, user_id: int) -> bool:
        u = (await self.db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        if u is None:
            return False
        if u.role == "admin":
            return False
        # 软删除：标记封禁 + 清空昵称标识，保留数据供审计
        u.is_banned = True
        u.nickname = u.nickname or u.username
        await self.db.commit()
        return True

    async def list_audit_logs(self, page: int = 1, page_size: int = 50) -> dict:
        total = (await self.db.execute(select(func.count(AdminAuditLog.id)))).scalar() or 0
        rows = (
            await self.db.execute(
                select(AdminAuditLog)
                .order_by(desc(AdminAuditLog.created_at))
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        ).scalars().all()
        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "items": [
                {
                    "id": r.id,
                    "admin_id": r.admin_id,
                    "admin_username": r.admin_username,
                    "action": r.action,
                    "target_type": r.target_type,
                    "target_id": r.target_id,
                    "detail": r.detail,
                    "ip": r.ip,
                    "created_at": _iso(r.created_at),
                }
                for r in rows
            ],
        }

    # ------------------------------------------------------------------ 合规：审核日志 / 违规记录
    async def list_moderation_logs(self, page: int = 1, page_size: int = 50, direction: str | None = None) -> dict:
        q = select(ModerationLog)
        if direction in ("input", "output"):
            q = q.where(ModerationLog.direction == direction)
        total = (await self.db.execute(select(func.count()).select_from(q.subquery()))).scalar() or 0
        rows = (
            await self.db.execute(
                q.order_by(desc(ModerationLog.created_at)).offset((page - 1) * page_size).limit(page_size)
            )
        ).scalars().all()
        return {
            "total": total, "page": page, "page_size": page_size,
            "items": [
                {
                    "id": r.id, "user_id": r.user_id, "direction": r.direction,
                    "content": r.content, "violation_type": r.violation_type,
                    "action_taken": r.action_taken,
                    "created_at": _iso(r.created_at),
                }
                for r in rows
            ],
        }

    async def list_violation_records(self, page: int = 1, page_size: int = 50) -> dict:
        total = (await self.db.execute(select(func.count(ViolationRecord.id)))).scalar() or 0
        rows = (
            await self.db.execute(
                select(ViolationRecord)
                .order_by(desc(ViolationRecord.total_violations))
                .offset((page - 1) * page_size).limit(page_size)
            )
        ).scalars().all()
        # 批量取用户，避免逐行查库（N+1）
        uid_map: dict[int, User] = {}
        uids = {r.user_id for r in rows}
        if uids:
            ures = await self.db.execute(select(User).where(User.id.in_(uids)))
            uid_map = {u.id: u for u in ures.scalars().all()}
        items = []
        for r in rows:
            u = uid_map.get(r.user_id)
            items.append({
                "user_id": r.user_id,
                "username": u.username if u else None,
                "total_violations": r.total_violations,
                "is_banned": r.is_banned,
                "banned_until": _iso(r.banned_until),
                "last_violation_at": _iso(r.last_violation_at),
            })
        return {"total": total, "page": page, "page_size": page_size, "items": items}

    async def unban_violation(self, user_id: int) -> bool:
        """解封因违规被封禁的用户（清空违规计数）。"""
        r = (await self.db.execute(select(ViolationRecord).where(ViolationRecord.user_id == user_id))).scalar_one_or_none()
        if r is None:
            return False
        r.is_banned = False
        r.banned_until = None
        r.total_violations = 0
        u = (await self.db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        if u:
            u.is_banned = False
        await self.db.commit()
        return True

    # ------------------------------------------------------------------ 合规：投诉处理
    async def list_complaints(self, page: int = 1, page_size: int = 50, status: str | None = None) -> dict:
        q = select(Complaint)
        if status:
            q = q.where(Complaint.status == status)
        total = (await self.db.execute(select(func.count()).select_from(q.subquery()))).scalar() or 0
        rows = (
            await self.db.execute(
                q.order_by(desc(Complaint.created_at)).offset((page - 1) * page_size).limit(page_size)
            )
        ).scalars().all()
        # 批量取用户，避免逐行查库（N+1）
        cuid_map: dict[int, User] = {}
        cuids = {c.user_id for c in rows}
        if cuids:
            cures = await self.db.execute(select(User).where(User.id.in_(cuids)))
            cuid_map = {u.id: u for u in cures.scalars().all()}
        items = []
        for c in rows:
            u = cuid_map.get(c.user_id)
            items.append({
                "id": c.id, "user_id": c.user_id, "username": u.username if u else None,
                "type": c.type, "description": c.description, "status": c.status,
                "admin_reply": c.admin_reply,
                "created_at": _iso(c.created_at),
                "resolved_at": _iso(c.resolved_at),
            })
        return {"total": total, "page": page, "page_size": page_size, "items": items}

    async def resolve_complaint(self, complaint_id: int, status: str, reply: str | None) -> bool:
        from app.services.compliance_service import ComplaintService
        svc = ComplaintService(self.db)
        return await svc.resolve(complaint_id, status, reply)

    # ------------------------------------------------------------------ 合规信息
    async def compliance_info(self) -> dict:
        """合规信息展示：所用模型、备案号（如有）、安全评估等。"""
        return {
            "app_name": settings.app_name,
            "ai_models": [
                {"provider": "DeepSeek", "model": settings.deepseek_model, "filing_no": "", "note": "调用已备案大模型 API，需完成大模型登记"},
            ],
            "algorithm_filing_no": "",  # 如有算法备案，填入
            "security_assessment": "",   # 安全评估报告（如有）
            "data_location": "境内存储",
            "moderation_enabled": True,
            "ai_moderation_enabled": settings.moderation_ai_enabled,
            "violation_ban_threshold": settings.violation_ban_threshold,
        }
