from datetime import datetime, date
from typing import Optional

from sqlalchemy import String, Text, Integer, Boolean, Date, DateTime, ForeignKey, Index, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class StoryCandidate(Base):
    """候选池：记录员抽取的关系事件，待主编评审。普通闲聊也可入池，后续被判 ignore。"""
    __tablename__ = "story_candidates"
    __table_args__ = (
        Index("idx_candidate_room_status", "room_id", "status", "created_at"),
        # 按角色清理/统计候选（删除角色、故事首页计数走 character_id）
        Index("idx_candidate_char", "character_id", "created_at"),
        # 撤回/删除消息时按 (room_id, source_message_id) 精确清理派生候选
        Index("idx_candidate_srcmsg", "room_id", "source_message_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("chat_rooms.id", ondelete="CASCADE"), nullable=False)
    character_id: Mapped[Optional[int]] = mapped_column(ForeignKey("characters.id", ondelete="SET NULL"), nullable=True)
    source_message_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # ---- 来源血缘（防污染：可追溯、可删除、可重建）----
    source_type: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)   # private / group
    event_type: Mapped[str] = mapped_column(String(30), default="日常", nullable=False)  # 约定/第一次/和解/情绪峰值/共同计划/日常
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    keywords: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)  # JSON 数组字符串
    emotion: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    relation_advance: Mapped[bool] = mapped_column(Boolean, default=False)
    first_time: Mapped[bool] = mapped_column(Boolean, default=False)
    conflict: Mapped[bool] = mapped_column(Boolean, default=False)
    promise: Mapped[bool] = mapped_column(Boolean, default=False)
    future_plan: Mapped[bool] = mapped_column(Boolean, default=False)
    # pending / ignored / fragment / chapter / merged
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class StoryChapter(Base):
    """故事篇章：只有被主编判为 chapter 的事件才成篇。"""
    __tablename__ = "story_chapters"
    __table_args__ = (
        Index("idx_chapter_room", "room_id", "chapter_no"),
        # 按角色聚合/统计篇章（故事首页分组、按角色删除走 character_id + chapter_no）
        Index("idx_chapter_char", "character_id", "chapter_no"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("chat_rooms.id", ondelete="CASCADE"), nullable=False)
    character_id: Mapped[Optional[int]] = mapped_column(ForeignKey("characters.id", ondelete="SET NULL"), nullable=True)
    chapter_no: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    summary: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    keywords: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)  # JSON 数组字符串
    emotion: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    event_type: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    importance: Mapped[int] = mapped_column(Integer, default=0)
    novelty: Mapped[int] = mapped_column(Integer, default=0)
    source_candidate_ids: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)  # JSON 数组
    # 合规：AI 生成内容隐式标识（ai_generated / service_provider / content_id / generated_at）
    ai_metadata: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)  # JSON
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class StoryState(Base):
    """每房间的故事模块运行状态：冷却、配额、评审计数、动态阈值。"""
    __tablename__ = "story_states"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("chat_rooms.id", ondelete="CASCADE"), nullable=False, unique=True)
    message_count_since_review: Mapped[int] = mapped_column(Integer, default=0)  # 距上次评审的消息数
    total_message_count: Mapped[int] = mapped_column(Integer, default=0)  # 总消息数（里程碑触发）
    last_review_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_chapter_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)  # 冷却用
    week_start: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    week_chapter_count: Mapped[int] = mapped_column(Integer, default=0)
    review_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)  # 当天主编调用计数用
    daily_review_count: Mapped[int] = mapped_column(Integer, default=0)
    threshold: Mapped[int] = mapped_column(Integer, default=6)  # 主编阈值，反馈闭环动态调整
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class StoryFeedback(Base):
    """用户行为反馈：收藏/编辑标题/重读/分享为正，删除/跳过为负。用于调整主编阈值。"""
    __tablename__ = "story_feedback"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("chat_rooms.id", ondelete="CASCADE"), nullable=False)
    chapter_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    action: Mapped[str] = mapped_column(String(20), nullable=False)  # favorite/edit/reread/share/delete/skip
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
