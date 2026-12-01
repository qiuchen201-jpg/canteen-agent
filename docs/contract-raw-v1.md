# 对接单 ①：取数插件 → raw-v1 契约

给写取数插件的同事。**你不需要理解我们的口径与报表**，只需要按本单把数据写到约定位置。
机器可读版本：`contracts/raw-v1.json`（唯一真源，本文件是给人看的中文说明）。

## 1. 交付形态

DSH 插件，装后提供工具（工具名随意，能取到数就行）。
数据落地有两种方式，**优先 A**：

### A. 插件直接写盘（强烈推荐）

```
raw/<source>/<yyyymmdd>/
    <source>_<entity>_<yyyymmdd>_<seq>.ndjson     # 一行一个 JSON，UTF-8，无 BOM
    _manifest.json
```

- `raw` 根目录由环境变量 `CANTEEN_RAW_DIR` 指定，默认 `~/CanteenData/raw`。
- `source ∈ {pos, mt_groupbuy, mt_waimai, tb_shangou}`。
- `entity` 取值见下表；`<seq>` 从 1 开始，同一天多次落地时递增。
- 同一天重复落地是**安全**的：我们按文件 + `_source_run` 去重，不会重复入账。

### B. 只能返回给模型

那就在返回前加 `output_dir` 参数，或让工具返回行数很少的汇总。
**注意**：一次返回上万行 JSON 会撑爆模型上下文，也会让对话变慢。必须返回时请限制在 200 行内并分页。

## 2. 实体清单与必填字段

| entity | 用途 | 必填字段 |
|---|---|---|
| `stores` | 门店主数据 | store_id, name |
| `suppliers` | 供应商主数据 | vendor_id, name |
| `menu` | 菜品主数据 | item_id, item_name |
| `orders` | 订单主单 | store_id, channel, biz_date, ts, amount |
| `order_items` | 订单明细 | store_id, biz_date, order_id, item_id, qty, amount |
| `channels` | 渠道日报（平台后台指标） | store_id, channel, biz_date |
| `promos` | 平台活动 | store_id, channel, biz_date |
| `reviews` | 评价（不带用户信息） | store_id, channel, biz_date |
| `purchase_orders` | 采购单（含仓库成本） | store_id, biz_date, vendor_id, sku, qty, amount |
| `stock_snapshots` | 盘点快照 | store_id, biz_date, sku, qty |
| `cost_cards` | 菜品标准成本卡 | item_id, sku, qty, unit_cost |
| `members` | 会员（仅哈希标识与等级） | member_id |

其他可选字段见 `contracts/raw-v1.json`。

## 3. 三条硬规则

1. **`_source_run` 可以不给**：缺省时我们用文件名回填，用于幂等。
2. **不要给 PII**：手机号、姓名、地址、身份证一律不要。会员只给会员 ID（我们自己哈希）。订单里的 `member_id` 给原始 ID 即可，我们入库前哈希。
3. **缺失的指标留空，不要填 0**：例如线下渠道没有曝光/进店数据，就不要写 `impressions: 0`，写 `null` 或省略。填 0 会被当成真实数据参与转化率计算。

## 4. 渠道枚举（务必用这套）

`dine_in`（堂食）· `takeaway_self`（自提）· `mt_waimai`（美团外卖）· `tb_shangou`（淘宝闪购）· `dy_groupbuy`（抖音团购）· `elm`（饿了么）· `other`（其他）

新渠道要先加枚举，否则整行会被拒绝（不是静默丢弃，会在校验报告里列出来）。

## 5. `_manifest.json`

```json
{
  "version": 1,
  "source": "pos",
  "window": ["2026-11-01", "2026-11-30"],
  "rows": {"orders": 5926, "order_items": 11919},
  "files": ["pos_orders_20261130_1.ndjson"],
  "captured_at": "2026-12-01T20:30:00+08:00",
  "collector": "pos-plugin/1.0.3",
  "status": "ok",
  "failures": []
}
```
`status`: `ok` / `partial` / `failed`。**部分失败要写 partial 并在 failures 里说明缺什么** —— 我们会在看板和回答里标注缺源，而不是假装数据完整。

## 6. 自测（你写完插件就能跑）

```sh
python3 packages/canteen-bundle/py/etl.py validate --raw ~/CanteenData/raw
```

- `reject_count` 必须为 0 才算通过；reject 明细会给出文件、行号与原因。
- 通过后再跑 `etl.py build`，看 `recon_failed` 是否为空。

## 7. 需要你回给我们的信息

| 项 | 说明 |
|---|---|
| 插件包名与版本 | 我们要写进无头 profile 的挂载清单 |
| 工具清单 | 工具名 + 一句话用途 |
| 写盘路径与是否支持 `output_dir` | 决定我们是否需要 `canteen-raw-land` 兜底 |
| 各源可用的时间范围与回溯能力 | 决定历史回放与月结能不能跑 |
| 鉴权方式与配额/限流 | 我们要设置退避与告警 |
