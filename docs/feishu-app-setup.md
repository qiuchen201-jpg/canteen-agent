# 对接单 ④：飞书自建应用配置清单（M3 用，现在就可以建）

目标：让团队在飞书群里 @机器人 直接问经营问题，并接收日报/周报/竞品预警。
**现在建应用不需要服务器**；拿到 App ID / Secret 后先存好，等 M3 桥接部署时再填。

## 1. 创建应用

1. 打开 [飞书开放平台](https://open.feishu.cn/app) → 创建企业自建应用（名称建议：餐饮运营助手）。
2. 记录 **App ID** 与 **App Secret**。
3. 添加应用能力 → **机器人**。

## 2. 权限（最小集，逐项开通）

| 权限 | 用途 |
|---|---|
| `im:message` | 收发消息 |
| `im:message.group_at_msg:readonly` | 接收群内 @机器人 的消息 |
| `im:message:send_as_bot` | 以机器人身份发消息 |
| `im:chat:readonly` | 读取群基本信息（校验投递群） |
| `im:resource` | 下载用户上传的图片/文件（发票、竞品截图） |
| `bitable:app:readonly` | 读报销表、竞品表 |
| `bitable:app` | 写入手工凭证/例外待办表（若需要） |
| `docx:document` | 生成报告文档 |
| `drive:drive` | 上传报表文件到云空间 |
| `contact:user.base:readonly` | 把提问人映射到角色（店长/运营/财务） |

> 不需要"通讯录全量"权限，也不要开"给所有人发消息"。

## 3. 事件订阅：使用**长连接**模式

1. 事件与回调 → 订阅方式 → 选 **使用长连接接收事件**（不要选"请求地址"）。
2. 订阅事件：`im.message.receive_v1`（接收消息）。
3. 长连接是**出站 WebSocket**：值班机只要能上网就能收到事件，**不需要公网 IP、域名、内网穿透**。

## 4. 可访问范围与发布

1. 可用范围：先选一个试点群（不要全公司）。
2. 版本管理与发布 → 创建版本 → 申请发布（企业管理员审批）。
3. 审批通过后，把机器人拉进试点群。

## 5. 需要你提供给我们

| 项 | 存放位置 | 说明 |
|---|---|---|
| App ID / App Secret | 值班机 `$DSH_HOME/.env`（`FEISHU_APP_ID` / `FEISHU_APP_SECRET`） | 不要发在群里、不要进 git |
| 试点群 chat_id | 同上（`FEISHU_ALLOWED_CHATS`，逗号分隔） | 群设置里可查，或由桥接首次启动时打印 |
| 报销表 app_token / table_id | `FEISHU_BITABLE_APP_TOKEN` / `FEISHU_BITABLE_REIMBURSE_TABLE_ID` | 见对接单 ② |
| 谁会提问 | 试点名单 | 用于配置角色与数据范围 |

## 6. 角色与数据范围（先定，避免上线后返工）

| 飞书用户 | 角色 | 可见数据 scope |
|---|---|---|
| 老板/运营总监 | 全量 | `all` |
| 区域经理 | 本区域 | `region:华东` |
| 店长 | 本店 | `S01` |
| 财务负责人 | 全量 + 财务 | `all` + 财务工具 |

飞书侧通过 `user → scope` 映射生效；映射表由管理员维护（`config/feishu-roles.json`，M3 落地）。

## 7. 安全提醒

- App Secret 泄露等于机器人被接管：只放在 `.env`，权限给 600。
- 机器人只响应 `FEISHU_ALLOWED_CHATS` 内的群；私聊默认关闭。
- 所有机器人问答会落审计日志（提问人、scope、工具调用、答案摘要），不做静默记录以外的用途。
