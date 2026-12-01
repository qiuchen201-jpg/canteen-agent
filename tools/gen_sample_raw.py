#!/usr/bin/env python3
"""生成符合 contracts/raw-v1.json 的脱敏样例数据（确定性，可复现）。

用途：在没有真实数据与同事插件之前，把 raw → 快照 → MCP → 回答 这条链路跑通，
并用它与手算结果对照，证明数字可信。

用法：
  python3 tools/gen_sample_raw.py --days 21
  python3 tools/gen_sample_raw.py --days 21 --end 2025-11-30 --out data/sample/raw
"""
import argparse
import datetime as dt
import json
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "packages", "canteen-bundle", "py"))

import common  # noqa: E402

TIMEZONE = "+08:00"

STORES = [
    {"store_id": "S01", "name": "一号店(万达)", "city": "杭州", "region": "华东", "business_type": "商场店",
     "open_date": "2022-05-01", "seats": 88, "close_time": "22:00", "target_daily": 24000},
    {"store_id": "S02", "name": "二号店(银泰)", "city": "杭州", "region": "华东", "business_type": "商场店",
     "open_date": "2023-03-18", "seats": 64, "close_time": "22:30", "target_daily": 18000},
    {"store_id": "S03", "name": "三号店(大学城)", "city": "杭州", "region": "华东", "business_type": "街边店",
     "open_date": "2024-09-01", "seats": 52, "close_time": "23:00", "target_daily": 12000},
]

SUPPLIERS = [
    {"vendor_id": "V01", "name": "鲜丰蔬菜配送", "category": "蔬菜"},
    {"vendor_id": "V02", "name": "海联冻品", "category": "肉类冻品"},
    {"vendor_id": "V03", "name": "包材之家", "category": "包材"},
]

MENU = [
    ("D01", "招牌牛肉面", "主食", 38.0, 11.5),
    ("D02", "酸菜鱼", "主菜", 68.0, 24.0),
    ("D03", "小炒黄牛肉", "主菜", 58.0, 21.0),
    ("D04", "干锅花菜", "素菜", 32.0, 8.5),
    ("D05", "米饭", "主食", 3.0, 0.6),
    ("D06", "酸梅汤", "饮品", 12.0, 2.2),
    ("D07", "卤味拼盘", "凉菜", 42.0, 14.0),
    ("D08", "红糖糍粑", "甜品", 22.0, 6.0),
    ("D09", "手打柠檬茶", "饮品", 18.0, 4.0),
    ("D10", "番茄蛋汤", "汤品", 15.0, 3.0),
    ("D11", "藤椒鸡", "主菜", 48.0, 17.5),
    ("D12", "时蔬", "素菜", 26.0, 6.5),
]

SKUS = [
    ("SKU-NR", "牛肉", "kg", 78.0),
    ("SKU-VG", "时蔬", "kg", 9.5),
    ("SKU-FS", "冻品鱼", "kg", 32.0),
    ("SKU-RC", "大米", "kg", 6.2),
    ("SKU-PK", "打包盒", "个", 0.75),
    ("SKU-DR", "饮料原料", "瓶", 4.8),
]

CHANNELS = [
    # channel, orders_min, orders_max, price_min, price_max, platform_fee_rate
    ("dine_in", 34, 58, 78, 165, 0.0),
    ("takeaway_self", 8, 18, 55, 110, 0.0),
    ("mt_waimai", 16, 32, 52, 96, 0.18),
    ("tb_shangou", 4, 12, 48, 88, 0.15),
]

PEAK_HOURS = [11, 12, 13, 17, 18, 19, 20]


def business_day_end(explicit=None):
    if explicit:
        return common.parse_date(explicit)
    return common.today() - dt.timedelta(days=1)


def build_rows(days, end, seed=42):
    rnd = random.Random(seed)
    all_days = common.business_days(end, days)
    pos = {"stores": [], "suppliers": [], "menu": [], "members": [], "orders": [],
           "order_items": [], "channels": [], "purchase_orders": [], "stock_snapshots": [], "cost_cards": []}
    platform = {"mt_waimai": {"channels": [], "promos": [], "reviews": []},
                "tb_shangou": {"channels": [], "promos": [], "reviews": []}}

    for store in STORES:
        pos["stores"].append(dict(store))

    pos["suppliers"] = [dict(s) for s in SUPPLIERS]
    for item_id, name, category, price, cost in MENU:
        pos["menu"].append({"item_id": item_id, "item_name": name, "category": category,
                            "spec": "标准份", "list_price": price, "status": "on"})

    member_pool = ["M%04d" % i for i in range(1, 61)]
    for mid in member_pool:
        pos["members"].append({"member_id": mid, "level": rnd.choice(["普通", "银卡", "金卡"]),
                               "join_date": (end - dt.timedelta(days=rnd.randint(30, 700))).isoformat(),
                               "store_id": rnd.choice([s["store_id"] for s in STORES])})

    # 成本卡：每个菜品两个组成
    for idx, (item_id, _name, _cat, _price, cost) in enumerate(MENU):
        sku_a, sku_b = SKUS[idx % len(SKUS)], SKUS[(idx + 2) % len(SKUS)]
        share = 0.55 if idx % 2 == 0 else 0.45
        qty_a = round(max(0.02, cost * share / sku_a[3]), 3)
        qty_b = round(max(0.01, cost * (1 - share) / sku_b[3]), 3)
        pos["cost_cards"].append({"item_id": item_id, "version": "v1", "sku": sku_a[0],
                                  "qty": qty_a, "unit_cost": sku_a[3], "effective_from": "2025-01-01"})
        pos["cost_cards"].append({"item_id": item_id, "version": "v1", "sku": sku_b[0],
                                  "qty": qty_b, "unit_cost": sku_b[3], "effective_from": "2025-01-01"})

    for day in all_days:
        day_s = day.isoformat()
        for store in STORES:
            for channel, omin, omax, pmin, pmax, fee_rate in CHANNELS:
                n = rnd.randint(omin, omax)
                if day.weekday() >= 5 and channel == "dine_in":
                    n = int(n * 1.25)
                orders = []
                for seq in range(n):
                    hour = rnd.choice(PEAK_HOURS)
                    minute = rnd.randint(0, 59)
                    ts = "%sT%02d:%02d:00%s" % (day_s, hour, minute, TIMEZONE)
                    order_id = "POS-%s-%s-%s-%03d" % (store["store_id"], day_s.replace("-", ""), channel, seq + 1)
                    n_items = rnd.randint(1, 3)
                    items = []
                    for k in range(n_items):
                        item = MENU[rnd.randrange(len(MENU))]
                        qty = rnd.randint(1, 2)
                        items.append({"item_id": item[0], "item_name": item[1], "category": item[2],
                                      "qty": qty, "unit_price": item[3], "amount": round(qty * item[3], 2),
                                      "cost_standard": item[4]})
                    gross = round(sum(i["amount"] for i in items), 2)
                    promo = rnd.choices([0.0, 0.05, 0.08], weights=[75, 18, 7])[0]
                    discount = round(gross * promo, 2)
                    amount = round(gross - discount, 2)
                    if discount and items:
                        items[0]["amount"] = round(items[0]["amount"] - discount, 2)
                    status = "paid"
                    refund = 0.0
                    if rnd.random() < 0.03:
                        status = "partial_refunded"
                        refund = round(amount * rnd.choice([0.2, 0.5]), 2)
                    fee = round(amount * fee_rate, 2)
                    member = rnd.choice(member_pool) if rnd.random() < 0.35 else None
                    orders.append({
                        "store_id": store["store_id"], "channel": channel, "biz_date": day_s, "ts": ts,
                        "order_id": order_id, "status": status, "gross_amount": gross, "discount": discount,
                        "amount": amount, "refund_amount": refund, "platform_fee": fee,
                        "subsidy": round(fee * 0.25, 2) if fee else 0.0, "delivery_fee": 0.0,
                        "member_id": member, "_source_run": "sample-pos-%s" % day_s,
                    })
                    for line_no, it in enumerate(items, 1):
                        pos["order_items"].append({
                            "store_id": store["store_id"], "biz_date": day_s, "order_id": order_id,
                            "line_no": line_no, "item_id": it["item_id"], "item_name": it["item_name"],
                            "category": it["category"], "qty": it["qty"], "unit_price": it["unit_price"],
                            "amount": it["amount"], "cost_standard": it["cost_standard"],
                            "_source_run": "sample-pos-%s" % day_s,
                        })
                pos["orders"].extend(orders)

                if channel in ("dine_in", "takeaway_self"):
                    pos["channels"].append({
                        "store_id": store["store_id"], "channel": channel, "biz_date": day_s,
                        "impressions": None, "visits": None, "orders": len(orders),
                        "gmv": round(sum(o["gross_amount"] for o in orders), 2),
                        "net_amount": round(sum(o["amount"] for o in orders), 2),
                        "commission": 0.0, "subsidy": 0.0,
                        "refunds": round(sum(o["refund_amount"] for o in orders), 2),
                        "_source_run": "sample-pos-%s" % day_s,
                    })
                else:
                    # 平台侧日报：金额来自平台账单，故意在一处引入 0.4% 差异，用于验证对账能看出来
                    net = round(sum(o["amount"] for o in orders), 2)
                    if store["store_id"] == "S02" and day_s == end.isoformat() and channel == "mt_waimai":
                        net = round(net * 1.004, 2)
                    platform[channel]["channels"].append({
                        "store_id": store["store_id"], "channel": channel, "biz_date": day_s,
                        "impressions": len(orders) * rnd.randint(28, 46),
                        "visits": len(orders) * rnd.randint(2, 4),
                        "orders": len(orders),
                        "gmv": round(sum(o["gross_amount"] for o in orders), 2),
                        "net_amount": net,
                        "commission": round(sum(o["platform_fee"] for o in orders), 2),
                        "subsidy": round(sum(o["subsidy"] for o in orders), 2),
                        "refunds": round(sum(o["refund_amount"] for o in orders), 2),
                        "rating": round(4.3 + rnd.random() * 0.5, 2),
                        "review_count": len(orders) * 2,
                        "_source_run": "sample-%s-%s" % (channel, day_s),
                    })
                    if rnd.random() < 0.5:
                        platform[channel]["promos"].append({
                            "store_id": store["store_id"], "channel": channel, "biz_date": day_s,
                            "campaign": rnd.choice(["满30减5", "新客立减", "配送费补贴"]),
                            "spend": round(rnd.uniform(50, 400), 2),
                            "subsidy": round(rnd.uniform(20, 160), 2),
                            "redemptions": rnd.randint(3, 40),
                            "_source_run": "sample-%s-%s" % (channel, day_s),
                        })
            # 评价（按周抽样）
            if day.weekday() == 6:
                for channel in ("mt_waimai", "tb_shangou"):
                    platform[channel]["reviews"].append({
                        "store_id": store["store_id"], "channel": channel, "biz_date": day_s,
                        "rating": rnd.choice([5, 5, 4, 3, 2]),
                        "tags": rnd.choice(["味道好", "上菜慢", "分量足", "包装破损", "性价比高"]),
                        "text": "（样例评价文本，用于主题抽取演示）",
                        "_source_run": "sample-%s-%s" % (channel, day_s),
                    })
            # 采购与盘点（按周）
            if day.weekday() == 0:
                for sku_id, _sku_name, unit, price in SKUS:
                    qty = round(rnd.uniform(8, 60), 2)
                    pos["purchase_orders"].append({
                        "po_id": "PO-%s-%s" % (store["store_id"], day_s.replace("-", "")),
                        "store_id": store["store_id"], "biz_date": day_s,
                        "vendor_id": rnd.choice([s["vendor_id"] for s in SUPPLIERS]),
                        "sku": sku_id, "qty": qty, "unit": unit,
                        "unit_price": round(price * rnd.uniform(0.95, 1.12), 2),
                        "amount": round(qty * price, 2),
                        "tax_amount": round(qty * price * 0.09, 2),
                        "invoice_no": "INV-%s" % rnd.randint(100000, 999999),
                        "_source_run": "sample-pos-%s" % day_s,
                    })
                for sku_id, _sku_name, _unit, price in SKUS:
                    qty = round(rnd.uniform(5, 40), 2)
                    pos["stock_snapshots"].append({
                        "store_id": store["store_id"], "biz_date": day_s, "sku": sku_id,
                        "qty": qty, "unit_cost": price, "amount": round(qty * price, 2),
                        "_source_run": "sample-pos-%s" % day_s,
                    })
    return pos, platform, all_days


def write_source(root, source, entities, window_end, extra=None):
    stamp = window_end.replace("-", "")
    out_dir = os.path.join(root, source, stamp)
    os.makedirs(out_dir, exist_ok=True)
    rows_count = {}
    files = []
    for entity, rows in entities.items():
        if not rows:
            continue
        name = "%s_%s_%s_1.ndjson" % (source, entity, stamp)
        path = os.path.join(out_dir, name)
        with open(path, "w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        rows_count[entity] = len(rows)
        files.append(name)
    manifest = {
        "version": 1,
        "source": source,
        "window": [extra["from"], window_end],
        "rows": rows_count,
        "files": files,
        "captured_at": common.now_iso(),
        "collector": "sample-generator/1.0 (脱敏样例)",
        "status": "ok",
        "failures": [],
    }
    common.dump_json(manifest, os.path.join(out_dir, "_manifest.json"))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="gen_sample_raw")
    parser.add_argument("--days", type=int, default=21)
    parser.add_argument("--end", help="最后一个营业日 YYYY-MM-DD，默认昨天")
    parser.add_argument("--out", default=None)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)

    end = business_day_end(args.end)
    out = args.out or os.path.join(common.repo_root(), "data", "sample", "raw")
    pos, platform, days = build_rows(args.days, end, args.seed)

    extra = {"from": days[0].isoformat()}
    write_source(out, "pos", pos, end.isoformat(), extra)
    for source, entities in platform.items():
        write_source(out, source, entities, end.isoformat(), extra)

    total_orders = len(pos["orders"])
    total_items = len(pos["order_items"])
    summary = {
        "ok": True,
        "out": out,
        "window": [days[0].isoformat(), end.isoformat()],
        "stores": [s["store_id"] for s in STORES],
        "orders": total_orders,
        "order_items": total_items,
        "purchase_lines": len(pos["purchase_orders"]),
        "note": "平台日报与 POS 订单在 S02/最后一天的 mt_waimai 上故意有 0.4% 差异，用于验证对账",
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
