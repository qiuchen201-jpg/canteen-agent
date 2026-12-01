# 数据快照分发：零手动方案（飞书云盘）

## 一、先澄清一个概念

"对象存储（OSS/COS）"就是云厂商的**网盘 API**：注册账号、拿一对密钥、按流量付费。
它能做到全自动，但需要你去注册和管密钥——**你们不需要走这条路**。

你们已经有更合适的通道：**飞书云盘**。而且 M3 本来就要建飞书自建应用，权限复用即可。

## 二、为什么数据不能跟着插件走

| 内容 | 放哪 | 原因 |
|---|---|---|
| 插件代码（口径、报表映射、技能、工具） | **Gitee 公开仓库** | 无业务数据，公开无妨；这样索引「发现」页能一键装/升级 |
| 数据快照（营收、会员、成本） | **飞书云盘（私有）** | 敏感，绝不能进公开仓库 |

两条通道互相独立：升级插件不用重发数据；更新数据也不用同事重装插件。

## 三、今天就能用的流程（一次拖拽 + 一条命令）

### 发布侧（你这台机器）

```sh
# 1. 取数 + 建快照（已有流程）
python3 packages/canteen-bundle/py/etl.py build --raw ~/CanteenData/raw --out ~/CanteenData/build

# 2. 打包（自动算 sha256，生成 _latest.json）
python3 tools/pack_snapshot.py
#   → dist/snapshot/canteen-snapshot-20261201-2228.zip  （当前样例 2.6 MB / 4 个分片）
```

把 zip 拖进**飞书云盘**里一个固定文件夹（例如「餐饮数据/快照」），并把该文件夹共享给试点同事（**只读**）。

### 接收侧（同事机器）

```sh
# 从飞书云盘把 zip 下载到 ~/Downloads，然后：
python3 tools/sync_snapshot.py --zip ~/Downloads/canteen-snapshot-20261201-2228.zip

# 或给我一个 https 直链（飞书云盘生成的外链）：
python3 tools/sync_snapshot.py --url "https://.../xxx.zip" --expect-sha256 <hex>
```

脚本会：校验 sha256 → 解压在临时目录 → **原子替换** `~/CanteenData/build` → 旧版本留 `build.bak` → 打印快照时间、日期范围、对账状态。
失败时**不会动现有数据**。

## 四、怎么变成"真正全自动"（M3 之后）

需要飞书自建应用（`docs/feishu-app-setup.md` 已在准备），拿到 `app_id/secret` 后我加两段代码：

| 环节 | 自动化做法 |
|---|---|
| 发布侧 | 值班机定时任务：`etl build` → `pack_snapshot` → 用飞书 `drive` API 上传到指定文件夹（覆盖同名/按日期命名），并清理 7 天前的旧 zip |
| 接收侧 | `sync_snapshot.py --feishu-folder <folder_token>`：列出文件夹 → 取最新 zip → 下载 → 校验 → 就位；同事可挂一个 launchd 任务每天开机跑一次 |
| 通知 | 桥接在群里发一条「数据已更新到 11-30，可重新提问」 |

所需权限：`drive:drive`（或更小的 `drive:file`）只授给一个专用文件夹；
**不要**给全公司云盘权限。

## 五、安全与回滚

- 快照 zip 里有门店营收与会员消费（已脱敏，仅哈希 ID），**只放私有云盘**，文件夹权限限定到试点成员（只读）。
- 校验失败（sha256 不符）→ 脚本直接拒绝，不覆盖。
- 回滚：`~/CanteenData/build.bak` 是上一版，`mv build build.bad && mv build.bak build` 即可。
- 分片隔离不变：店长拿到的 zip 里只有本店分片（发布时按 scope 打包，可只发单店版）。

## 六、当前状态

- `tools/pack_snapshot.py`、`tools/sync_snapshot.py` 已就绪并跑通（2.6 MB / 4 scopes 往返验证通过）；
- 飞书云盘自动上传/下载等 M3 应用凭证到位后接入；
- 在此之前，"拖一次 zip + 跑一条命令"即可让异地同事拿到最新数据。
