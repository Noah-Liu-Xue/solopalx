# 管理员方案 + 软删除/分页 说明文档

## 一、概述

本次为应用补齐两大能力：

1. **普通用户 / 管理员账号区分**：新增 `role` 字段（`user`/`admin`），管理员可查看并管理全站数据，所有管理员接口后端强制校验角色。
2. **软删除 + 分页/同步补齐**：消息删除/撤回改为软删除（`deleted_at`），角色删除改为软删除（`is_active`），消息历史已支持分页游标（`before_id`/`before_ts`）。

## 二、管理员账号

- **用户名**：`admin`
- **密码**：由 `.env` 的 `ADMIN_PASSWORD` 配置（强密码），**不写入代码、不写入 SQL**。
- **创建方式**：后端启动时自动创建（幂等）。若账号已存在但角色非 admin，会自动纠正为 admin。

### 配置方法

在 `.env` 中新增：

```
ADMIN_USERNAME=admin
ADMIN_PASSWORD=你的强密码
```

> ⚠️ 生产环境务必用强密码（含大小写字母+数字+特殊符号，长度 ≥ 12）。

## 三、后端接口

### 管理员接口（需 admin 角色，非 admin 返回 403）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/admin/stats` | 平台统计（用户/消息/角色/会话/章节/Key/今日新增） |
| GET | `/api/admin/users` | 用户列表（分页 + 关键字搜索） |
| GET | `/api/admin/users/{id}` | 用户详情（含角色列表、Key 后四位、消息数） |
| POST | `/api/admin/users/{id}/ban` | 封禁/解封（body: `{banned: bool}`） |
| PUT | `/api/admin/users/{id}/role` | 修改角色（body: `{role: "user"|"admin"}`） |
| DELETE | `/api/admin/users/{id}` | 软删除用户（封禁 + 保留数据） |
| GET | `/api/admin/audit-logs` | 审计日志（分页） |

所有管理员操作都会写入 `admin_audit_logs` 审计日志。

### 权限校验

- `get_current_user`：校验 JWT，封禁用户返回 403。
- `require_admin`：校验 `role == "admin"`，非 admin 返回 403。
- 前端路由守卫：非 admin 访问 `/admin` 自动重定向回首页（前端仅 UX 层，后端才是真正安全边界）。

## 四、软删除说明

- **消息**：删除/撤回仅置 `deleted_at` 时间戳，不物理删除；`get_history` 及所有 AI 上下文查询均过滤 `deleted_at IS NULL`。
- **角色**：删除仅置 `is_active=False`，并关闭其私聊房间的 AI；列表默认不显示已删角色。
- 数据可恢复，便于审计与误删回滚。

## 五、分页 / 增量同步

消息历史接口 `GET /api/rooms/{room_id}/messages` 支持：

- `limit`：每页条数（1~100，默认 25）
- `before_id` / `before_ts`：游标，取更早的消息（翻页 / 增量加载）
- 前端按 `conversation_id`（此处为 `room_id`）进入聊天页时分页拉取历史

## 六、测试方法

1. 启动后端（确保 `.env` 已配 `ADMIN_PASSWORD`）。
2. 用 `admin` + 强密码登录，前端「更多」菜单出现「管理后台」入口。
3. 普通用户登录后无「管理后台」入口，直接访问 `/admin` 被重定向，调 admin 接口返回 403。
4. 管理员封禁某用户后，该用户下次请求返回 403、无法登录。
5. 删除一条消息后，聊天页不再显示；数据库中该行 `deleted_at` 非空。
6. 管理员操作在「审计日志」页可查。

## 七、上线注意

- 后端改了 `.py` 需重新 Cython 编译（`build_cython.py compile → clean → systemctl restart solopalx`），详见项目部署流程。
- 已有库需执行 `migrations/admin_role_softdelete.sql`（新库 `create_all` 自动建表）。
- `.env` 新增 `ADMIN_USERNAME`、`ADMIN_PASSWORD`。
