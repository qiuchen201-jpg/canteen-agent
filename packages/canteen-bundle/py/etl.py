#!/usr/bin/env python3
"""canteen-etl：raw-v1 → 规范化 SQLite 星型模型 → 对账 → 分片快照发布。

用法：
  python3 etl.py validate --raw data/sample/raw
  python3 etl.py build    --raw data/sample/raw --out data/build
  python3 etl.py build    --raw data/sample/raw --out data/build --date-from 2025-11-01 --date-to 2025-11-30

退出码：0 成功；1 有阻断问题（契约失败 / 对账阻断）；2 用法错误。
"""
import argparse
import json
import os
import shutil
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import common  # noqa: E402
import contract as contract_mod  # noqa: E402

SCHEMA_VERSION = 1

CHANNEL_DIM = {
    "dine_in": ("堂食", "pos", "onsite"),
    "takeaway_self": ("自提", "pos", "onsite"),
    "mt_waimai": ("美团外卖", "meituan", "delivery"),
    "tb_shangou": ("淘宝闪购", "taobao", "delivery"),
    "dy_groupbuy": ("抖音团购", "douyin", "groupbuy"),
    "elm": ("饿了么", "meituan", "delivery"),
    "other": ("其他", "other", "other"),
}

# 校验阈值（对账用）；超阈值阻断发布
RECON_LIMITS = {
    "pos_vs_platform_gmv_pct": 2.0,
    "item_vs_order_amount_pct": 1.0,
}


class Stats(object):
    def __init__(self):
        self.rows = {}
        self.rejects = []
        self.manifests = []
        self.manifest_problems = []

    def add_rows(self, entity, n=1):
        self.rows[entity] = self.rows.get(entity, 0) + n

    def reject(self, entity, source, item):
        item = dict(item)
        item["entity"] = entity
        item["source"] = source
        self.rejects.append(item)

    def as_dict(self):
        return {
            "rows": self.rows,
            "reject_count": len(self.rejects),
            "rejects": self.rejects[:200],
            "manifests": self.manifests,
            "manifest_problems": self.manifest_problems,
        }


def collect(raw_dir, contract):
    """读取 raw 目录 → {entity: [(source, row)]}，同时校验。"""
    stats = Stats()
    data = {}
    for source, path in common.iter_raw_files(raw_dir):
        if os.path.basename(path) == "_manifest.json":
            try:
                manifest = common.load_json(path)
            except Exception as exc:  # noqa: BLE001
                stats.manifest_problems.append({"source": source, "file": path, "reason": "json: %s" % exc})
                continue
            problems = contract.validate_manifest(manifest)
            manifest["_path"] = os.path.relpath(path, raw_dir)
            manifest["_problems"] = problems
            stats.manifests.append(manifest)
            if problems:
                stats.manifest_problems.append({"source": source, "file": manifest["_path"], "problems": problems})
            continue

        entity = contract.entity_for_file(os.path.basename(path), source)
        if entity is None:
            stats.reject("-", source, {"file": os.path.basename(path), "reason": "unknown-entity-in-filename"})
            continue
        for row, err in common.ndjson_reader(path):
            if err is not None:
                stats.reject(entity, source, err)
                continue
            problems = contract.validate_row(entity, row)
            if problems:
                stats.reject(entity, source, {
                    "file": os.path.basename(path),
                    "order_id": row.get("order_id") or row.get("record_id") or row.get("item_id"),
                    "reasons": problems,
                })
                continue
            row["_source_run"] = row.get("_source_run") or os.path.basename(path)
            data.setdefault(entity, []).append((source, row))
            stats.add_rows(entity)
            # 顺手统计常见渠道，便于排查
    return data, stats


def _order_key(row):
    if row.get("order_id"):
        return str(row["order_id"])
    raw = "|".join(str(row.get(k, "")) for k in ("store_id", "biz_date", "ts", "amount"))
    return "AUTO-" + str(abs(hash(raw)) % (10 ** 12))


def _dedupe_orders(rows, stats):
    """同一 order_id 多源重复时以 pos 为准；其余记为重复。"""
    chosen = {}
    for source, row in rows:
        key = _order_key(row)
        row["_order_key"] = key
        prev = chosen.get(key)
        if prev is None:
            chosen[key] = (source, row)
            continue
        prev_source, prev_row = prev
        stats.reject("orders", source, {
            "order_id": key,
            "reason": "duplicate-order-id",
            "kept_source": prev_source,
        })
        if source == "pos" and prev_source != "pos":
            chosen[key] = (source, row)
    return list(chosen.values())


def _insert(conn, table, row, columns):
    cols = [c for c in columns if c in row]
    placeholders = ", ".join("?" for _ in cols)
    sql = "INSERT OR REPLACE INTO %s (%s) VALUES (%s)" % (table, ", ".join(cols), placeholders)
    conn.execute(sql, [row[c] for c in cols])


def build_db(raw_dir, out_dir, contract, date_from=None, date_to=None, scope_stores=None):
    data, stats = collect(raw_dir, contract)

    os.makedirs(out_dir, exist_ok=True)
    db_path = os.path.join(out_dir, "_build.sqlite")
    if os.path.exists(db_path):
        os.remove(db_path)
    conn = common.connect_rw(db_path)
    common.ensure_schema(conn, os.path.join(common.repo_root(), "schema", "schema.sql"))

    # ---------- 维度 ----------
    for _source, row in data.get("stores", []):
        _insert(conn, "dim_store", {
            "store_id": row["store_id"], "name": row["name"], "city": row.get("city"),
            "region": row.get("region"), "business_type": row.get("business_type"),
            "open_date": row.get("open_date"), "seats": row.get("seats"),
            "close_time": row.get("close_time"), "target_daily": row.get("target_daily"),
        }, ["store_id", "name", "city", "region", "business_type", "open_date", "seats", "close_time", "target_daily"])

    for _source, row in data.get("suppliers", []):
        _insert(conn, "dim_supplier", row, ["vendor_id", "name", "category"])

    for _source, row in data.get("menu", []):
        _insert(conn, "dim_item", {
            "item_id": row["item_id"], "name": row["item_name"], "category": row.get("category"),
            "spec": row.get("spec"), "list_price": row.get("list_price"), "status": row.get("status", "on"),
        }, ["item_id", "name", "category", "spec", "list_price", "status"])

    for channel_id, (name, platform, kind) in CHANNEL_DIM.items():
        conn.execute("INSERT OR REPLACE INTO dim_channel (channel_id,name,platform,kind) VALUES (?,?,?,?)",
                     (channel_id, name, platform, kind))

    for _source, row in data.get("members", []):
        conn.execute("INSERT OR REPLACE INTO dim_member (member_id_hash,level,join_date,store_id) VALUES (?,?,?,?)",
                     (common.hash_member(row["member_id"]), row.get("level"), row.get("join_date"), row.get("store_id")))

    # ---------- 订单 ----------
    orders = _dedupe_orders(data.get("orders", []), stats)
    kept_order_ids = set()
    for _source, row in orders:
        biz_date = row["biz_date"]
        if date_from and biz_date < date_from:
            continue
        if date_to and biz_date > date_to:
            continue
        status = row.get("status") or "paid"
        if status == "unknown":
            status = "paid"  # 渠道未给状态时按已支付处理，并在对账里可见
        conn.execute(
            "INSERT OR REPLACE INTO fact_order (order_id,store_id,channel_id,biz_date,ts,status,gross_amount,discount,"
            "net_amount,refund_amount,platform_fee,subsidy,delivery_fee,member_id_hash,invoice_no,source_run,ingested_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (row["_order_key"], row["store_id"], row["channel"], biz_date, row.get("ts"), status,
             common.money(row.get("gross_amount")), common.money(row.get("discount")),
             common.money(row.get("amount")), common.money(row.get("refund_amount")) or 0.0,
             common.money(row.get("platform_fee")) or 0.0, common.money(row.get("subsidy")) or 0.0,
             common.money(row.get("delivery_fee")) or 0.0,
             common.hash_member(row["member_id"]) if row.get("member_id") else None,
             row.get("invoice_no"), row["_source_run"], common.now_iso()),
        )
        kept_order_ids.add(row["_order_key"])

    # ---------- 订单明细 ----------
    line_seq = {}
    for _source, row in data.get("order_items", []):
        order_key = str(row["order_id"])
        if order_key not in kept_order_ids:
            stats.reject("order_items", _source, {"order_id": order_key, "reason": "order-not-ingested"})
            continue
        line_no = row.get("line_no")
        if line_no is None:
            line_seq[order_key] = line_seq.get(order_key, 0) + 1
            line_no = line_seq[order_key]
        conn.execute(
            "INSERT OR REPLACE INTO fact_order_item (order_id,line_no,store_id,biz_date,item_id,item_name,category,"
            "qty,unit_price,amount,cost_standard,source_run) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (order_key, int(line_no), row["store_id"], row["biz_date"], row["item_id"], row.get("item_name"),
             row.get("category"), float(row["qty"]), common.money(row.get("unit_price")),
             common.money(row["amount"]), common.money(row.get("cost_standard")), row["_source_run"]),
        )

    # ---------- 渠道日报 ----------
    for _source, row in data.get("channels", []):
        biz_date = row["biz_date"]
        if date_from and biz_date < date_from:
            continue
        if date_to and biz_date > date_to:
            continue
        conn.execute(
            "INSERT OR REPLACE INTO fact_channel_daily (store_id,channel_id,biz_date,impressions,visits,orders,gmv,"
            "net_amount,commission,subsidy,refunds,rating,review_count,deal_sold,deal_redeemed,source_run) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (row["store_id"], row["channel"], biz_date, row.get("impressions"), row.get("visits"), row.get("orders"),
             common.money(row.get("gmv")), common.money(row.get("net_amount")), common.money(row.get("commission")),
             common.money(row.get("subsidy")), common.money(row.get("refunds")), row.get("rating"),
             row.get("review_count"), row.get("deal_sold"), row.get("deal_redeemed"), row["_source_run"]),
        )

    # ---------- 活动 / 评价 ----------
    for _source, row in data.get("promos", []):
        conn.execute(
            "INSERT OR REPLACE INTO fact_platform_promo (store_id,channel_id,biz_date,campaign,spend,subsidy,redemptions,source_run) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (row["store_id"], row["channel"], row["biz_date"], row.get("campaign") or "unknown",
             common.money(row.get("spend")), common.money(row.get("subsidy")), row.get("redemptions"), row["_source_run"]),
        )

    for _source, row in data.get("reviews", []):
        conn.execute(
            "INSERT INTO fact_review (store_id,channel_id,biz_date,rating,tags,text,source_run) VALUES (?,?,?,?,?,?,?)",
            (row["store_id"], row["channel"], row["biz_date"], row.get("rating"), row.get("tags"),
             (row.get("text") or "")[:500], row["_source_run"]),
        )

    # ---------- 供应链 / 成本 ----------
    po_totals = []
    po_seq = {}
    for _source, row in data.get("purchase_orders", []):
        po_id = row.get("po_id") or "PO-%s-%s-%s" % (row["store_id"], row["biz_date"], row["sku"])
        po_seq[po_id] = po_seq.get(po_id, 0) + 1
        line_no = po_seq[po_id]
        conn.execute(
            "INSERT OR REPLACE INTO fact_purchase (po_id,line_no,store_id,biz_date,vendor_id,sku,qty,unit,unit_price,"
            "amount,tax_amount,invoice_no,source_run) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (po_id, line_no, row["store_id"], row["biz_date"], row.get("vendor_id"), row["sku"],
             float(row["qty"]), row.get("unit"), common.money(row.get("unit_price")), common.money(row["amount"]),
             common.money(row.get("tax_amount")), row.get("invoice_no"), row["_source_run"]),
        )

    for _source, row in data.get("stock_snapshots", []):
        conn.execute(
            "INSERT OR REPLACE INTO fact_inventory_snapshot (store_id,biz_date,sku,qty,unit_cost,amount,source_run) "
            "VALUES (?,?,?,?,?,?,?)",
            (row["store_id"], row["biz_date"], row["sku"], float(row["qty"]), common.money(row.get("unit_cost")),
             common.money(row.get("amount")), row["_source_run"]),
        )

    for _source, row in data.get("cost_cards", []):
        conn.execute(
            "INSERT OR REPLACE INTO fact_cost_standard (item_id,version,sku,qty,unit_cost,effective_from,source_run) "
            "VALUES (?,?,?,?,?,?,?)",
            (row["item_id"], row.get("version") or "v1", row["sku"], float(row["qty"]),
             float(row["unit_cost"]), row.get("effective_from"), row["_source_run"]),
        )

    # ---------- 会员到店（由订单派生） ----------
    conn.execute(
        "INSERT OR REPLACE INTO fact_member_visit (store_id,biz_date,member_id_hash,visits,spend,source_run) "
        "SELECT store_id, biz_date, member_id_hash, COUNT(*), SUM(net_amount), 'derived-from-orders' "
        "FROM fact_order WHERE member_id_hash IS NOT NULL GROUP BY store_id, biz_date, member_id_hash"
    )

    # ---------- 口径 ----------
    metrics = common.load_json(os.path.join(common.repo_root(), "schema", "metrics.json"))
    for m in metrics.get("metrics", []):
        conn.execute(
            "INSERT OR REPLACE INTO meta_metric (name,definition,formula,unit,owner,version,effective_from) VALUES (?,?,?,?,?,?,?)",
            (m["name"], m.get("definition", ""), m.get("formula", ""), m.get("unit"),
             m.get("owner"), metrics.get("version"), common.now_iso()[:10]),
        )

    # ---------- 运行记录与对账 ----------
    run_id = "run-" + uuid.uuid4().hex[:12]
    recon = run_recon(conn)
    for item in recon:
        conn.execute(
            "INSERT INTO meta_recon (run_id,check_name,left_value,right_value,delta_pct,passed,detail) VALUES (?,?,?,?,?,?,?)",
            (run_id, item["check"], item["left"], item["right"], item["delta_pct"], int(item["passed"]), item.get("detail")),
        )

    reject_count = len(stats.rejects)
    for manifest in stats.manifests:
        conn.execute(
            "INSERT OR REPLACE INTO meta_etl_run (run_id,source,started_at,finished_at,files,rows,rejects,status,errors) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            ("%s:%s" % (run_id, manifest.get("source")), manifest.get("source"),
             manifest.get("captured_at"), common.now_iso(), len(manifest.get("files") or []),
             json.dumps(manifest.get("rows") or {}, ensure_ascii=False), 0,
             manifest.get("status"), json.dumps(manifest.get("_problems") or [], ensure_ascii=False)),
        )
    if not stats.manifests:
        conn.execute(
            "INSERT OR REPLACE INTO meta_etl_run (run_id,source,started_at,finished_at,files,rows,rejects,status,errors) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (run_id, "all", common.now_iso(), common.now_iso(), 0, "{}", reject_count, "ok", "null"),
        )

    conn.commit()

    meta = {
        "schema_version": SCHEMA_VERSION,
        "built_at": common.now_iso(),
        "metric_dict_version": metrics.get("version"),
        "run_id": run_id,
        "scopes": ["all"] + sorted([r["store_id"] for (_s, r) in data.get("stores", [])]),
        "recon": recon,
        "partial": any((m.get("status") != "ok") for m in stats.manifests) if stats.manifests else False,
        "sources": sorted({m.get("source") for m in stats.manifests if m.get("source")}),
    }
    return conn, db_path, stats, recon, meta


def run_recon(conn):
    results = []

    def scalar(sql, params=()):
        row = conn.execute(sql, params).fetchone()
        return row[0] if row else None

    n_rows = scalar("SELECT COUNT(*) FROM fact_order") or 0
    results.append({"check": "fact_order_rows_positive", "left": float(n_rows), "right": 0.0,
                    "delta_pct": 0.0, "passed": n_rows > 0, "detail": "订单数为 0 说明没有可用数据"})

    # 渠道对账：订单库净额 vs 平台日报净额（仅平台提供的渠道）
    for row in conn.execute(
        "SELECT c.channel_id, "
        " (SELECT COALESCE(SUM(net_amount),0) FROM fact_order o WHERE o.channel_id=c.channel_id), "
        " COALESCE(SUM(c.net_amount),0) "
        "FROM fact_channel_daily c GROUP BY c.channel_id"
    ).fetchall():
        channel, order_sum, daily_sum = row[0], float(row[1] or 0), float(row[2] or 0)
        if daily_sum == 0:
            continue
        delta = abs(order_sum - daily_sum) / abs(daily_sum) * 100.0
        results.append({
            "check": "pos_vs_platform_gmv:%s" % channel,
            "left": round(order_sum, 2), "right": round(daily_sum, 2),
            "delta_pct": round(delta, 4),
            "passed": delta <= RECON_LIMITS["pos_vs_platform_gmv_pct"],
            "detail": "POS 订单净额 vs 平台日报净额",
        })

    # 明细与主单金额勾稽
    order_sum = float(scalar("SELECT COALESCE(SUM(net_amount),0) FROM fact_order") or 0)
    item_sum = float(scalar("SELECT COALESCE(SUM(amount),0) FROM fact_order_item") or 0)
    if order_sum:
        delta = abs(order_sum - item_sum) / order_sum * 100.0
        results.append({
            "check": "item_vs_order_amount",
            "left": round(item_sum, 2), "right": round(order_sum, 2),
            "delta_pct": round(delta, 4),
            "passed": delta <= RECON_LIMITS["item_vs_order_amount_pct"],
            "detail": "订单明细金额 vs 主单金额（明细可能不含配送费/服务费）",
        })

    # 库存滚动：某日快照存在但无采购时留空，M1 起接出库后再启用
    return results


STORE_TABLES = [
    "fact_order", "fact_order_item", "fact_channel_daily", "fact_platform_promo",
    "fact_review", "fact_member_visit", "fact_purchase", "fact_inventory_snapshot",
    "fact_expense_reimburse",
]
GLOBAL_TABLES = [
    "dim_channel", "dim_item", "dim_supplier", "fact_cost_standard", "fact_quote",
    "meta_metric", "meta_etl_run", "meta_recon",
]


def scoped_copy(src_path, dst_path, store_id):
    if os.path.exists(dst_path):
        os.remove(dst_path)
    src = common.connect_ro(src_path)
    dst = common.connect_rw(dst_path)
    common.ensure_schema(dst, os.path.join(common.repo_root(), "schema", "schema.sql"))
    for table in GLOBAL_TABLES:
        for row in src.execute("SELECT * FROM %s" % table):
            cols = row.keys()
            dst.execute("INSERT OR REPLACE INTO %s (%s) VALUES (%s)" % (
                table, ",".join(cols), ",".join("?" for _ in cols)), [row[c] for c in cols])
    for table in STORE_TABLES:
        for row in src.execute("SELECT * FROM %s WHERE store_id=?" % table, (store_id,)):
            cols = row.keys()
            dst.execute("INSERT OR REPLACE INTO %s (%s) VALUES (%s)" % (
                table, ",".join(cols), ",".join("?" for _ in cols)), [row[c] for c in cols])
    for row in src.execute("SELECT * FROM dim_store WHERE store_id=?", (store_id,)):
        dst.execute("INSERT OR REPLACE INTO dim_store (store_id,name,city,region,business_type,open_date,seats,close_time,target_daily) VALUES (?,?,?,?,?,?,?,?,?)",
                    tuple(row))
    for row in src.execute("SELECT * FROM dim_member WHERE store_id=?", (store_id,)):
        dst.execute("INSERT OR REPLACE INTO dim_member (member_id_hash,level,join_date,store_id) VALUES (?,?,?,?)", tuple(row))
    for row in src.execute("SELECT * FROM dim_competitor WHERE store_id=?", (store_id,)):
        dst.execute("INSERT OR REPLACE INTO dim_competitor (competitor_id,name,brand,category,store_id,distance_m) VALUES (?,?,?,?,?,?)", tuple(row))
    for row in src.execute("SELECT * FROM fact_competitor_snapshot WHERE competitor_id IN (SELECT competitor_id FROM dim_competitor)"):
        cols = row.keys()
        dst.execute("INSERT OR REPLACE INTO fact_competitor_snapshot (%s) VALUES (%s)" % (
            ",".join(cols), ",".join("?" for _ in cols)), [row[c] for c in cols])
    # meta_snapshot 由调用方写
    dst.commit()
    src.close()
    return dst


def _checksum(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def publish(db_path, out_dir, stats, recon, meta):
    root = common.repo_root()
    results = []
    scopes = [("all", None)] + [(s, s) for s in meta["scopes"] if s != "all"]
    for scope, store_id in scopes:
        scope_dir = os.path.join(out_dir, scope)
        os.makedirs(scope_dir, exist_ok=True)
        stamp = common.today().strftime("%Y%m%d")
        target = os.path.join(scope_dir, "canteen-%s-%s.sqlite" % (scope.replace(":", "-"), stamp))
        if store_id is None:
            shutil.copyfile(db_path, target)
            conn = common.connect_rw(target)
        else:
            conn = scoped_copy(db_path, target, store_id)
        date_min, date_max = conn.execute(
            "SELECT MIN(biz_date), MAX(biz_date) FROM fact_order").fetchone()
        row_counts = {}
        for (table,) in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
            row_counts[table] = conn.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]
        stores = [r[0] for r in conn.execute("SELECT store_id FROM dim_store ORDER BY store_id").fetchall()]
        conn.execute(
            "INSERT OR REPLACE INTO meta_snapshot (key,value) VALUES (?,?)", ("scope", scope))
        conn.execute(
            "INSERT OR REPLACE INTO meta_snapshot (key,value) VALUES (?,?)", ("stores", json.dumps(stores, ensure_ascii=False)))
        conn.execute(
            "INSERT OR REPLACE INTO meta_snapshot (key,value) VALUES (?,?)", ("schema_version", str(SCHEMA_VERSION)))
        conn.execute(
            "INSERT OR REPLACE INTO meta_snapshot (key,value) VALUES (?,?)", ("built_at", meta["built_at"]))
        conn.commit()
        conn.close()

        manifest = {
            "schema_version": SCHEMA_VERSION,
            "scope": scope,
            "built_at": meta["built_at"],
            "date_range": [date_min, date_max],
            "partial": meta["partial"],
            "row_counts": row_counts,
            "source_runs": [
                {"source": m.get("source"), "status": m.get("status"),
                 "rows": m.get("rows"), "file": m.get("_path")}
                for m in stats.manifests
            ],
            "recon": recon,
            "metric_dict_version": meta["metric_dict_version"],
            "checksum": _checksum(target),
            "file": os.path.basename(target),
        }
        common.dump_json(manifest, os.path.join(scope_dir, "canteen-%s-%s.manifest.json" % (scope.replace(":", "-"), stamp)))
        latest = os.path.join(scope_dir, "latest.sqlite")
        shutil.copyfile(target, latest)
        common.dump_json(manifest, os.path.join(scope_dir, "latest.manifest.json"))
        results.append(manifest)
    common.dump_json({"built_at": meta["built_at"], "scopes": results}, os.path.join(out_dir, "build-manifest.json"))
    return results


def cmd_validate(args):
    contract = contract_mod.load()
    _data, stats = collect(args.raw, contract)
    report = stats.as_dict()
    report["contract_version"] = contract.version
    report["ok"] = (not stats.rejects) and (not stats.manifest_problems)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


def cmd_build(args):
    contract = contract_mod.load()
    conn, db_path, stats, recon, meta = build_db(
        args.raw, args.out, contract, date_from=args.date_from, date_to=args.date_to)
    conn.close()

    blocked = [r for r in recon if not r["passed"]]
    if blocked and not args.allow_blocked:
        print(json.dumps({"ok": False, "blocked_recon": blocked,
                          "rejects": stats.rejects[:50]}, ensure_ascii=False, indent=2))
        return 1

    manifests = publish(db_path, args.out, stats, recon, meta)
    summary = {
        "ok": True,
        "scopes": [m["scope"] for m in manifests],
        "date_range": manifests[0]["date_range"],
        "partial": manifests[0]["partial"],
        "reject_count": len(stats.rejects),
        "recon_failed": blocked,
        "out": args.out,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="canteen-etl")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_val = sub.add_parser("validate", help="仅校验 raw-v1 契约")
    p_val.add_argument("--raw", required=True)
    p_val.set_defaults(func=cmd_validate)

    p_build = sub.add_parser("build", help="规范化 + 对账 + 发布快照")
    p_build.add_argument("--raw", required=True)
    p_build.add_argument("--out", required=True)
    p_build.add_argument("--date-from")
    p_build.add_argument("--date-to")
    p_build.add_argument("--allow-blocked", action="store_true", help="对账不通过也发布（仅调试用）")
    p_build.set_defaults(func=cmd_build)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
