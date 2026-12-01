#!/usr/bin/env python3
"""canteen-data-mcp：只读经营数据 MCP server（stdio）。

设计要点：
- 只读打开快照（mode=ro），任何写操作都不可能发生。
- 每个结果都带「口径 + 数据新鲜度 + 缺口」信封，回答里的数字必须能指回口径。
- 门店隔离靠**分片快照**（物理不含他店行），不靠提示词；本进程再校验 scope 配置与快照一致。
- 协议：JSON-RPC 2.0 over stdio；initialize 回显客户端协议版本以兼容各版本 MCP 客户端。

环境变量：
  CANTEEN_SNAPSHOT       指定快照文件（优先）
  CANTEEN_SNAPSHOT_DIR   快照目录（默认 <repo>/data/build）
  CANTEEN_SCOPE          期望的 scope（all / S01 …），与实际不符则报错
  CANTEEN_METRICS        口径字典路径（默认 <repo>/schema/metrics.json）
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import common  # noqa: E402

SERVER_NAME = "canteen-data"
SERVER_VERSION = "0.1.0"
SCHEMA_VERSION = 1
DEFAULT_LIMIT = 200
MAX_LIMIT = 2000

PII_PATTERN = re.compile(r"(phone|mobile|id_card|address|真实姓名|手机号|身份证|住址)", re.I)
SELECT_PATTERN = re.compile(r"^\s*(select|with)\b", re.I)


class ToolError(Exception):
    def __init__(self, message, code="canteen/error"):
        super().__init__(message)
        self.code = code


def resolve_snapshot(explicit=None, snapshot_dir=None, scope=None):
    """解析顺序：显式文件 > 显式目录+scope > 环境变量 > 开发期仓库目录 > ~/CanteenData。

    显式参数优先，是因为 MCP 子进程的环境变量不保证被宿主透传；
    组合包里用命令行参数传路径，比依赖 .env 更确定。
    """
    if explicit:
        return os.path.abspath(explicit)
    if snapshot_dir:
        return os.path.abspath(os.path.join(snapshot_dir, scope or "all", "latest.sqlite"))
    env_file = os.environ.get("CANTEEN_SNAPSHOT")
    if env_file:
        return os.path.abspath(env_file)
    scope = scope or os.environ.get("CANTEEN_SCOPE") or "all"
    base = os.environ.get("CANTEEN_SNAPSHOT_DIR")
    if not base:
        # 开发期：bundle 通过软链装进 profile 时，repo_root 指向软链；再试真实路径，
        # 这样本机开发不用配任何环境变量就能读到仓库里的 data/build。
        repo = common.repo_root()
        real = os.path.realpath(repo)
        candidates = [
            os.path.join(repo, "data", "build"),
            os.path.join(real, "data", "build"),
            # 开发期 bundle 位于 <repo>/packages/canteen-bundle：从真实路径回退两级找仓库
            os.path.join(os.path.dirname(os.path.dirname(real)), "data", "build"),
        ]
        base = next((c for c in candidates if os.path.isdir(c)), None)
    if not base:
        base = os.path.join(os.path.expanduser("~"), "CanteenData")
    return os.path.join(base, scope, "latest.sqlite")


class Snapshot(object):
    """懒加载快照：配置缺失时不要启动即崩。

    原因：同事第一次装完 bundle 时快照目录往往还没配好；此时工具列表仍应可见，
    调用工具时再给出一条可操作的配置指引。
    """

    def __init__(self, path):
        self.path = path
        self._conn = None
        self._meta = None

    def ensure(self):
        if self._conn is not None:
            return self
        if not os.path.exists(self.path):
            raise ToolError(
                "找不到数据快照：%s\n"
                "处理：① 运行 tools/bootstrap_oncall.sh 初始化 ~/CanteenData；"
                "② 或用 --snapshot-dir 指定快照根目录（其中应包含 <scope>/latest.sqlite）；"
                "③ 或请数据发布者同步最新快照。" % self.path,
                code="canteen/snapshot-missing")
        try:
            self._conn = common.connect_ro(self.path)
        except Exception as exc:  # noqa: BLE001
            raise ToolError("打开快照失败：%s（%s）" % (self.path, exc), code="canteen/snapshot-open")
        self._meta = {}
        for row in self._conn.execute("SELECT key, value FROM meta_snapshot"):
            self._meta[row["key"]] = row["value"]
        expected = os.environ.get("CANTEEN_SCOPE")
        actual = self._meta.get("scope", "unknown")
        if expected and expected != actual:
            raise ToolError(
                "快照 scope=%s 与环境变量 CANTEEN_SCOPE=%s 不一致；请检查 CANTEEN_SNAPSHOT/SNAPSHOT_DIR 配置"
                % (actual, expected), code="canteen/scope-mismatch")
        return self

    @property
    def conn(self):
        return self.ensure()._conn

    @property
    def meta(self):
        self.ensure()
        return self._meta

    @property
    def scope(self):
        return self.meta.get("scope", "unknown")

    @property
    def stores(self):
        return json.loads(self.meta.get("stores") or "[]")

    def query(self, sql, params=()):
        cur = self.conn.execute(sql, params)
        return [dict(row) for row in cur.fetchall()]

    def scalar(self, sql, params=()):
        row = self.conn.execute(sql, params).fetchone()
        return row[0] if row else None


class Context(object):
    """日期范围、口径字典与信封构造。"""

    def __init__(self, snap, metrics=None):
        self.snap = snap
        self.metrics = metrics or {}

    @property
    def bounds(self):
        row = self.snap.conn.execute("SELECT MIN(biz_date), MAX(biz_date) FROM fact_order").fetchone()
        return (row[0], row[1]) if row and row[0] else (None, None)

    def resolve_period(self, date_from, date_to):
        lo, hi = self.bounds
        if lo is None:
            raise ToolError("快照中没有订单数据（date_range 为空），请先跑 etl build", code="canteen/no-data")
        date_to = date_to or hi
        if date_from:
            date_from = date_from
        else:
            # 默认：最后一个营业日的最近 7 天
            import datetime as dt
            date_from = (common.parse_date(date_to) - dt.timedelta(days=6)).isoformat()
        if common.parse_date(date_from) > common.parse_date(date_to):
            raise ToolError("date_from 晚于 date_to", code="canteen/bad-period")
        return date_from, date_to

    def definition(self, name):
        return self.metrics.get(name, {})

    def metric(self, name, value, unit=None, definition=None, caveat=None):
        meta = self.definition(name)
        item = {
            "name": name,
            "label": meta.get("label", name),
            "value": value,
            "unit": unit or meta.get("unit"),
            "definition": definition or meta.get("definition"),
        }
        if caveat or meta.get("caveat"):
            item["caveat"] = caveat or meta.get("caveat")
        return item

    def envelope(self, date_from, date_to, metrics, rows=None, caveats=None, extra=None):
        env = {
            "scope": self.snap.scope,
            "stores": self.snap.stores,
            "period": {"from": date_from, "to": date_to},
            "data_freshness": {
                "built_at": self.snap.meta.get("built_at"),
                "schema_version": self.snap.meta.get("schema_version"),
                "partial": self.snap.meta.get("partial") == "true",
                "snapshot": os.path.basename(self.snap.path),
            },
            "metrics": metrics,
            "rows": rows or [],
            "caveats": caveats or [],
        }
        if extra:
            env.update(extra)
        return env


# ---------------------------- SQL 片段 ----------------------------

VALID_STATUS = "('paid','partial_refunded','unknown')"


def _join_order_items():
    return ("LEFT JOIN (SELECT order_id, SUM(qty*cost_standard) AS std_cost, SUM(qty) AS qty "
            "FROM fact_order_item GROUP BY order_id) i ON i.order_id = o.order_id")


def kpi_sql(where="1=1", group_by=""):
    """KPI 聚合；group_by 为空时只是一行合计。"""
    return (
        "SELECT {group} "
        "COALESCE(SUM(o.net_amount),0) - COALESCE(SUM(o.refund_amount),0) AS revenue_net, "
        "COALESCE(SUM(o.gross_amount),0) AS revenue_gross, "
        "COUNT(*) AS order_count, "
        "COALESCE(SUM(o.refund_amount),0) AS refund_amount, "
        "COALESCE(SUM(o.platform_fee),0) AS platform_fee, "
        "COALESCE(SUM(o.subsidy),0) AS subsidy, "
        "COALESCE(SUM(i.std_cost),0) AS standard_cogs "
        "FROM fact_order o {join} WHERE o.status IN {status} AND {where} {group_tail}"
    ).format(group=group_by + "," if group_by else "", join=_join_order_items(),
             status=VALID_STATUS, where=where,
             group_tail=("GROUP BY " + group_by) if group_by else "")


def _safe_float(value, digits=2):
    if value is None:
        return None
    return round(float(value), digits)


def _ratio(num, den, pct=False, digits=4):
    try:
        if den in (None, 0):
            return None
        v = float(num) / float(den)
        return round(v * 100.0, 2) if pct else round(v, digits)
    except (TypeError, ZeroDivisionError):
        return None


class Tools(object):
    def __init__(self, ctx):
        self.ctx = ctx
        self.snap = ctx.snap
        self.registry = {}
        self._register()

    # ---------- 注册 ----------
    def _register(self):
        self.registry = {
            "canteen_overview": {
                "description": "期间核心 KPI（净营业额/订单数/客单价/退款率/理论毛利率/平台佣金），可按门店返回。"
                               "默认返回全部门店合计 + 每店明细。这是回答“上周各店渠道营业额与环比”一类问题的首选工具。",
                "inputSchema": _schema({
                    "date_from": {"type": "string", "description": "YYYY-MM-DD"},
                    "date_to": {"type": "string", "description": "YYYY-MM-DD"},
                    "group_by_store": {"type": "boolean", "description": "是否返回门店明细，默认 true"},
                }),
                "handler": self.overview,
            },
            "canteen_kpi_series": {
                "description": "单个指标的时间序列（按日或按周），可按门店/渠道拆分。",
                "inputSchema": _schema({
                    "metric": {"type": "string", "enum": ["revenue_net", "revenue_gross", "order_count", "ticket_avg", "refund_rate", "standard_cogs"]},
                    "date_from": {"type": "string"},
                    "date_to": {"type": "string"},
                    "granularity": {"type": "string", "enum": ["day", "week"], "default": "day"},
                    "dimension": {"type": "string", "enum": ["store", "channel"], "description": "可选拆分维度"},
                }, required=["metric", "date_from", "date_to"]),
                "handler": self.kpi_series,
            },
            "canteen_compare_periods": {
                "description": "两个等长期间对比：净营业额、订单数、客单价、退款率的变化量与变化率。",
                "inputSchema": _schema({
                    "date_from": {"type": "string"},
                    "date_to": {"type": "string"},
                    "compare_from": {"type": "string"},
                    "compare_to": {"type": "string"},
                    "dimension": {"type": "string", "enum": ["none", "store", "channel"], "default": "none"},
                }, required=["date_from", "date_to", "compare_from", "compare_to"]),
                "handler": self.compare_periods,
            },
            "canteen_breakdown": {
                "description": "按维度拆解某个指标：store / channel / category / item / hour。",
                "inputSchema": _schema({
                    "dimension": {"type": "string", "enum": ["store", "channel", "category", "item", "hour"]},
                    "date_from": {"type": "string"},
                    "date_to": {"type": "string"},
                    "metric": {"type": "string", "enum": ["revenue_net", "order_count", "standard_cogs"], "default": "revenue_net"},
                    "limit": {"type": "integer", "default": 30},
                }, required=["dimension", "date_from", "date_to"]),
                "handler": self.breakdown,
            },
            "canteen_channel_funnel": {
                "description": "渠道漏斗与平台经营指标：曝光、进店、下单、转化率、佣金、评分、团购核销率。"
                               "注意：曝光/进店只有平台后台有，缺失时该指标为空，不要用订单数反推。",
                "inputSchema": _schema({
                    "date_from": {"type": "string"},
                    "date_to": {"type": "string"},
                    "channel": {"type": "string", "description": "可选，如 mt_waimai"},
                }, required=["date_from", "date_to"]),
                "handler": self.channel_funnel,
            },
            "canteen_cost_supply": {
                "description": "供应链与成本：采购额、按 SKU 的采购均价、理论成本、成本差异、库存金额、损耗提示。",
                "inputSchema": _schema({
                    "date_from": {"type": "string"},
                    "date_to": {"type": "string"},
                    "top_n": {"type": "integer", "default": 10},
                }, required=["date_from", "date_to"]),
                "handler": self.cost_supply,
            },
            "canteen_metric_definition": {
                "description": "查询口径定义（回答前应先查，确保口径正确）。不传 name 返回全部口径。",
                "inputSchema": _schema({
                    "name": {"type": "string", "description": "指标名，如 revenue_net"},
                }),
                "handler": self.metric_definition,
            },
            "canteen_data_health": {
                "description": "数据健康：快照构建时间、口径版本、缺源情况、对账结果、各表行数。回答前如需说明数据可信度可调用。",
                "inputSchema": _schema({}),
                "handler": self.data_health,
            },
            "canteen_query_sql": {
                "description": "只读 SQL 逃生舱：仅允许单条 SELECT/WITH，禁止写操作与 PII 列，强制 LIMIT。"
                               "优先使用其它结构化工具；本工具用于探索性核对。",
                "inputSchema": _schema({
                    "sql": {"type": "string"},
                    "limit": {"type": "integer", "default": 100},
                }, required=["sql"]),
                "handler": self.query_sql,
            },
            "canteen_export": {
                "description": "把结构化结果导出为 CSV（stdout 返回路径）。用于把数据交给 Office 工具做报表。",
                "inputSchema": _schema({
                    "kind": {"type": "string", "enum": ["kpi_by_store_channel", "channel_funnel", "purchase_by_sku"]},
                    "date_from": {"type": "string"},
                    "date_to": {"type": "string"},
                    "out_dir": {"type": "string", "description": "输出目录，默认 ./exports"},
                }, required=["kind", "date_from", "date_to"]),
                "handler": self.export,
            },
            "canteen_tracker_validate": {
                "description": "校验竞品追踪配置（trackers/*.json）是否符合 schema，返回问题清单。Agent 建追踪任务后必须调用。",
                "inputSchema": _schema({
                    "path": {"type": "string", "description": "tracker 配置文件路径"},
                }, required=["path"]),
                "handler": self.tracker_validate,
            },
        }

    # ---------- 工具实现 ----------
    def overview(self, args):
        date_from, date_to = self.ctx.resolve_period(args.get("date_from"), args.get("date_to"))
        where = "o.biz_date BETWEEN ? AND ?"
        params = (date_from, date_to)
        total = self.snap.query(kpi_sql(where), params)[0]
        metrics = self._kpi_metrics(total)
        rows = []
        if args.get("group_by_store", True):
            for rec in self.snap.query(kpi_sql(where, "o.store_id"), params):
                rows.append(dict(self._kpi_row(rec), store_id=rec["store_id"]))
        caveats = self._caveats(date_from, date_to)
        return self.ctx.envelope(date_from, date_to, metrics, rows, caveats)

    def _kpi_metrics(self, rec):
        revenue = rec.get("revenue_net") or 0.0
        orders = rec.get("order_count") or 0
        gross = rec.get("revenue_gross") or 0.0
        cogs = rec.get("standard_cogs") or 0.0
        return [
            self.ctx.metric("revenue_net", _safe_float(revenue)),
            self.ctx.metric("revenue_gross", _safe_float(gross)),
            self.ctx.metric("order_count", orders, unit="单"),
            self.ctx.metric("ticket_avg", _ratio(revenue, orders)),
            self.ctx.metric("refund_rate", _ratio(rec.get("refund_amount") or 0.0, gross, pct=True), unit="%"),
            self.ctx.metric("gross_margin_standard",
                           _ratio(revenue - cogs, revenue, pct=True), unit="%"),
            self.ctx.metric("platform_fee_ratio", _ratio(rec.get("platform_fee") or 0.0, gross, pct=True), unit="%"),
            self.ctx.metric("platform_subsidy", _safe_float(rec.get("subsidy") or 0.0)),
        ]

    def _kpi_row(self, rec):
        revenue = rec.get("revenue_net") or 0.0
        orders = rec.get("order_count") or 0
        gross = rec.get("revenue_gross") or 0.0
        return {
            "revenue_net": _safe_float(revenue),
            "revenue_gross": _safe_float(gross),
            "order_count": orders,
            "ticket_avg": _ratio(revenue, orders),
            "refund_rate_pct": _ratio(rec.get("refund_amount") or 0.0, gross, pct=True),
            "gross_margin_standard_pct": _ratio(revenue - (rec.get("standard_cogs") or 0.0), revenue, pct=True),
        }

    def kpi_series(self, args):
        metric = args["metric"]
        date_from, date_to = self.ctx.resolve_period(args.get("date_from"), args.get("date_to"))
        granularity = args.get("granularity", "day")
        dimension = args.get("dimension")
        expr = {
            "revenue_net": "SUM(o.net_amount) - SUM(o.refund_amount)",
            "revenue_gross": "SUM(o.gross_amount)",
            "order_count": "COUNT(*)",
            "ticket_avg": "(SUM(o.net_amount) - SUM(o.refund_amount)) / NULLIF(COUNT(*),0)",
            "refund_rate": "SUM(o.refund_amount) / NULLIF(SUM(o.gross_amount),0) * 100.0",
            "standard_cogs": "SUM(i.std_cost)",
        }[metric]
        if granularity == "week":
            bucket = "strftime('%Y-W%W', o.biz_date)"
        else:
            bucket = "o.biz_date"
        dim_col = {"store": "o.store_id", "channel": "o.channel_id"}.get(dimension or "")
        group = bucket + ((", " + dim_col) if dim_col else "")
        sql = ("SELECT {bucket} AS bucket {dim}, {expr} AS value, COUNT(*) AS n FROM fact_order o {join} "
               "WHERE o.status IN {status} AND o.biz_date BETWEEN ? AND ? GROUP BY {group} ORDER BY bucket"
               ).format(bucket=bucket, dim=(", " + dim_col + " AS dimension") if dim_col else "",
                        expr=expr, join=_join_order_items(), status=VALID_STATUS, group=group)
        rows = self.snap.query(sql, (date_from, date_to))
        for row in rows:
            row["value"] = _safe_float(row["value"])
        metrics = [self.ctx.metric(metric, _safe_float(sum(r["value"] or 0 for r in rows)) if granularity else None,
                                   definition="期间合计（按 %s 分桶）" % granularity)]
        caveats = self._caveats(date_from, date_to)
        if metric in ("refund_rate",) and granularity == "week":
            caveats.append("refund_rate 按周分桶时是周内比值；跨周求和没有意义，请直接看每周值。")
        return self.ctx.envelope(date_from, date_to, metrics, rows, caveats,
                                 extra={"granularity": granularity, "dimension": dimension or "none"})

    def compare_periods(self, args):
        cur = self.ctx.resolve_period(args["date_from"], args["date_to"])
        prev = self.ctx.resolve_period(args["compare_from"], args["compare_to"])
        dimension = args.get("dimension", "none")
        # 注意：聚合查询里用裸列名作为别名，sqlite 会把 o.store_id 投影成 store_id
        dim_col = {"store": "store_id", "channel": "channel_id"}.get(dimension, "")

        def agg(period):
            where = "o.biz_date BETWEEN ? AND ?"
            params = period
            if dim_col:
                rows = self.snap.query(kpi_sql(where, dim_col), params)
                return {r[dim_col]: self._kpi_row(r) for r in rows}
            return {"total": self._kpi_row(self.snap.query(kpi_sql(where), params)[0])}

        cur_map, prev_map = agg(cur), agg(prev)
        keys = sorted(set(cur_map) | set(prev_map))
        rows = []
        for key in keys:
            c = cur_map.get(key, {})
            p = prev_map.get(key, {})
            rows.append({
                "dimension": key,
                "revenue_net": c.get("revenue_net"),
                "revenue_net_prev": p.get("revenue_net"),
                "revenue_net_delta": _safe_float((c.get("revenue_net") or 0) - (p.get("revenue_net") or 0)),
                "revenue_net_delta_pct": _ratio((c.get("revenue_net") or 0) - (p.get("revenue_net") or 0),
                                                p.get("revenue_net"), pct=True),
                "order_count": c.get("order_count"),
                "order_count_prev": p.get("order_count"),
                "order_delta_pct": _ratio((c.get("order_count") or 0) - (p.get("order_count") or 0),
                                          p.get("order_count"), pct=True),
                "ticket_avg": c.get("ticket_avg"),
                "ticket_avg_prev": p.get("ticket_avg"),
            })
        metrics = [
            self.ctx.metric("revenue_net", _safe_float(sum((r["revenue_net"] or 0) for r in rows))),
            self.ctx.metric("order_count", sum((r["order_count"] or 0) for r in rows), unit="单"),
        ]
        caveats = [
            "对比期间为 %s~%s vs %s~%s；两个区间长度必须一致，否则变化率无意义。" % (cur[0], cur[1], prev[0], prev[1]),
        ]
        caveats.extend(self._caveats(cur[0], cur[1]))
        return self.ctx.envelope(cur[0], cur[1], metrics, rows, caveats,
                                 extra={"compare_period": {"from": prev[0], "to": prev[1]}})

    def breakdown(self, args):
        dimension = args["dimension"]
        date_from, date_to = self.ctx.resolve_period(args.get("date_from"), args.get("date_to"))
        metric = args.get("metric", "revenue_net")
        limit = min(int(args.get("limit") or 30), MAX_LIMIT)
        if dimension == "category":
            sql = ("SELECT i.category AS dimension, SUM(i.amount) AS revenue_net, SUM(i.qty) AS qty, "
                   "SUM(i.qty*i.cost_standard) AS standard_cogs FROM fact_order_item i "
                   "WHERE i.biz_date BETWEEN ? AND ? GROUP BY i.category "
                   "ORDER BY revenue_net DESC LIMIT ?")
            rows = self.snap.query(sql, (date_from, date_to, limit))
            for row in rows:
                row["gross_margin_standard_pct"] = _ratio(
                    (row.get("revenue_net") or 0) - (row.get("standard_cogs") or 0), row.get("revenue_net"), pct=True)
        elif dimension == "item":
            sql = ("SELECT i.item_id AS dimension, i.item_name AS label, SUM(i.amount) AS revenue_net, "
                   "SUM(i.qty) AS qty, SUM(i.qty*i.cost_standard) AS standard_cogs "
                   "FROM fact_order_item i WHERE i.biz_date BETWEEN ? AND ? "
                   "GROUP BY i.item_id, i.item_name ORDER BY revenue_net DESC LIMIT ?")
            rows = self.snap.query(sql, (date_from, date_to, limit))
            for row in rows:
                row["gross_margin_standard_pct"] = _ratio(
                    (row.get("revenue_net") or 0) - (row.get("standard_cogs") or 0), row.get("revenue_net"), pct=True)
        elif dimension == "hour":
            sql = ("SELECT substr(o.ts,12,2) AS dimension, COALESCE(SUM(o.net_amount),0) AS revenue_net, "
                   "COUNT(*) AS order_count FROM fact_order o WHERE o.status IN %s AND o.biz_date BETWEEN ? AND ? "
                   "GROUP BY dimension ORDER BY dimension" % VALID_STATUS)
            rows = self.snap.query(sql, (date_from, date_to))
        else:
            dim_col = {"store": "store_id", "channel": "channel_id"}[dimension]
            rows = self.snap.query(kpi_sql("o.biz_date BETWEEN ? AND ?", dim_col), (date_from, date_to))
            for row in rows:
                row["dimension"] = row.pop(dim_col)
                row.update(self._kpi_row(row))
        metrics = [self.ctx.metric(metric, _safe_float(sum((r.get("revenue_net") or 0) for r in rows)))]
        caveats = self._caveats(date_from, date_to)
        if dimension in ("store", "channel"):
            caveats.append("汇总数字以 canteen_overview 为准；本表按维度拆分后四舍五入可能有分位差异。")
        return self.ctx.envelope(date_from, date_to, metrics, rows, caveats,
                                 extra={"dimension": dimension})

    def channel_funnel(self, args):
        date_from, date_to = self.ctx.resolve_period(args.get("date_from"), args.get("date_to"))
        params = [date_from, date_to]
        sql = ("SELECT c.store_id, c.channel_id, d.name AS channel_name, "
               "SUM(c.impressions) AS impressions, SUM(c.visits) AS visits, SUM(c.orders) AS orders, "
               "SUM(c.gmv) AS gmv, SUM(c.net_amount) AS net_amount, SUM(c.commission) AS commission, "
               "SUM(c.subsidy) AS subsidy, SUM(c.refunds) AS refunds, "
               "AVG(c.rating) AS rating_avg, SUM(c.review_count) AS review_count, "
               "SUM(c.deal_sold) AS deal_sold, SUM(c.deal_redeemed) AS deal_redeemed "
               "FROM fact_channel_daily c LEFT JOIN dim_channel d ON d.channel_id = c.channel_id "
               "WHERE c.biz_date BETWEEN ? AND ? ")
        if args.get("channel"):
            sql += "AND c.channel_id = ? "
            params.append(args["channel"])
        sql += "GROUP BY c.store_id, c.channel_id, d.name ORDER BY net_amount DESC"
        rows = self.snap.query(sql, tuple(params))
        for row in rows:
            row["cvr_pct"] = _ratio(row.get("orders"), row.get("visits"), pct=True)
            row["deal_redeem_rate_pct"] = _ratio(row.get("deal_redeemed"), row.get("deal_sold"), pct=True)
            row["commission_rate_pct"] = _ratio(row.get("commission"), row.get("gmv"), pct=True)
            if not row.get("visits"):
                row["cvr_pct_note"] = "该渠道无曝光/进店数据（多为线下渠道），转化率不可计算"
        metrics = [
            self.ctx.metric("funnel_cvr", _ratio(sum((r.get("orders") or 0) for r in rows),
                                                 sum((r.get("visits") or 0) for r in rows), pct=True), unit="%"),
            self.ctx.metric("deal_redeem_rate", _ratio(sum((r.get("deal_redeemed") or 0) for r in rows),
                                                       sum((r.get("deal_sold") or 0) for r in rows), pct=True), unit="%"),
        ]
        caveats = self._caveats(date_from, date_to)
        caveats.append("曝光/进店/评分来自平台后台；线下渠道为空属正常，不得用订单数反推。")
        return self.ctx.envelope(date_from, date_to, metrics, rows, caveats,
                                 extra={"channel": args.get("channel") or "all"})

    def cost_supply(self, args):
        date_from, date_to = self.ctx.resolve_period(args.get("date_from"), args.get("date_to"))
        top_n = min(int(args.get("top_n") or 10), 100)
        purchase = self.snap.query(
            "SELECT sku, COUNT(*) AS lines, SUM(qty) AS qty, SUM(amount) AS amount, "
            "SUM(amount)/NULLIF(SUM(qty),0) AS avg_unit_price "
            "FROM fact_purchase WHERE biz_date BETWEEN ? AND ? GROUP BY sku "
            "ORDER BY amount DESC LIMIT ?", (date_from, date_to, top_n))
        # 理论成本 vs 实际采购成本（同期）
        std = self.snap.query(
            "SELECT COALESCE(SUM(i.qty*i.cost_standard),0) AS standard_cogs FROM fact_order_item i "
            "WHERE i.biz_date BETWEEN ? AND ?", (date_from, date_to))[0]["standard_cogs"]
        actual = self.snap.query(
            "SELECT COALESCE(SUM(amount),0) AS purchase_amount FROM fact_purchase WHERE biz_date BETWEEN ? AND ?",
            (date_from, date_to))[0]["purchase_amount"]
        inventory = self.snap.query(
            "SELECT COALESCE(SUM(amount),0) AS inv_amount FROM fact_inventory_snapshot "
            "WHERE biz_date = (SELECT MAX(biz_date) FROM fact_inventory_snapshot WHERE biz_date <= ?)",
            (date_to,))[0]["inv_amount"]
        metrics = [
            self.ctx.metric("cost_variance", _safe_float((actual or 0) - (std or 0)),
                            definition="同期采购金额 - 理论成本（注意：采购并不等于当期消耗，需结合库存变化看）"),
            self.ctx.metric("gross_margin_standard", _ratio(
                (self.ctx.snap.scalar("SELECT COALESCE(SUM(net_amount),0) FROM fact_order WHERE biz_date BETWEEN ? AND ?",
                                      (date_from, date_to)) or 0) - (std or 0),
                self.ctx.snap.scalar("SELECT COALESCE(SUM(net_amount),0) FROM fact_order WHERE biz_date BETWEEN ? AND ?",
                                     (date_from, date_to)), pct=True), unit="%"),
        ]
        rows = [dict(r) for r in purchase]
        caveats = [
            "采购金额与理论成本的差额同时受库存变化与损耗影响；直接解读为“浪费”是错误结论，需看盘点差异。",
            "库存金额取 %s 之前最近一次盘点快照。" % date_to,
        ]
        caveats.extend(self._caveats(date_from, date_to))
        return self.ctx.envelope(date_from, date_to, metrics, rows, caveats,
                                 extra={"standard_cogs": _safe_float(std), "purchase_amount": _safe_float(actual),
                                        "inventory_amount": _safe_float(inventory)})

    def metric_definition(self, args):
        name = args.get("name")
        all_metrics = common.load_json(os.path.join(common.repo_root(), "schema", "metrics.json"))
        items = all_metrics.get("metrics", [])
        if name:
            items = [m for m in items if m["name"] == name]
            if not items:
                raise ToolError("未知口径：%s" % name, code="canteen/metric-not-found")
        return {
            "metric_dict_version": all_metrics.get("version"),
            "status": all_metrics.get("status"),
            "time_defaults": all_metrics.get("time_defaults"),
            "metrics": items,
        }

    def data_health(self, args):
        recon = [dict(r) for r in self.snap.query(
            "SELECT check_name, left_value, right_value, delta_pct, passed, detail FROM meta_recon ORDER BY recon_id")]
        runs = [dict(r) for r in self.snap.query(
            "SELECT run_id, source, status, files, rows, errors FROM meta_etl_run")]
        counts = {}
        for table in ("fact_order", "fact_order_item", "fact_channel_daily", "fact_purchase",
                      "fact_inventory_snapshot", "fact_expense_reimburse", "fact_competitor_snapshot"):
            counts[table] = self.snap.scalar("SELECT COUNT(*) FROM %s" % table)
        return {
            "scope": self.snap.scope,
            "stores": self.snap.stores,
            "built_at": self.snap.meta.get("built_at"),
            "schema_version": self.snap.meta.get("schema_version"),
            "partial": self.snap.meta.get("partial") == "true",
            "date_range": self.ctx.bounds,
            "row_counts": counts,
            "sources": runs,
            "recon": [{**r, "passed": bool(r["passed"])} for r in recon],
            "recon_failed": [r["check_name"] for r in recon if not r["passed"]],
        }

    def query_sql(self, args):
        sql = (args.get("sql") or "").strip().rstrip(";")
        if not SELECT_PATTERN.match(sql):
            raise ToolError("只允许单条 SELECT/WITH 查询", code="canteen/sql-not-select")
        if ";" in sql:
            raise ToolError("不允许多条语句", code="canteen/sql-multi")
        if PII_PATTERN.search(sql):
            raise ToolError("查询涉及个人敏感字段，已拒绝（本库不保存手机号/姓名/地址）", code="canteen/sql-pii")
        limit = min(int(args.get("limit") or 100), MAX_LIMIT)
        wrapped = "SELECT * FROM (%s) LIMIT %d" % (sql, limit)
        rows = self.snap.query(wrapped)
        return {
            "scope": self.snap.scope,
            "limit": limit,
            "row_count": len(rows),
            "columns": list(rows[0].keys()) if rows else [],
            "rows": rows,
            "caveat": "这是探索性查询结果，未附口径说明；对外引用前请用结构化工具或 canteen_metric_definition 核对。",
        }

    def export(self, args):
        import csv
        kind = args["kind"]
        date_from, date_to = self.ctx.resolve_period(args.get("date_from"), args.get("date_to"))
        out_dir = os.path.abspath(args.get("out_dir") or os.path.join(os.getcwd(), "exports"))
        os.makedirs(out_dir, exist_ok=True)
        if kind == "kpi_by_store_channel":
            rows = self.snap.query(
                "SELECT o.store_id, o.channel_id, COUNT(*) AS order_count, "
                "SUM(o.net_amount) AS revenue_net, SUM(o.gross_amount) AS revenue_gross, "
                "SUM(o.refund_amount) AS refund_amount, SUM(o.platform_fee) AS platform_fee "
                "FROM fact_order o WHERE o.status IN %s AND o.biz_date BETWEEN ? AND ? "
                "GROUP BY o.store_id, o.channel_id ORDER BY o.store_id, revenue_net DESC" % VALID_STATUS,
                (date_from, date_to))
        elif kind == "channel_funnel":
            rows = [r for r in self.snap.query(
                "SELECT store_id, channel_id, SUM(impressions) AS impressions, SUM(visits) AS visits, "
                "SUM(orders) AS orders, SUM(gmv) AS gmv, SUM(net_amount) AS net_amount, "
                "SUM(commission) AS commission, AVG(rating) AS rating "
                "FROM fact_channel_daily WHERE biz_date BETWEEN ? AND ? GROUP BY store_id, channel_id",
                (date_from, date_to))]
        else:
            rows = [dict(r) for r in self.snap.query(
                "SELECT store_id, sku, SUM(qty) AS qty, SUM(amount) AS amount FROM fact_purchase "
                "WHERE biz_date BETWEEN ? AND ? GROUP BY store_id, sku ORDER BY amount DESC",
                (date_from, date_to))]
        if not rows:
            raise ToolError("期间没有可导出的数据", code="canteen/no-rows")
        path = os.path.join(out_dir, "canteen-%s-%s_%s.csv" % (kind, date_from, date_to))
        with open(path, "w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            for row in rows:
                writer.writerow(row)
        return {"ok": True, "path": path, "rows": len(rows), "period": {"from": date_from, "to": date_to},
                "note": "CSV 为 UTF-8 BOM，Excel 可直接打开；需要 xlsx 报表请交给 Office 工具。"}

    def tracker_validate(self, args):
        path = os.path.abspath(args["path"])
        if not os.path.exists(path):
            raise ToolError("文件不存在：%s" % path, code="canteen/file-not-found")
        doc = common.load_json(path)
        schema = common.load_json(os.path.join(common.repo_root(), "schema", "trackers.schema.json"))
        problems = []
        for key in schema["required"]:
            if key not in doc:
                problems.append("missing:%s" % key)
        focus_enum = schema["properties"]["focus"]["items"]["enum"]
        for item in doc.get("focus", []):
            if item not in focus_enum:
                problems.append("focus-not-allowed:%s（允许：%s）" % (item, ",".join(focus_enum)))
        if doc.get("cadence") and not re.match(r"^FREQ=(DAILY|WEEKLY|MONTHLY)[A-Z0-9;=]*$", doc["cadence"]):
            problems.append("cadence-invalid: 需形如 FREQ=DAILY;BYHOUR=9;BYMINUTE=0")
        for idx, store in enumerate(doc.get("stores", [])):
            if not store.get("name"):
                problems.append("stores[%d].name 必填" % idx)
            for platform, url in (store.get("urls") or {}).items():
                if not str(url).startswith("https://"):
                    problems.append("stores[%d].urls.%s 必须是 https 链接" % (idx, platform))
        if "feishu_group" not in (doc.get("delivery") or {}):
            problems.append("delivery.feishu_group 必填（否则报告没人收）")
        return {"ok": not problems, "path": path, "problems": problems,
                "normalized": {
                    "id": doc.get("id"), "brand": doc.get("brand"), "focus": doc.get("focus"),
                    "cadence": doc.get("cadence"),
                }}

    # ---------- 辅助 ----------
    def _caveats(self, date_from, date_to):
        caveats = []
        if self.ctx.snap.meta.get("partial") == "true":
            caveats.append("本次快照标记为 partial：存在缺源或抓取失败，具体见 canteen_data_health。")
        lo, hi = self.ctx.bounds
        if lo and date_from < lo:
            caveats.append("查询起点 %s 早于数据起点 %s，起点前的数据不存在（不是 0）。" % (date_from, lo))
        if hi and date_to > hi:
            caveats.append("查询终点 %s 晚于数据终点 %s，终点后数据尚未入库。" % (date_to, hi))
        return caveats


def _schema(properties, required=None):
    return {"type": "object", "properties": properties,
            "required": required or [], "additionalProperties": False}


# ---------------------------- JSON-RPC / MCP ----------------------------

def _text_result(payload, is_error=False):
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2, default=str)}],
        "isError": bool(is_error),
    }


def handle(rpc, tools, server_info):
    method = rpc.get("method")
    req_id = rpc.get("id")
    params = rpc.get("params") or {}

    if method == "initialize":
        client_version = params.get("protocolVersion") or "2024-11-05"
        return {
            "jsonrpc": "2.0", "id": req_id,
            "result": {
                "protocolVersion": client_version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": server_info,
            },
        }
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id,
                "result": {"tools": [{"name": name, "description": spec["description"],
                                      "inputSchema": spec["inputSchema"]}
                                     for name, spec in tools.registry.items()]}}
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        spec = tools.registry.get(name)
        if spec is None:
            return {"jsonrpc": "2.0", "id": req_id,
                    "error": {"code": -32602, "message": "unknown tool: %s" % name}}
        try:
            result = spec["handler"](arguments)
            return {"jsonrpc": "2.0", "id": req_id, "result": _text_result(result)}
        except ToolError as exc:
            return {"jsonrpc": "2.0", "id": req_id,
                    "result": _text_result({"error": exc.code, "message": str(exc)}, is_error=True)}
        except Exception as exc:  # noqa: BLE001
            return {"jsonrpc": "2.0", "id": req_id,
                    "result": _text_result({"error": "canteen/internal", "message": str(exc)}, is_error=True)}
    if method in ("resources/list", "prompts/list"):
        return {"jsonrpc": "2.0", "id": req_id, "result": {"resources": []} if "resources" in method else {"prompts": []}}
    if req_id is None:
        return None
    return {"jsonrpc": "2.0", "id": req_id,
            "error": {"code": -32601, "message": "method not found: %s" % method}}


def serve(snapshot_path):
    snap = Snapshot(snapshot_path)
    metrics_doc = common.load_json(os.path.join(common.repo_root(), "schema", "metrics.json"))
    metrics = {m["name"]: m for m in metrics_doc.get("metrics", [])}
    ctx = Context(snap, metrics)
    tools = Tools(ctx)
    server_info = {"name": SERVER_NAME, "version": SERVER_VERSION}

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            rpc = json.loads(line)
        except Exception:  # noqa: BLE001
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": None,
                                         "error": {"code": -32700, "message": "parse error"}}) + "\n")
            sys.stdout.flush()
            continue
        response = handle(rpc, tools, server_info)
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="canteen-data-mcp")
    parser.add_argument("--snapshot", help="快照文件路径（优先级最高）")
    parser.add_argument("--snapshot-dir", help="快照根目录，内含 <scope>/latest.sqlite")
    parser.add_argument("--scope", help="数据范围，默认 all（也用于校验快照 scope 是否匹配）")
    parser.add_argument("--self-test", action="store_true", help="打印快照概览后退出（不进入 stdio 服务）")
    args = parser.parse_args(argv)
    if args.scope:
        os.environ.setdefault("CANTEEN_SCOPE", args.scope)
    path = resolve_snapshot(args.snapshot, args.snapshot_dir, args.scope)
    if args.self_test:
        snap = Snapshot(path)
        metrics_doc = common.load_json(os.path.join(common.repo_root(), "schema", "metrics.json"))
        ctx = Context(snap, {m["name"]: m for m in metrics_doc.get("metrics", [])})
        tools = Tools(ctx)
        print(json.dumps({
            "snapshot": path,
            "scope": snap.scope,
            "stores": snap.stores,
            "tools": sorted(tools.registry),
            "health": tools.data_health({}),
        }, ensure_ascii=False, indent=2, default=str))
        return 0
    return serve(path)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ToolError as exc:
        sys.stderr.write("canteen-data-mcp: %s: %s\n" % (exc.code, exc))
        sys.exit(1)
