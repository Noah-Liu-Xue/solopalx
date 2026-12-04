# -*- coding: utf-8 -*-
"""构造「AI 主动消息」跨房间提醒（/ws/notify）的展示字段。

客户端（Android 壳的 NotifyService）要按会话分组弹「微信式」通知，需要知道：
- 该会话用哪个头像（通知左侧大图）；
- 消息属于哪一类主动消息（私聊主动 / 群导演 / 委派 / 兑现约定）。

头像在 DB 里只存文件名（见 routers/characters.py、rooms.py 的上传接口），
这里统一拼成相对路径 ``/uploads/avatars/<filename>``；客户端再补服务器前缀。
返回空串表示没有头像，客户端回退到应用图标。
"""

_AVATAR_DIR = "/uploads/avatars/"


def avatar_path(*objs) -> str:
    """按顺序取第一个带头像的对象，返回其相对路径；都没有则返回空串。

    传入的通常是 (room, character)：群聊/私聊房间头像优先，其次角色头像。
    用 getattr 防御式取值，任何对象缺字段或为 None 都不会抛异常。
    """
    for o in objs:
        if o is None:
            continue
        name = getattr(o, "avatar_url", None)
        if name:
            name = str(name).strip()
            if not name:
                continue
            # 已经是完整 URL 或带路径前缀：原样返回，客户端会自己判断
            if name.startswith("http://") or name.startswith("https://") or name.startswith("/"):
                return name
            return _AVATAR_DIR + name
    return ""
