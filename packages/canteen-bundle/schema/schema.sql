-- canteen schema v1
-- 经营星型模型 + 财务复式凭证库。全部只读打开（finance 写入走受控连接）。
-- 金额单位：元（REAL 足够；如需分位精确，M1 起改 INTEGER 分并升 schema_version）。

PRAGMA journal_mode = DELETE;
PRAGMA foreign_keys = ON;

-- ---------- 维度 ----------
CREATE TABLE IF NOT EXISTS dim_store (
  store_id     TEXT PRIMARY KEY,
  name         TEXT NOT NULL,
  city         TEXT,
  region       TEXT,
  business_type TEXT,
  open_date    TEXT,
  seats        INTEGER,
  close_time   TEXT,             -- HH:MM，看板触发时间用
  target_daily REAL              -- 日目标营业额（可选）
);

CREATE TABLE IF NOT EXISTS dim_channel (
  channel_id TEXT PRIMARY KEY,   -- dine_in / takeaway_self / mt_waimai / tb_shangou / dy_groupbuy / elm / other
  name       TEXT NOT NULL,
  platform   TEXT,               -- pos / meituan / taobao / douyin / other
  kind       TEXT                -- onsite / delivery / groupbuy
);

CREATE TABLE IF NOT EXISTS dim_item (
  item_id    TEXT PRIMARY KEY,
  name       TEXT NOT NULL,
  category   TEXT,
  spec       TEXT,
  list_price REAL,
  status     TEXT DEFAULT 'on'
);

CREATE TABLE IF NOT EXISTS dim_member (
  member_id_hash TEXT PRIMARY KEY,
  level          TEXT,
  join_date      TEXT,
  store_id       TEXT
);

CREATE TABLE IF NOT EXISTS dim_supplier (
  vendor_id TEXT PRIMARY KEY,
  name      TEXT,
  category  TEXT
);

CREATE TABLE IF NOT EXISTS dim_competitor (
  competitor_id TEXT PRIMARY KEY,
  name          TEXT NOT NULL,
  brand         TEXT,
  category      TEXT,
  store_id      TEXT,            -- 我方对标门店（可为空）
  distance_m    INTEGER
);

-- ---------- 事实：经营 ----------
CREATE TABLE IF NOT EXISTS fact_order (
  order_id      TEXT PRIMARY KEY,
  store_id      TEXT NOT NULL,
  channel_id    TEXT NOT NULL,
  biz_date      TEXT NOT NULL,   -- YYYY-MM-DD 营业日
  ts            TEXT,
  status        TEXT DEFAULT 'paid',
  gross_amount  REAL,
  discount      REAL,
  net_amount    REAL NOT NULL,   -- amount
  refund_amount REAL DEFAULT 0,
  platform_fee  REAL DEFAULT 0,
  subsidy       REAL DEFAULT 0,
  delivery_fee  REAL DEFAULT 0,
  member_id_hash TEXT,
  invoice_no    TEXT,
  source_run    TEXT NOT NULL,
  ingested_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_order_store_date ON fact_order(store_id, biz_date);
CREATE INDEX IF NOT EXISTS ix_order_channel_date ON fact_order(channel_id, biz_date);

CREATE TABLE IF NOT EXISTS fact_order_item (
  order_id   TEXT NOT NULL,
  line_no    INTEGER NOT NULL,
  store_id   TEXT NOT NULL,
  biz_date   TEXT NOT NULL,
  item_id    TEXT NOT NULL,
  item_name  TEXT,
  category   TEXT,
  qty        REAL NOT NULL,
  unit_price REAL,
  amount     REAL NOT NULL,
  cost_standard REAL,
  source_run TEXT NOT NULL,
  PRIMARY KEY (order_id, line_no)
);
CREATE INDEX IF NOT EXISTS ix_item_date ON fact_order_item(biz_date, item_id);

CREATE TABLE IF NOT EXISTS fact_channel_daily (
  store_id     TEXT NOT NULL,
  channel_id   TEXT NOT NULL,
  biz_date     TEXT NOT NULL,
  impressions  REAL,
  visits       REAL,
  orders       REAL,
  gmv          REAL,
  net_amount   REAL,
  commission   REAL,
  subsidy      REAL,
  refunds      REAL,
  rating       REAL,
  review_count REAL,
  deal_sold    REAL,
  deal_redeemed REAL,
  source_run   TEXT NOT NULL,
  PRIMARY KEY (store_id, channel_id, biz_date)
);

CREATE TABLE IF NOT EXISTS fact_platform_promo (
  store_id   TEXT NOT NULL,
  channel_id TEXT NOT NULL,
  biz_date   TEXT NOT NULL,
  campaign   TEXT NOT NULL,
  spend      REAL,
  subsidy    REAL,
  redemptions REAL,
  source_run TEXT NOT NULL,
  PRIMARY KEY (store_id, channel_id, biz_date, campaign)
);

CREATE TABLE IF NOT EXISTS fact_review (
  store_id   TEXT NOT NULL,
  channel_id TEXT NOT NULL,
  biz_date   TEXT NOT NULL,
  rating     REAL,
  tags       TEXT,
  text       TEXT,
  source_run TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fact_member_visit (
  store_id       TEXT NOT NULL,
  biz_date       TEXT NOT NULL,
  member_id_hash TEXT NOT NULL,
  visits         INTEGER,
  spend          REAL,
  source_run     TEXT NOT NULL,
  PRIMARY KEY (store_id, biz_date, member_id_hash)
);

-- ---------- 事实：供应链 / 成本 ----------
CREATE TABLE IF NOT EXISTS fact_purchase (
  po_id      TEXT NOT NULL,
  line_no    INTEGER NOT NULL,
  store_id   TEXT NOT NULL,
  biz_date   TEXT NOT NULL,
  vendor_id  TEXT,
  sku        TEXT NOT NULL,
  qty        REAL NOT NULL,
  unit       TEXT,
  unit_price REAL,
  amount     REAL NOT NULL,
  tax_amount REAL,
  invoice_no TEXT,
  source_run TEXT NOT NULL,
  PRIMARY KEY (po_id, line_no)
);
CREATE INDEX IF NOT EXISTS ix_purchase_sku_date ON fact_purchase(sku, biz_date);

CREATE TABLE IF NOT EXISTS fact_inventory_snapshot (
  store_id   TEXT NOT NULL,
  biz_date   TEXT NOT NULL,
  sku        TEXT NOT NULL,
  qty        REAL NOT NULL,
  unit_cost  REAL,
  amount     REAL,
  source_run TEXT NOT NULL,
  PRIMARY KEY (store_id, biz_date, sku)
);

CREATE TABLE IF NOT EXISTS fact_cost_standard (
  item_id        TEXT NOT NULL,
  version        TEXT NOT NULL,
  sku            TEXT NOT NULL,
  qty            REAL NOT NULL,
  unit_cost      REAL NOT NULL,
  effective_from TEXT,
  source_run     TEXT NOT NULL,
  PRIMARY KEY (item_id, version, sku)
);

CREATE TABLE IF NOT EXISTS fact_quote (
  vendor_id  TEXT NOT NULL,
  sku        TEXT NOT NULL,
  quote_date TEXT NOT NULL,
  price      REAL NOT NULL,
  moq        REAL,
  source_run TEXT NOT NULL,
  PRIMARY KEY (vendor_id, sku, quote_date)
);

-- ---------- 事实：竞品 ----------
CREATE TABLE IF NOT EXISTS fact_competitor_snapshot (
  competitor_id TEXT NOT NULL,
  platform      TEXT NOT NULL,   -- dianping / meituan / douyin / other
  snap_ts       TEXT NOT NULL,
  rating        REAL,
  review_count  INTEGER,
  price_band    TEXT,
  deal_price    REAL,
  deal_sales    INTEGER,
  rank          INTEGER,
  tags          TEXT,
  hours         TEXT,
  source        TEXT NOT NULL,   -- official_page / third_party / manual_screenshot
  evidence_url  TEXT,
  raw_json      TEXT,
  PRIMARY KEY (competitor_id, platform, snap_ts)
);

-- ---------- 事实：报销（飞书多维表格） ----------
CREATE TABLE IF NOT EXISTS fact_expense_reimburse (
  record_id       TEXT PRIMARY KEY,
  applicant       TEXT,
  department      TEXT,
  store_name      TEXT,
  store_id        TEXT,
  expense_type    TEXT NOT NULL,
  amount_gross    REAL NOT NULL,
  tax_amount      REAL,
  invoice_no      TEXT,
  occurred_on     TEXT NOT NULL,
  approved_on     TEXT,
  paid_on         TEXT,
  approval_status TEXT NOT NULL,
  pay_status      TEXT NOT NULL,
  pay_method      TEXT,
  counterparty    TEXT,
  memo            TEXT,
  attachment_url  TEXT,
  source_run      TEXT NOT NULL,
  fetched_at      TEXT NOT NULL
);

-- ---------- 元数据 ----------
CREATE TABLE IF NOT EXISTS meta_metric (
  name           TEXT PRIMARY KEY,
  definition     TEXT NOT NULL,
  formula        TEXT,
  unit           TEXT,
  owner          TEXT,
  version        TEXT,
  effective_from TEXT
);

CREATE TABLE IF NOT EXISTS meta_etl_run (
  run_id     TEXT PRIMARY KEY,
  source     TEXT,
  started_at TEXT,
  finished_at TEXT,
  files      INTEGER,
  rows       INTEGER,
  rejects    INTEGER,
  status     TEXT,
  errors     TEXT
);

CREATE TABLE IF NOT EXISTS meta_recon (
  recon_id   INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id     TEXT,
  check_name TEXT NOT NULL,
  left_value REAL,
  right_value REAL,
  delta_pct  REAL,
  passed     INTEGER NOT NULL,
  detail     TEXT
);

CREATE TABLE IF NOT EXISTS meta_snapshot (
  key   TEXT PRIMARY KEY,
  value TEXT
);

-- ---------- 财务：科目 / 期间 / 凭证 ----------
CREATE TABLE IF NOT EXISTS fin_account (
  code           TEXT PRIMARY KEY,
  name           TEXT NOT NULL,
  type           TEXT NOT NULL,   -- asset / liability / equity / revenue / expense / cogs
  parent_code    TEXT,
  statement_line TEXT,            -- 映射到报表明细行
  normal_side    TEXT,            -- debit / credit
  is_pnl         INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fin_period (
  period     TEXT PRIMARY KEY,    -- YYYY-MM
  status     TEXT NOT NULL,       -- open / draft / closed / locked
  opened_at  TEXT,
  closed_at  TEXT,
  locked_at  TEXT,
  closed_by  TEXT,
  report_checksum TEXT
);

CREATE TABLE IF NOT EXISTS fin_journal (
  entry_id      TEXT PRIMARY KEY,
  period        TEXT NOT NULL,
  entry_date    TEXT NOT NULL,
  source_type   TEXT NOT NULL,    -- pos_sales / pos_cogs / reimburse / manual / depreciation / accrual / adjustment
  source_id     TEXT,
  memo          TEXT,
  status        TEXT NOT NULL,    -- draft / posted / reversed
  is_adjustment INTEGER DEFAULT 0,
  reversal_of   TEXT,
  created_by    TEXT,
  created_at    TEXT,
  approved_by   TEXT,
  approved_at   TEXT,
  posted_at     TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_journal_source
  ON fin_journal(source_type, source_id) WHERE is_adjustment = 0;
CREATE INDEX IF NOT EXISTS ix_journal_period ON fin_journal(period, entry_date);

CREATE TABLE IF NOT EXISTS fin_journal_line (
  entry_id     TEXT NOT NULL,
  line_no      INTEGER NOT NULL,
  account_code TEXT NOT NULL,
  debit        REAL NOT NULL DEFAULT 0,
  credit       REAL NOT NULL DEFAULT 0,
  store_id     TEXT,
  dimension_json TEXT,
  ref          TEXT,
  PRIMARY KEY (entry_id, line_no),
  FOREIGN KEY (entry_id) REFERENCES fin_journal(entry_id),
  FOREIGN KEY (account_code) REFERENCES fin_account(code)
);
CREATE INDEX IF NOT EXISTS ix_line_account ON fin_journal_line(account_code);

CREATE TABLE IF NOT EXISTS fin_mapping (
  mapping_id     TEXT PRIMARY KEY,
  source_type    TEXT NOT NULL,
  match_field    TEXT,
  match_pattern  TEXT,
  account_code   TEXT NOT NULL,
  cost_center_rule TEXT,
  confidence     REAL DEFAULT 1.0,
  effective_from TEXT,
  effective_to   TEXT,
  note           TEXT
);

CREATE TABLE IF NOT EXISTS fin_exception (
  exception_id TEXT PRIMARY KEY,
  period       TEXT,
  source_type  TEXT,
  source_id    TEXT,
  reason       TEXT NOT NULL,
  payload_json TEXT,
  status       TEXT NOT NULL DEFAULT 'open',   -- open / resolved / accepted
  resolved_by  TEXT,
  resolved_at  TEXT,
  resolution   TEXT
);

CREATE TABLE IF NOT EXISTS fin_manual_entry (
  manual_id     TEXT PRIMARY KEY,
  period        TEXT NOT NULL,
  entry_date    TEXT NOT NULL,
  account_code  TEXT NOT NULL,
  amount        REAL NOT NULL,
  tax_amount    REAL,
  store_id      TEXT,
  counterparty  TEXT,
  invoice_no    TEXT,
  pay_method    TEXT,
  memo          TEXT,
  attachment    TEXT,
  status        TEXT NOT NULL DEFAULT 'draft', -- draft / confirmed / posted / void
  confirmation_code_hash TEXT,
  created_by    TEXT,
  created_at    TEXT,
  posted_entry_id TEXT
);

CREATE TABLE IF NOT EXISTS fin_report_snapshot (
  period      TEXT NOT NULL,
  report_type TEXT NOT NULL,     -- pnl / store_pnl / expense_detail / revenue_mix / exceptions
  generated_at TEXT NOT NULL,
  status      TEXT NOT NULL,     -- draft / final
  path        TEXT,
  checksum    TEXT,
  PRIMARY KEY (period, report_type)
);

CREATE TABLE IF NOT EXISTS fin_audit (
  audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts       TEXT NOT NULL,
  actor    TEXT,
  action   TEXT NOT NULL,
  object   TEXT,
  detail_json TEXT,
  code_hash TEXT
);
