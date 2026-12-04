"""AI 角色跨会话记忆 ORM 模型（表 role_memories）。

关于 content_hash（内容指纹）—— 新增字段，写入/回填口径必须一致：

* 用途：DB 级去重。同一角色下「同一条记忆换个说法/多个标点」会重复入库，
  重复行会把重要内容挤出召回注入窗口（召回是 character_id + ORDER BY id DESC LIMIT 60）。
  因此在 (character_id, content_hash) 上建唯一索引，从数据库层拦住完全重复的记忆。
* 口径：`md5(_norm_memory_text(content))` 的 32 位小写十六进制（见
  app/services/cross_session.py::_norm_memory_text：去标点/空白 + 去开头的
  群里/用户/角色/AI角色 前缀）。应用层写入时自己计算并写入该字段。
  归一化后为空的内容写 NULL（不参与唯一约束），避免空内容互相冲突。
* 回填要求：**唯一索引必须在存量数据回填 content_hash 之后才能创建**。
  存量行的 content_hash 是从 NULL 开始的；NULL 在 MySQL 唯一索引中「彼此不冲突」，
  若不回填就直接建索引，同一角色的重复记忆会全部以 NULL 存续，
  唯一索引形同虚设、重复行依旧会挤占召回窗口。回填/去重/建索引由
  backend/migrate.py::ensure_memory_indexes() 幂等完成（SQL 留档见
  backend/migrations/memory_indexes.sql）。
* 注意：content_hash 允许 NULL，且 MySQL（含 5.7）唯一索引对 NULL 不生效
  （多行 NULL 视为互不相同），因此旧数据必须回填；回填由迁移脚本负责，
  应用层不要依赖「数据库会自动计算哈希」。
"""

from datetime import datetime
from typing import Optional

from sqlalchemy import String, Text, Integer, ForeignKey, DateTime, Index, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class RoleMemory(Base):
    """AI 角色跨会话的全局记忆（角色视角，与房间绑定的 memories 区分）。

    角色记得的「事实/进展」跨会话共享，注入私聊/群聊/委派 Prompt；
    room_id 标记记忆来源（可为空），同一事实去重后写入。
    """
    __tablename__ = "role_memories"
    __table_args__ = (
        # 召回主路径：WHERE character_id = ? ORDER BY id DESC LIMIT 60
        # （覆盖过滤 + 排序，避免 filesort；created_at 不参与排序故单独保留旧索引）
        Index("idx_role_mem_char_id", "character_id", "id"),
        # 房间维度召回/清理：WHERE character_id = ? AND room_id = ? ORDER BY id DESC
        Index("idx_role_mem_char_room_id", "character_id", "room_id", "id"),
        # 按可见性召回（群聊只读 public）：WHERE character_id = ? AND visibility = ? ORDER BY id DESC
        Index("idx_role_mem_char_vis_id", "character_id", "visibility", "id"),
        # 原有索引，保留（character_id + created_at 的按时间查询/清理仍在用）
        Index("idx_character", "character_id", "created_at"),
        # 内容指纹唯一约束：同一角色下同一归一化内容只允许一行。
        # ⚠️ content_hash 允许 NULL，MySQL 唯一索引对 NULL 不生效（多行 NULL 不冲突），
        #    因此：旧数据必须先用 migrate.py::ensure_memory_indexes() 回填 content_hash
        #    并去重，唯一索引才真正起作用；应用层写入时必须写入
        #    md5(_norm_memory_text(content))，否则约束拦不住重复。
        #    全新库由 create_all 直接按此定义建索引；存量库由迁移脚本负责创建。
        UniqueConstraint("character_id", "content_hash", name="uk_role_mem_char_hash"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    character_id: Mapped[int] = mapped_column(ForeignKey("characters.id", ondelete="CASCADE"), nullable=False)
    room_id: Mapped[int | None] = mapped_column(ForeignKey("chat_rooms.id", ondelete="SET NULL"), nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # 记忆可见性 —— 「拟真隔离」的核心开关：
    #   private：私聊里发生过的事，只有当事角色自己知道，**绝不进入任何群聊 prompt**；
    #   public ：群里公开说过/发生过的事，角色在任何场合（私聊、别的群）都能回忆起来
    #            —— 记忆跟着角色走，但只在公开场合流露公开的那部分。
    # 同一条事实先在私聊说、后在群里说时，add_role_memory 会把它**升级**为 public
    # （更公开的口径胜出）；反向永不降级。
    # 存量数据由 migrate.py::ensure_memory_visibility 按 source_type 回填
    # （source_type='group' → public，其余 → private）。
    visibility: Mapped[str] = mapped_column(
        String(16), default="private", server_default="private", nullable=False
    )
    # 最近一次被提起的时间（含「命中重复记忆」时的刷新）。
    # 召回打分的时间衰减必须用它而不是 created_at：
    # 否则一件被天天提起的事会因为首次记录很旧而衰减到被挤出候选窗口
    # —— 表现为「明明聊过很多次，它却说不知道」。
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    # 归一化内容 MD5（32 位十六进制）：md5(_norm_memory_text(content)）。
    # NULL 表示「存量未回填」或「归一化后为空（无意义内容，不参与唯一约束）」。
    content_hash: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    importance: Mapped[int] = mapped_column(Integer, default=3)
    # ---- 来源血缘（防污染：可追溯、可删除、可重建）----
    source_type: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)   # private / group
    source_id: Mapped[Optional[int]] = mapped_column(nullable=True)                 # 来源消息 id（chat_messages.id）
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
