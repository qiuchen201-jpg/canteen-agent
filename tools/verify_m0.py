#!/usr/bin/env python3
"""M0 验收脚本：静态检查 + 路径解析 + MCP 运行时 + 数据对账 + 护栏。

设计原则：期望值用**独立算法**从 raw ndjson 直接算，不拿 ETL 的输出当答案，
否则等于自己给自己判卷。

用法：
  python3 tools/verify_m0.py
  python3 tools/verify_m0.py --period 2026-11-24 2026-11-30 --compare 2026-11-17 2026-11-23
"""
import argparse
import glob
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "packages", "canteen-bundle", "py"))

import mcp_call  # noqa: E402

BUNDLE = os.path.join(ROOT, "packages", "canteen-bundle")
SNAPSHOT_ALL = os.path.join(ROOT, "data", "build", "all", "latest.sqlite")

results = []


def check(name, ok, detail=""):
    results.append({"check": name, "ok": bool(ok), "detail": detail})
    print("%s  %s%s" % ("PASS" if ok else "FAIL", name, ("  — " + str(detail)) if detail else ""))
    return ok


# ---------- 独立手算（直接读 raw） ----------

def raw_orders(period):
    lo, hi = period
    rows = []
    for path in glob.glob(os.path.join(ROOT, "data", "sample", "raw", "pos", "*", "pos_orders_*.ndjson")):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                row = json.loads(line)
                if lo <= row["biz_date"] <= hi and row.get("status") != "closed":
                    rows.append(row)
    return rows


def handcalc(period):
    rows = raw_orders(period)
    revenue = sum(r["amount"] - r.get("refund_amount", 0.0) for r in rows)
    gross = sum(r["gross_amount"] for r in rows)
    by_store = {}
    for r in rows:
        by_store.setdefault(r["store_id"], 0.0)
        by_store[r["store_id"]] += r["amount"] - r.get("refund_amount", 0.0)
    by_channel = {}
    for r in rows:
        by_channel.setdefault(r["channel"], 0.0)
        by_channel[r["channel"]] += r["amount"] - r.get("refund_amount", 0.0)
    return {"revenue": round(revenue, 2), "gross": round(gross, 2),
            "orders": len(rows), "by_store": {k: round(v, 2) for k, v in by_store.items()},
            "by_channel": {k: round(v, 2) for k, v in by_channel.items()}}


# ---------- 检查项 ----------

def check_static():
    required = [
        "package.json", "cordis.patch.yml", "docs/DETAIL.md", "icon.svg",
        "py/data_mcp.py", "py/etl.py", "py/contract.py", "py/common.py",
        "contracts/raw-v1.json", "schema/metrics.json", "schema/schema.sql",
    ]
    missing = [rel for rel in required if not os.path.exists(os.path.join(BUNDLE, rel))]
    check("bundle 文件齐全", not missing, "缺少：" + ",".join(missing) if missing else "11 个必需文件")

    skills = glob.glob(os.path.join(BUNDLE, "skills", "*", "SKILL.md"))
    check("技能数量 ≥6", len(skills) >= 6, "%d 个：%s" % (len(skills), ", ".join(sorted(
        os.path.basename(os.path.dirname(p)) for p in skills))))

    for script, label in ((["tools/gen_compositions.py", "--check"], "组合生成物与真源一致"),
                          (["tools/sync_bundle.py", "--check"], "bundle 内契约/schema 与仓库一致")):
        proc = subprocess.run([sys.executable, os.path.join(ROOT, script[0])] + script[1:],
                              cwd=ROOT, capture_output=True, text=True)
        check(label, proc.returncode == 0, (proc.stdout or proc.stderr).strip().splitlines()[-1:] or "")

    # preset 配置必须与官方 standard 对齐（2026-12-01 加载失败的根因就在这里）
    proc = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "check_preset_configs.py")],
                          cwd=ROOT, capture_output=True, text=True,
                          env={**os.environ, "DSH_INSTALL_DIR": os.environ.get("DSH_INSTALL_DIR", "")})
    check("preset 配置与 standard 对齐", proc.returncode == 0,
          (proc.stdout or proc.stderr).strip().splitlines()[-1] if (proc.stdout or proc.stderr) else "")

    # 生成物必须被真正使用：patch 里要出现 preset 声明与 MCP 条目
    patch = open(os.path.join(BUNDLE, "cordis.patch.yml"), encoding="utf-8").read()
    check("preset 声明存在", "id: preset-canteen" in patch and "id: canteen" in patch)
    check("MCP 条目存在", "serverName: canteen-data" in patch and "data_mcp.py" in patch)
    check("技能目录指向包内", "skills')" in patch or "'skills')" in patch)


def check_path_resolution():
    """模拟 Loader 的 !!js 求值：baseUrl = profile 里的 bundle 软链路径。"""
    profile = os.environ.get("DSH_PROFILE_DIR") or os.path.expanduser("~/.dsh/profiles/desktop")
    base = os.path.join(profile, "node_modules", "@canteen", "dsh-bundle", "cordis.patch.yml")
    script = """
const path = process.getBuiltinModule('node:path');
const baseUrl = process.argv[1];
const dir = path.dirname(decodeURIComponent(String(baseUrl).startsWith('file:') ? String(baseUrl).slice(7) : String(baseUrl)));
const fs = process.getBuiltinModule('node:fs');
console.log(JSON.stringify({
  dir,
  skills: fs.existsSync(path.join(dir, 'skills')),
  mcp: fs.existsSync(path.join(dir, 'py', 'data_mcp.py')),
  contracts: fs.existsSync(path.join(dir, 'contracts', 'raw-v1.json')),
}));
"""
    proc = subprocess.run(["node", "-e", script, base], capture_output=True, text=True)
    if proc.returncode != 0:
        return check("bundle 目录解析（模拟 Loader）", False, proc.stderr.strip()[:200])
    data = json.loads(proc.stdout)
    check("bundle 目录解析（模拟 Loader）", data["skills"] and data["mcp"] and data["contracts"], data["dir"])


def mcp_session():
    client = mcp_call.Client(mcp_call.SERVER, snapshot=SNAPSHOT_ALL)
    client.request("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                  "clientInfo": {"name": "verify_m0", "version": "0.1.0"}})
    client.notify("notifications/initialized")
    tools = client.request("tools/list")["tools"]
    return client, [t["name"] for t in tools]


def call(client, tool, args):
    res = client.request("tools/call", {"name": tool, "arguments": args})
    payload = json.loads(res["content"][0]["text"])
    return res.get("isError", False), payload


def check_mcp(cur, comp):
    client, names = mcp_session()
    try:
        check("MCP 工具数量 ≥11", len(names) >= 11, "%d 个" % len(names))

        err, env = call(client, "canteen_overview", {"date_from": cur[0], "date_to": cur[1]})
        if err:
            return check("canteen_overview", False, env)
        got = {m["name"]: m["value"] for m in env["metrics"]}
        hc = handcalc(cur)
        check("概览净营业额 = 独立手算", abs((got.get("revenue_net") or 0) - hc["revenue"]) < 0.05,
              "工具 %.2f / 手算 %.2f" % (got.get("revenue_net") or 0, hc["revenue"]))
        check("概览订单数 = 独立手算", got.get("order_count") == hc["orders"],
              "工具 %s / 手算 %s" % (got.get("order_count"), hc["orders"]))
        store_sum = round(sum(r["revenue_net"] for r in env["rows"]), 2)
        check("门店明细之和 = 合计", abs(store_sum - hc["revenue"]) < 0.05, "%.2f" % store_sum)
        check("答案带口径与新鲜度",
              bool(env["metrics"][0].get("definition")) and bool(env["data_freshness"].get("built_at")))

        err, cmp = call(client, "canteen_compare_periods", {
            "date_from": cur[0], "date_to": cur[1], "compare_from": comp[0], "compare_to": comp[1],
            "dimension": "store"})
        if err:
            return check("canteen_compare_periods", False, cmp)
        hc_prev = handcalc(comp)
        delta = round((hc["revenue"] - hc_prev["revenue"]) / hc_prev["revenue"] * 100.0, 2)
        rows_total = sum(r["revenue_net"] or 0 for r in cmp["rows"])
        check("环比合计 = 独立手算", abs(rows_total - hc["revenue"]) < 0.05, "%.2f" % rows_total)
        by_store = {r["dimension"]: r["revenue_net_delta_pct"] for r in cmp["rows"]}
        expect = round((hc["by_store"]["S01"] - hc_prev["by_store"]["S01"]) / hc_prev["by_store"]["S01"] * 100.0, 2)
        check("S01 环比 = 独立手算", abs((by_store.get("S01") or 0) - expect) < 0.02,
              "工具 %s / 手算 %s" % (by_store.get("S01"), expect))
        check("环比总变化率合理", -100 < delta < 100, "%.2f%%" % delta)

        err, bd = call(client, "canteen_breakdown", {"dimension": "channel", "date_from": cur[0], "date_to": cur[1]})
        if err:
            return check("canteen_breakdown", False, bd)
        ch_sum = round(sum(r["revenue_net"] for r in bd["rows"]), 2)
        check("渠道拆解之和 = 合计", abs(ch_sum - hc["revenue"]) < 0.05, "%.2f" % ch_sum)

        err, fun = call(client, "canteen_channel_funnel", {"date_from": cur[0], "date_to": cur[1],
                                                          "channel": "mt_waimai"})
        if err:
            return check("canteen_channel_funnel", False, fun)
        funnel_orders = sum(int(r["orders"] or 0) for r in fun["rows"])
        mt_orders = len([r for r in raw_orders(cur) if r["channel"] == "mt_waimai"])
        check("美团漏斗订单数 = 手算", funnel_orders == mt_orders, "工具 %d / 手算 %d" % (funnel_orders, mt_orders))
        cvr = [r["cvr_pct"] for r in fun["rows"]]
        check("转化率是比值而非编造", all(v is None or 0 < v <= 100 for v in cvr), cvr[:3])

        err, md = call(client, "canteen_metric_definition", {"name": "revenue_net"})
        check("口径字典可查", not err and md["metrics"][0].get("formula"), "")

        err, health = call(client, "canteen_data_health", {})
        check("健康度含对账与来源", not err and health["recon"] and health["sources"],
              "recon %d 项 / sources %s" % (len(health.get("recon") or []),
                                            [s.get("source") for s in (health.get("sources") or [])]))

        err, cost = call(client, "canteen_cost_supply", {"date_from": "2026-11-10", "date_to": "2026-11-30",
                                                        "top_n": 5})
        check("成本工具可用且带警告", not err and cost["rows"] and cost["caveats"], cost.get("caveats", [""])[0][:60])

        # 护栏
        for name, sql, code in (
            ("拒绝写操作", "DELETE FROM fact_order", "canteen/sql-not-select"),
            ("拒绝多语句", "SELECT 1; DROP TABLE fact_order", "canteen/sql-multi"),
            ("拒绝 PII", "SELECT member_phone FROM dim_member", "canteen/sql-pii"),
        ):
            err, payload = call(client, "canteen_query_sql", {"sql": sql})
            check(name, err and payload.get("error") == code, payload.get("error"))

        export_dir = os.path.join(ROOT, "exports")
        err, exp = call(client, "canteen_export", {"kind": "kpi_by_store_channel",
                                                   "date_from": cur[0], "date_to": cur[1],
                                                   "out_dir": export_dir})
        check("导出 CSV 成功", not err and os.path.exists(exp.get("path", "")), exp.get("path"))

        err, tr = call(client, "canteen_tracker_validate", {"path": os.path.join(ROOT, "config", "trackers",
                                                                                "example-wanda-hotpot.json")})
        check("竞品追踪配置可校验", not err and tr.get("ok") is True, tr.get("problems"))
    finally:
        client.close()


def check_scope_isolation():
    import sqlite3
    path = os.path.join(ROOT, "data", "build", "S01", "latest.sqlite")
    if not os.path.exists(path):
        return check("分片快照物理隔离", False, "缺少 S01 快照")
    conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
    stores = [r[0] for r in conn.execute("SELECT DISTINCT store_id FROM fact_order").fetchall()]
    members = [r[0] for r in conn.execute("SELECT DISTINCT store_id FROM dim_member WHERE store_id IS NOT NULL").fetchall()]
    conn.close()
    check("分片快照物理隔离", stores == ["S01"] and set(members) <= {"S01"},
          "fact_order stores=%s, dim_member stores=%s" % (stores, sorted(set(members))))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="verify_m0")
    parser.add_argument("--period", nargs=2, default=["2026-11-24", "2026-11-30"])
    parser.add_argument("--compare", nargs=2, default=["2026-11-17", "2026-11-23"])
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if not os.path.exists(SNAPSHOT_ALL):
        print("缺少快照：%s\n请先运行：python3 packages/canteen-bundle/py/etl.py build --raw data/sample/raw --out data/build"
              % SNAPSHOT_ALL)
        return 2

    check_static()
    check_path_resolution()
    check_mcp(tuple(args.period), tuple(args.compare))
    check_scope_isolation()

    failed = [r for r in results if not r["ok"]]
    summary = {"total": len(results), "failed": len(failed),
               "failed_checks": [r["check"] for r in failed]}
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    print("\n%s  %d 项检查，%d 项失败" % ("OK" if not failed else "FAILED", len(results), len(failed)))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
