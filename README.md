# canteen-agent

餐饮门店多平台运营 Agent：**数据契约 + 规范化 + 口径 + MCP 工具 + DSH 组合包 + 飞书桥接**。

## 现在的状态

| 里程碑 | 状态 | 交付物 |
|---|---|---|
| **M0 契约与骨架** | ✅ **已完成** | 4 份契约、schema、19 条口径、样例数据、ETL、11 个 MCP 工具、6 个技能、可安装 bundle、28 项验收全绿 |
| M1 链路可信 | ⬜ 待真实数据/同事插件 | ETL 全链、口径手册 v1、缺源降级 |
| M2 团队可用 | ⬜ | 插件索引、分片快照分发、安装走查 |
| M3 飞书在线 | ⬜ | 长连接桥接、群问答、日报/周报/预警 |
| M4 竞品追踪 | ⬜ | tracker 配置即代码、调度器、三级降级采集 |
| M5 每日看板 | ⬜ | 23:00 自包含 HTML 看板 |
| M6 财务月结 | 🟡 **模板与录入通道已就绪** | `report-map.json`（128 行，含 4 项决策）+ 勾稽验证 28/28 + 手工入账录入表/校验器/**对话录入 CLI 与技能**；待 6–9 月真实数据做回放对齐 |

方案依据：`docs/plan-v3.md`。

## 快速开始（本机，无需真实数据）

```sh
cd "/Volumes/咸鱼/dsh-Agent for canteen"

python3 tools/gen_sample_raw.py --days 21                 # 生成样例原始数据（3 店 × 4 渠道 × 21 天）
python3 packages/canteen-bundle/py/etl.py validate --raw data/sample/raw   # 契约校验（应 0 reject）
python3 packages/canteen-bundle/py/etl.py build --raw data/sample/raw --out data/build  # 快照 + 对账 + 分片
python3 tools/verify_m0.py                                 # 28 项验收（含独立手算对账）
```

单点调用某个工具：

```sh
python3 tools/mcp_call.py --tool canteen_overview \
  --args '{"date_from":"2026-11-24","date_to":"2026-11-30"}'
```

## 在 DSH 里使用

bundle 已安装到 `desktop` profile。**新建会话** → Agent Preset 选「全能餐饮门店Agent」。

数据位置：组合包用命令行参数显式传入 `--snapshot-dir ~/CanteenData/build --scope all`（不依赖 `.env` 透传）。
手写调用时的解析顺序：`--snapshot` → `--snapshot-dir/--scope` → `CANTEEN_SNAPSHOT`/`CANTEEN_SNAPSHOT_DIR` → 仓库 `data/build`（开发期）→ `~/CanteenData`。

## 目录

```
contracts/                对外唯一接口：raw-v1（取数插件）、bitable-reimburse-v1（飞书报销表）
schema/                   schema.sql、metrics.json（口径真源）、finance/*、trackers.schema.json
config/                   capabilities.json（能力真源）、canteen.headless.yml（无头 patch）、trackers/
packages/canteen-bundle/  可安装包：cordis.patch.yml + skills/ + py/ + contracts/ + schema/
tools/                    样例生成、组合生成、bundle 同步、MCP 测试客户端、验收脚本
evals/                    黄金问题集
docs/                     方案、对接单、口径确认单、飞书配置、值班机清单、安装说明
```

## 分发给同事与升级

```sh
python3 tools/package_bundle.py        # 校验 → 打包 dist/canteen-dsh-bundle-<version>.tgz + INSTALL-<version>.md
```

- **安装**：同事拿到 tgz → 插件 → 安装本地组合包（或 `dsh plugin add file:<tgz 绝对路径>`）。
- **升级**：DSH **不会自动升级**已安装插件。新版本要**先卸载再安装**新 tgz；升级后**新建会话**才会用上新组合。
- **数据与插件分离**：分析数据在 `~/CanteenData/build`（由发布者同步），升级插件不需要重发数据。
- 版本号必须 bump 后再打包；包内 `cordis.patch.yml`、`skills/`、`py/`、`contracts/`、`schema/` 会一起分发。

## 六份文档（按对接对象）

| 文档 | 给谁 |
|---|---|
| [contract-raw-v1.md](docs/contract-raw-v1.md) | 写取数插件的同事 |
| [contract-bitable-reimburse.md](docs/contract-bitable-reimburse.md) | 维护飞书报销表的人 |
| [metrics-confirmation.md](docs/metrics-confirmation.md) | 业务负责人 + 财务负责人（要签字口径） |
| [feishu-app-setup.md](docs/feishu-app-setup.md) | 飞书管理员 / IT |
| [oncall-machine.md](docs/oncall-machine.md) | 值班机归属人（已确认 = 本机） |
| [install.md](docs/install.md) | 团队每个同事 |
| [report-template-analysis.md](docs/report-template-analysis.md) | 你 + 财务（模板解析、5 个已知问题、决策记录、待确认口径） |
| [finance-manual-entry.md](docs/finance-manual-entry.md) | 财务（手工入账：Excel 填 or **直接对话让 Agent 记**，含校验规则） |
| [distribution.md](docs/distribution.md) | 你（插件分发：Gitee 索引路线 + 运维脚本） |
| [data-sync.md](docs/data-sync.md) | 你 + 同事（数据快照零手动分发：飞书云盘） |

## 已确认的决策

| 决策 | 落点 |
|---|---|
| 财务报表行项：已收到 9 月单店报告并冻结为 128 行映射 | `schema/finance/report-map.json`、`docs/report-template-analysis.md` |
| 财务负责人 = 老板 + 你（任一确认，留痕审计） | `config/finance-roles.json` |
| 值班机 = 本机（咸鱼的Mac mini） | `docs/oncall-machine.md`、`tools/check_oncall.py`、`tools/bootstrap_oncall.sh` |

## 当前待办（需要人做）

1. **值班机加固**：`sudo pmset -a sleep 0 disksleep 0 autorestart 1 womp 1`；FileVault/自动登录二选一（见 oncall-machine §2）。
2. **运行数据迁到内置 APFS 卷**：`sh tools/bootstrap_oncall.sh`（路径已由组合包显式固定为 `~/CanteenData/build`，不需要配 `.env`）。
3. **发财务报表 Excel**（近 3 个月），我按 `docs/metrics-confirmation.md` §B 的六步做回放核对。
4. **创建 Gitee 公开仓库**并 `git remote add origin`，然后 `sh ops/git-release.sh "首个版本"` 发布索引。
5. **在飞书云盘建一个共享文件夹**放快照 zip；同事下载后跑 `python3 tools/sync_snapshot.py --zip <文件>`。

## 与 v3 方案的两处实现偏离

1. **Python 实现内联在 `packages/canteen-bundle/py/`**：bundle 是分发单元，自包含可避免 `file:` 依赖安装的不确定性；模块边界（`contract` / `etl` / `data_mcp`）保留，M1 若要拆分只是移动文件。
2. **机器可读配置用 JSON 而非 YAML**：Python 标准库没有 YAML 解析器，运行侧只保证标准库可用。需要 YAML 的地方（DSH 组合 patch）由 `tools/gen_compositions.py` 从 `config/capabilities.json` 生成。

## 原则

- 只用 Python 标准库（≥3.9），同事机器与值班机都不需要 `pip install`。
- 只读：没有任何写业务系统的工具；财务入账在 M6 才出现，且走确认码 + 角色校验。
- 口径随数字返回；缺数据必须显式标注（`partial` / `caveats`）。
- 门店隔离靠分片快照（物理不含他店行），不靠提示词。
- 配置即代码：`capabilities.json` 生成两份组合，CI 断言一致。
