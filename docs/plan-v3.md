# 餐饮门店多平台运营 Agent —— 落地方案 v3（已批准执行）

> 本文件是实施依据的摘要。执行状态见 `README.md`；契约细节见 `contracts/` 与 `docs/contract-*.md`。

## 0. 一句话架构

**采集靠同事的 DSH 插件 → 原始数据按 raw-v1 契约落盘 → 规范化成 SQLite（经营快照 + 财务凭证库）→ 能力层以 MCP + Skill 组合包输出（分析 / 竞品 / 看板 / 月结报表）→ 同一套能力被"同事本机 DSH"与"值班机上的飞书桥接"调用。**

```
[同事的 DSH 插件: 美团经营宝 / 美团外卖 / 淘宝闪购 / 公司POS(含供应链·仓库成本)]
                 │ 写盘（优先）
                 ▼
raw/<source>/<yyyymmdd>/ *.ndjson + _manifest.json   ← validate_raw 门禁
                 │
     ┌───────────┴────────────┐
     ▼                        ▼
经营星型模型              财务凭证库（复式/幂等/期间）     ← M6
     │                        │
canteen-data-mcp(只读)   canteen-finance-mcp(草稿+受控入账)
canteen-dashboard(HTML)  canteen-report(Excel/PDF/飞书文档)
     └───────────┬────────────┘
                 ├── A. 同事本机 DSH Desktop（preset「全能餐饮门店Agent」）
                 └── B. 值班机 · 飞书桥接（headless + 调度器）
飞书多维表格（报销 = 数据源；手工凭证/例外 = 协作面）
```

## 1. 已确认的前提

- 数据源：**同事正在开发的 DSH 插件**（美团经营宝、美团外卖、淘宝闪购、公司 POS，POS 含供应链与仓库成本）。**我们不重复开发采集**。
- 报销数据在**飞书多维表格**；另有手工入账（房租、临时采购等）。
- 有**现成人工财务报表**作为模板基准。
- 主机：**只有值班机**（办公 Mac mini/PC），无云服务器。
- 看板形态：**自包含 HTML**（不依赖网络与 JS 库）。
- 飞书：群内 @机器人问答 + 读写多维表格/文档 + 定时推送。
- 边界：经营数据只读；可写飞书；业务系统回写不实现；按门店/角色隔离。

## 2. 关键取舍

| 冲突 | 决策 |
|---|---|
| 要"全自动出报表" vs 会计责任 | 自动到"可复核的初稿 + 待确认清单"；终稿与锁账由财务负责人一次确认。目标是把人工从"做表"降为"审表"。 |
| 财务写操作 vs 只读原则 | 只写自己的凭证库：两步式（草稿 + 确认码）+ 角色校验 + 全量审计；锁账后只能下期调整。 |
| 要门店隔离但没有服务端 | **分片快照**：每个 scope 一份独立 SQLite，物理不含他店行；阶段 3 再上服务端 RBAC。 |
| 无云服务器 | 值班机承担全部定时任务；必须有任务台账补跑 + 开机自检 + 心跳。 |

## 3. 数据层

- 契约 `raw-v1`：`raw/<source>/<yyyymmdd>/<source>_<entity>_<yyyymmdd>_<seq>.ndjson` + `_manifest.json`；源 ∈ {pos, mt_groupbuy, mt_waimai, tb_shangou}；11 种实体。
- 星型模型：`dim_store/channel/item/member/supplier/competitor` + `fact_order/order_item/channel_daily/platform_promo/review/member_visit/purchase/inventory_snapshot/cost_standard/quote/competitor_snapshot/expense_reimburse`。
- 口径真源 `schema/metrics.json`（19 条），每条含 formula / 含排除 / owner / caveat。
- 对账门禁：POS 净额 vs 平台日报（>2% 阻断）、明细 vs 主单（>1% 阻断）、订单数 > 0；缺源不阻断但 manifest 标 `partial`。
- 快照契约：`canteen-<scope>-<date>.sqlite` + manifest（schema_version / scope / date_range / partial / row_counts / source_runs / recon / metric_dict_version / checksum）。

## 4. 能力层

- `canteen-data-mcp`（stdio，Python 标准库，只读）：`overview / kpi_series / compare_periods / breakdown / channel_funnel / cost_supply / metric_definition / data_health / query_sql / export / tracker_validate`。
- 统一信封：`{scope, period, data_freshness, metrics:[{name,label,value,unit,definition,caveat}], rows, caveats}`。
- 6 个技能：口径、渠道诊断、采集发布、竞品追踪、供应链成本、日报周报。
- 组合一份真源：`config/capabilities.json` → 生成 Desktop `preset-canteen` 与 `config/canteen.headless.yml`；CI 断言技能目录/MCP/persona 一致。

## 5. 触达层

- 本地 Desktop：插件索引或 `dsh plugin add`；`.env` 配 `CANTEEN_SNAPSHOT_DIR` / `CANTEEN_SCOPE`；新会话选 preset。
- 飞书（M3）：企业自建应用 + 机器人 + **长连接**（出站 WebSocket，无需公网 IP）；事件 `im.message.receive_v1` → 去重 → 用户/群 → scope → `dsh --profile headless --json --patch config/canteen.headless.yml --session-id feishu:<chat>:<thread>`；>3s 回执卡片，>90s 转后台。
- 定时：值班机集中调度（看板 23:00、日报 08:30、竞品 09:00、月结次月 1 日 08:00 初稿 / 3 日 18:00 终稿）。

## 6. 竞品追踪（M4）

员工口述 → Agent 写 `config/trackers/<id>.json`（品牌、门店与主页、focus 枚举、cadence、投递群） → `canteen_tracker_validate` → git 提交 → 值班机调度。
采集三级降级：官方/第三方 → 公开页抓取 → 人工巡检截图 OCR；来源等级必须标注；合规红线：只用公开信息、不采个人信息、不绕限流。

## 7. 每日看板（M5）

23:00（或按门店 close_time+30min）生成自包含 HTML：KPI 与目标、渠道结构（含佣金补贴）、时段热力、菜品四象限、异常、竞品动作、数据质量。写 `dashboards/<date>/`，同步网盘 + 飞书摘要卡片；缺数据出降级版并告警。

## 8. 财务月结（M6）

- 表：`fin_account / fin_period / fin_journal / fin_journal_line / fin_mapping / fin_exception / fin_manual_entry / fin_report_snapshot / fin_audit`。
- 流水线：归集（POS 收入成本 + 飞书报销 + 手工凭证 + 上期余额）→ 映射（规则 + 置信度，低置信进例外）→ 记账（复式、幂等键 source_type+source_id）→ 核对（收入勾稽/库存滚动/报销总额）→ 出表（利润表/门店损益/费用明细/待确认清单，Excel+PDF+飞书文档）→ 锁账 → 差异分析。
- 手工入账：对话补齐字段（含发票 OCR）→ `fin_draft_entry` 出草稿 + 确认码 → 财务确认 → `fin_post_draft` 入账 → 镜像到飞书多维表格。
- 准确性：算术只在 SQL；逐笔下钻；**历史 3 个月回放对齐**（差异 <0.5% 或列明原因）；借贷不平/勾稽超阈值不出终稿。
- 会计口径默认值见 `docs/metrics-confirmation.md`，待财务确认。

## 9. 权限

老板/运营总监（全部）、区域经理（本区域）、店长（本店分片）、采购（成本域无会员明细）、财务负责人（入账/锁账/调整）、飞书机器人（继承提问人）。

## 10. 里程碑与验收

| 阶段 | 周期 | 验收 |
|---|---|---|
| M0 | 4 天 | 契约双签；本机 preset 答出「上周各店渠道营业额与环比」且与手算一致 |
| M1 | 1.5 周 | 对账全绿；连续 5 日发布无阻断；缺源降级 |
| M2 | 1 周 | 5 人独立安装；无越权 |
| M3 | 1.5 周 | 群问答 20 问成功率 ≥90%；日报连续 5 天；重启自恢复 |
| M4 | 1.5 周 | 一句话建任务 5 分钟生效；周报按期 ≥95% |
| M5 | 1 周 | 连续 5 天 23:00 生成并发出 |
| M6 | 2.5 周 | 3 个月回放差异 <0.5% 或列明原因；借贷必平；锁账生效 |

总投入约 10 周（1 名工程师 + 0.5 业务负责人 + 财务每月约 2 小时）。关键路径是 M0 的四份契约，不是写代码。

## 11. 风险与对策（摘要）

会计口径/合规 → 定位"预填+复核"，不申报；自动报表不被信任 → 回放对齐 + 逐笔下钻 + 例外显式；依赖同事插件 → 契约冻结 + 文件模式兜底；值班机关机 → 台账补跑 + 自检 + 心跳；模型编数 → 算术下沉 SQL + 口径随数字 + 黄金问题回归；数据泄露 → PII 不入库 + 分片快照 + 审计。

## 12. 不做

不写采集连接器（同事负责）；不做自建 BI；不做自动改价/下单；不做绕条款爬虫；不做纳税申报与对外审计；阶段 1/2 不碰业务系统写接口。
