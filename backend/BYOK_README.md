# BYOK（用户自带 API Key）模块说明

## 一、功能概述

多用户模式下，平台不承担 AI API 费用。用户自行申请 DeepSeek / 智谱 GLM 的 API Key，
粘贴到应用内，后端验证有效后用 AES-256-GCM 加密保存。之后该用户聊天时，后端解密其
Key 并用于调用 AI。费用完全由用户自己的 Key 承担，平台不收取任何使用费、不代申请 Key、
不收集用户账号密码。

## 二、涉及改动

### 后端
| 文件 | 说明 |
| --- | --- |
| `app/utils/crypto.py` | AES-256-GCM 加解密工具，密钥来自 `ENCRYPTION_KEY` |
| `app/models/user_api_key.py` | `UserApiKey` 模型（每用户一行） |
| `app/services/api_key_service.py` | 验证 / 加密保存 / 查询 / 解密 / 删除 / 按用户解析客户端 |
| `app/services/deepseek_client.py` | `DeepSeekClient` 支持传入自定义 api_key/url/model |
| `app/services/chat_service.py` | 后台任务（记忆提取/故事评审）按房间 owner 用用户 Key |
| `app/services/story_service.py` | `StoryService` 支持传入 api_client |
| `app/routers/api_key.py` | POST/GET/DELETE `/api/user/api-key` + `/api/user/api-key/test` |
| `app/schemas/api_key.py` | 请求/响应模型 |
| `app/websocket/handler.py` | 聊天主流程优先用用户 Key，未配置则关闭连接并提示 |
| `app/main.py` | 注册路由 + API Key 接口限流 |
| `app/config.py` | 新增 `encryption_key` 配置项 |

### 前端
| 文件 | 说明 |
| --- | --- |
| `src/views/ApiKeyView.vue` | 「API Key 设置」页面（申请引导 / 粘贴验证 / 状态 / 更换 / 删除 / 测试） |
| `src/api/apiKey.ts` | API 封装 |
| `src/router/index.ts` | 新增 `/settings/api-key` 路由 |
| `src/views/SettingsView.vue` | 设置页新增「API Key」入口 |
| `src/composables/useWebSocket.ts` | 识别 4002 关闭码（未配置 Key），不再重连并提示 |
| `src/stores/chat.ts` | `failAllTurns` 支持自定义文案 |

## 三、接口清单

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/user/api-key` | 验证并保存 Key。入参 `{provider, apiKey}` |
| GET | `/api/user/api-key` | 查询状态 `{provider, keyHint, isActive}`（不返回完整 Key） |
| DELETE | `/api/user/api-key` | 删除 Key |
| POST | `/api/user/api-key/test` | 测试当前已保存 Key 的连接 |

验证失败返回 400 + 明确原因，`detail` 形如 `[KEY_INVALID] Key 无效或已过期…`，
错误码：`KEY_INVALID` / `KEY_FORBIDDEN` / `BALANCE_INSUFFICIENT` / `RATE_LIMITED` /
`NETWORK_TIMEOUT` / `NETWORK_ERROR` / `PROVIDER_ERROR` / `VERIFY_FAILED`。

## 四、配置加密密钥（重要）

1. 生成 32 字节随机密钥（base64 形式）：
   ```bash
   python -c "import secrets;print(secrets.token_urlsafe(32))"
   ```
2. 写入服务器 `.env`：
   ```
   ENCRYPTION_KEY=上面生成的字符串
   ```
3. 密钥不要和数据库密文放在同一处；改了密钥会导致已存 Key 无法解密，需用户重新设置。
4. 生产环境务必同时设置 `JWT_SECRET`（强随机）与 `DB_PASSWORD`（非默认）。

## 五、数据库迁移

项目用 `create_all` 建表；已有库请手动执行：

```bash
mysql -u root -p ai_gf < migrations/byok_user_api_keys.sql
```

## 六、测试步骤

1. 后端启动后，注册/登录一个用户。
2. 前端进入「设置 → API Key」，点击申请按钮跳转开放平台。
3. 粘贴一个真实 Key，点「验证并保存」：
   - 有效：提示「Key 有效，已激活」，状态区显示 `sk-...xxxx`。
   - 无效/欠费：红色错误提示对应原因。
4. 回到聊天页正常发消息，AI 应能正常回复（用你自己的 Key）。
5. 未设置 Key 时进入聊天页发消息，会被提示「请先设置 API Key」。
6. 验证安全：
   - `SELECT key_encrypted FROM user_api_keys;` 应看到 base64 密文，无明文。
   - 后端日志搜索 Key 前缀 `sk-`，不应出现完整 Key（仅 `key_hint` 后四位）。
7. 删除 Key 后聊天应再次提示去设置。

## 七、注意事项

- 主聊天流「严格」用用户 Key，未配置即拒绝（符合「不填 Key 不能用 AI」的验收标准）。
- 后台增值任务（记忆提取/故事评审等）优先用用户 Key，未配置时回退平台 Key 兜底，
  以保证不影响已配置用户的体验；AI 自主聊天等主动任务仍依赖平台 Key。
- 前端不长期保存完整 Key、不写 localStorage；Key 提交后前端输入框即清空。
