---
name: canteen-ingest
description: 采集落库流程（数据发布者专用）：调用同事的 DSH 取数插件、按 raw-v1 契约落盘、校验、跑 ETL、发布分片快照。仅在需要更新数据时使用。
whenToUse: 用户要求"更新数据/同步今天的数据/跑一次月结取数"；飞书定时任务触发采集；发现快照过期（built_at 超过 1 天）。
---

# 采集与发布（发布者）

## 铁律：写盘优先，不要让大数据进上下文

- 取数插件返回的行数可能上万。**优先让插件直接写盘**到 `raw/<source>/<yyyymmdd>/`。
- 只能返回给模型时：立刻用脚本落盘，不要 `read` 整个文件，不要打印到对话里。
- 落盘后只回读 `_manifest.json` 和计数，用数字确认成功，而不是用眼睛数。

## 目录契约

```
raw/<source>/<yyyymmdd>/
    <source>_<entity>_<yyyymmdd>_<seq>.ndjson
    _manifest.json
```

`source ∈ {pos, mt_groupbuy, mt_waimai, tb_shangou}`；`entity` 见 `contracts/raw-v1.json`。
`_manifest.json` 必填：version、source、window、rows、files、captured_at、status。

## 流程

1. **确认要什么**：`canteen_data_health` 看当前快照的 `date_range`、`partial`、失败对账。
2. **取数**：按源调用同事插件（工具名以 `meituan_` / `shangou_` / `pos_` 开头，以实际安装为准）。
3. **落盘**：写 ndjson + `_manifest.json`。同一天重复落地是安全的（etl 按 `_source_run` 去重）。
4. **校验**：
   ```sh
   python3 packages/canteen-bundle/py/etl.py validate --raw <raw 根目录>
   ```
   有 reject 必须先修数据，不允许带着 reject 发布。
5. **构建 + 对账 + 发布**：
   ```sh
   python3 packages/canteen-bundle/py/etl.py build --raw <raw 根目录> --out <快照输出目录>
   ```
   返回 `recon_failed` 非空 → 阻断，除非用户明确要求"先发布再说"（用 `--allow-blocked`）。
6. **确认**：再调一次 `canteen_data_health`，确认 `built_at` 已更新、`recon_failed` 为空。
7. **分发**：把 `data/build/<scope>/latest.sqlite + latest.manifest.json` 同步到共享位置（网盘），
   并通知使用者刷新本地目录。

## 失败处理

| 现象 | 处理 |
|---|---|
| 插件报鉴权/限流 | 记录到 manifest.failures，status=partial，继续其它源；在报告里标注缺源 |
| 字段对不上（缺列/改名） | 不要猜字段名；把 reject 明细贴给同事，等契约修正 |
| 对账失败 | 先看差异是否集中在单一渠道/单日：平台账单口径 vs POS 漏录，通常需要业务确认 |
| 快照被占用 | 先关闭正在读快照的会话；SQLite 只读不阻塞，通常是同步工具占用 |

## 不要做的事

- 不要修改 `raw/` 里的原始数据来"让它通过校验"。
- 不要用 `--allow-blocked` 悄悄发布。
- 不要为了凑数字把平台补贴算进营业额。
