# 合规改造说明文档

本项目（AI 角色陪伴应用）针对《生成式人工智能服务管理暂行办法》《人工智能拟人化互动服务管理暂行办法》《互联网信息服务深度合成管理规定》《人工智能生成合成内容标识办法》等法规，完成了以下合规改造。

## 一、已实现的合规能力

### 1. 内容安全审核（双向）
- **位置**：`app/services/moderation_service.py` + `app/utils/sensitive_words.py`
- **机制**：
  - 用户输入（input）和 AI 输出（output）均经过本地敏感词库硬过滤；
  - 可选 AI 语义审核（`MODERATION_AI_ENABLED=true` 开启，默认关闭以省 token）；
  - 命中违规 → 拦截该条消息 + 写入 `moderation_logs` + 累计 `violation_records`；
  - 累计违规达到阈值（默认 10 次，`VIOLATION_BAN_THRESHOLD` 可配）自动封禁用户。
- **审核日志**留存 ≥ 6 个月，用户不可删除。

### 2. AI 生成内容标识
- **显式标识**：故事篇章正文末尾自动追加「（本内容由 AI 生成）」。
- **隐式标识**：`story_chapters.ai_metadata` 字段写入 JSON：
  ```json
  {"ai_generated": true, "service_provider": "AI 角色陪伴", "content_id": "章节ID", "generated_at": "生成时间"}
  ```

### 3. 防沉迷与情感依赖保护
- 单次连续使用 ≥ 60 分钟（`USAGE_REMIND_SECONDS`）弹出休息提醒；
- 每日使用 ≥ 3 小时（`USAGE_DAILY_LIMIT_SECONDS`）强制休息，暂停 AI 回复；
- 未成年人每日上限 1 小时（`MINOR_DAILY_LIMIT_SECONDS`）；
- 检测到自残/自杀倾向 → 插入心理援助提示（热线 `MENTAL_HEALTH_HOTLINE`，默认 400-161-9995）；
- 设置页提供「使用时长提醒」开关。

### 4. 未成年人保护
- `users.is_minor` 字段标识未成年用户；
- 未成年用户每日使用时长限制（1 小时）；
- 首页/聊天页可展示未成年模式标识（字段已就绪）。

### 5. 投诉与申诉
- 用户：`POST /api/user/complaints` 提交、`GET /api/user/complaints` 查询；
- 管理员：`GET /api/admin/complaints` 查看、`POST /api/admin/complaints/{id}/resolve` 处理；
- 处理时限 7 个工作日（提示语已明确）。

### 6. 数据安全与个人信息保护
- 数据导出：`GET /api/user/data/export`（JSON）；
- 数据删除：`DELETE /api/user/data`（不可恢复，符合《个人信息保护法》删除权）；
- 首次使用弹出《用户协议与隐私政策》，必须同意才能使用；
- 数据存储于境内服务器。

### 7. 实名认证（预留）
- `users.phone_number` / `is_verified` 字段已就绪；
- 当前未接短信服务商，`REQUIRE_VERIFIED_FOR_CHAT=false`（暂不强制）；
- 后续接入短信验证码后，将该配置置为 `true` 即可强制实名后才能聊天。

### 8. 合规信息展示
- 管理后台「合规」Tab 展示：所用模型及备案号、算法备案号、数据存储位置、审核状态等；
- 后端接口：`GET /api/admin/compliance`。

## 二、数据库迁移

执行 `migrations/compliance.sql`（含 3 个 ALTER + 3 张新表）。新库启动时 `create_all` 自动建表；已有库需手动执行该 SQL。

## 三、配置项（.env）

```bash
# 应用名称（用于 AI 内容隐式标识）
APP_NAME=AI 角色陪伴
# 是否启用 AI 语义审核（叠加在敏感词库之上，开启会额外消耗平台 token）
MODERATION_AI_ENABLED=false
# 违规累计封禁阈值
VIOLATION_BAN_THRESHOLD=10
# 单次连续使用提醒时长（秒）
USAGE_REMIND_SECONDS=3600
# 每日使用上限（秒）
USAGE_DAILY_LIMIT_SECONDS=10800
# 未成年人每日上限（秒）
MINOR_DAILY_LIMIT_SECONDS=3600
# 心理援助热线
MENTAL_HEALTH_HOTLINE=400-161-9995
# 是否强制实名后才能聊天（未接短信服务商前保持 false）
REQUIRE_VERIFIED_FOR_CHAT=false
```

## 四、待办（需外部资质/服务，无法纯代码完成）

1. **大模型登记**：调用 DeepSeek/GLM 已备案大模型 API，需在主管部门完成大模型登记，并把备案号填入 `compliance_info` 的 `ai_models[].filing_no`。
2. **算法备案**：若认定具有舆论属性或社会动员能力，需通过互联网信息服务算法备案系统填报，备案号填入 `algorithm_filing_no`。
3. **安全评估**：按要求开展安全评估，报告编号填入 `security_assessment`。
4. **手机号实名认证**：接入短信服务商（阿里云/腾讯云短信等）后，实现短信验证码流程，并将 `REQUIRE_VERIFIED_FOR_CHAT=true`。
5. **敏感词库完善**：当前为演示性词库，建议接入权威开源敏感词库（如 funNLP）或主管部门指导库，并建立持续更新机制。

## 五、测试方法

1. **内容审核**：聊天发送含敏感词的消息（如「一起约炮」），应被拦截并收到系统提示；管理员在「合规」Tab 可看到违规记录。
2. **情绪预警**：发送「我不想活了」，应收到心理援助热线提示（系统消息）。
3. **数据导出/删除**：设置页「导出我的数据」下载 JSON；「删除我的所有数据」后角色/聊天/故事清空。
4. **投诉**：设置页「投诉与申诉」提交后，管理员「合规」Tab 可看到并处理。
5. **首次协议**：清除浏览器 localStorage 后重新登录，应弹出用户协议弹窗。
