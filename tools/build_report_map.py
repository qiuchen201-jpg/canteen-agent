#!/usr/bin/env python3
"""从「财务系统导出报表」sheet 生成可执行的报表行项映射（report-map.json）。

为什么用脚本生成：134 行、三层缩进、大量合计公式，手抄必然出错；而且以后他们改了模板，
重跑一次就能 diff 出变化。

用法（需要 DSH 内置 Python，因为要 openpyxl；若已有 structure.json 也可直接读）：
  python3 tools/build_report_map.py \
     --workbook "/path/单店报告-示例门店9月.xlsx" \
     --out schema/finance/report-map.json

产出结构见文件头注释；核心字段：
  rows[].row        财务系统导出报表的行号（稳定键）
  rows[].label      原始中文标签
  rows[].level      0=大类 1=小类 2=明细
  rows[].formula    原表公式（M 列，即 9 月）
  rows[].data_source 我们生成这张表时的数据来源
  rows[].ours        我们应当如何计算（表达式或来源说明）
"""
import argparse
import json
import os
import re
import sys

try:
    import openpyxl
except ImportError:
    sys.exit("需要 openpyxl：请用 DSH 内置 Python 运行（load_workspace_dependencies 给出的 python）")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

SHEET = "财务系统导出报表"
MONTH_COLS = {"1": "E", "2": "F", "3": "G", "4": "H", "5": "I", "6": "J",
              "7": "K", "8": "L", "9": "M", "10": "N", "11": "O", "12": "P", "ytd": "Q"}

CN_SECTION = re.compile(r"^[一二三四五六七八九十]+、")
TOTAL_HINT = re.compile(r"(合计|毛利|利润|净额|总额|实收)")

# 每行的数据来源（我们的月结从哪拿数）。na=纯计算行；derived=由上下行公式推导
DATA_SOURCE = {
    4: "header", 5: "pos_onsite", 6: "pos_onsite", 7: "pos_onsite",
    8: "pos_delivery", 9: "platform_bill", 10: "platform_bill",
    11: "derived", 12: "derived", 13: "derived",
    14: "derived", 15: "inventory_issue", 18: "inventory_issue", 19: "inventory_issue",
    20: "inventory_issue", 21: "inventory_issue", 22: "inventory_issue", 23: "inventory_issue",
    24: "inventory_issue", 25: "derived", 26: "manual", 27: "derived", 28: "derived",
    29: "derived", 30: "payroll", 31: "payroll", 32: "payroll",
    33: "social_insurance", 36: "housing_fund", 39: "manual", 43: "reimburse",
    47: "reimburse", 54: "derived", 55: "reimburse", 56: "utility_bill", 57: "utility_bill",
    58: "utility_bill", 59: "reimburse", 60: "reimburse", 61: "reimburse",
    62: "manual", 63: "reimburse", 71: "reimburse", 82: "reimburse", 83: "reimburse",
    84: "reimburse", 85: "reimburse", 86: "reimburse", 87: "reimburse", 88: "reimburse",
    89: "reimburse", 93: "reimburse", 97: "reimburse", 98: "reimburse", 99: "reimburse",
    100: "derived", 101: "manual", 104: "manual", 105: "fixed_param", 106: "fixed_param",
    107: "fixed_param", 108: "manual", 109: "manual", 110: "manual",
    111: "manual", 112: "manual", 113: "manual", 114: "manual",
    115: "derived", 116: "derived", 117: "bank_fee", 118: "platform_bill",
    119: "platform_bill", 120: "platform_bill", 121: "platform_bill", 122: "manual",
    123: "derived", 124: "manual", 125: "manual", 126: "manual", 127: "manual", 128: "manual",
    129: "manual", 132: "derived", 133: "manual", 134: "derived",
}

# 我们这边的处理方式（M6 落地时照此实现）
OURS = {
    5: "POS 堂食实收（含自提，按打烊日归属）",
    6: "POS 堂食应收（原价）",
    7: "6−5，自动得出，不单独采集",
    8: "POS 外卖实收 = 平台结算到账额",
    9: "平台账单应收（团购/外卖原价口径）",
    10: "9−8，含平台佣金、配送费、商家补贴",
    15: "出库成本-干货调料（盘点调整后）",
    18: "出库成本-酒水饮料", 19: "出库成本-蔬果", 20: "出库成本-禽肉蛋",
    21: "出库成本-米面粉", 22: "出库成本-饮品原料", 23: "出库成本-冻品",
    24: "出库成本-周边商品（玩偶等零售）",
    101: "手工入账：房租（保底+提成）",
    104: "手工入账：物业费",
    110: "手工入账：税费（如需自动计算另议）",
    111: "资产，不进损益：押金/备用金须单列，不得计入固定费用",
    117: "银行流水/对账单",
    118: "支付渠道手续费（微信/支付宝/刷卡）",
    119: "团购平台手续费", 120: "外卖平台扣费（佣金之外的部分）", 121: "抖音平台手续费",
}

# 2026-12-01 与业务方确认的三个口径决定
DECISIONS = {
    "decided_at": "2026-12-01",
    "decided_by": ["老板", "项目负责人"],
    "items": [
        {
            "id": "delivery_gross",
            "question": "外卖应收 1xx,xxx（示意） 是平台流水还是顾客实付？",
            "answer": "平台流水（含平台补贴/配送费口径）",
            "effect": "外卖实收 = 平台结算到账；折扣 = 流水 − 到账，含佣金+配送+商家补贴；"
                      "9 月折扣率 39.8% 是综合 take rate，渠道 ROI 一律用此口径",
        },
        {
            "id": "deposits_out_of_pnl",
            "question": "押金/备用金（40–43 行）要不要移出损益？",
            "answer": "移出损益，按资产处理",
            "effect": "固定费用合计改为 101 + SUM(104:110)，剔除 111–114；"
                      "押金变动单独做「押金与备用金」区块，只进现金流不进利润；"
                      "有押金发生的月份，我们的净利润会比财务系统原表高（差额=押金净增加额）",
        },
        {
            "id": "rent_commission_manual",
            "question": "提成租金（32.2）要不要自动化？",
            "answer": "不做自动化，继续人工录入",
            "effect": "比例与计算基数会灵活变化；录入表保留 32.1 保底 + 32.2 提成两行人工填，"
                      "生成报表时父行 32、店铺租金 = 两者相加，不做反推",
        },
        {
            "id": "june_half_month",
            "question": "6 月是整月吗？",
            "answer": "算半个月（开业半月）",
            "effect": "6 月标记为 partial_month；环比与趋势曲线必须标注；"
                      "月均与坪效/人效按开业后天数折算，不得直接与整月比较",
        },
    ],
}

# 已发现的模板问题（回放对齐时需要注意，不要照抄错误）
KNOWN_ISSUES = [
    {
        "id": "dup-tax",
        "rows": [100, 110, 64],
        "severity": "medium",
        "summary": "税费 75 在固定费用合计（含 M110）与报表“其他-税费”行（同样取 M110）重复展示",
        "effect": "净利润不受影响（直接取 M134），但“表内各显示行相加 ≠ 净利润”，对账时会多 75",
        "suggestion": "生成报表时对显示行做不重复标记，或把税费从固定费用合计中拆出单列",
        "status": "open",
    },
    {
        "id": "deposit-as-expense",
        "rows": [100, 111, 112, 113, 114],
        "severity": "high",
        "summary": "押金/备用金被并入“固定费用合计”（SUM(M104:M114)），但押金是资产",
        "effect": "一旦发生（新店押金、退租冲抵），会直接压低门店营运利润与净利率",
        "suggestion": "押金与备用金移出损益，仅在现金流视图展示；本期为 0，属于潜在错误",
        "status": "fixed_in_our_variant",
    },
    {
        "id": "deposit-row-map",
        "rows": [69, 68, 114, 115],
        "severity": "low",
        "summary": "数据明细“其他押金”与“门店备用金”都映射到 M114，应为 M115",
        "effect": "两者一旦同时有值会互相覆盖/重复",
        "suggestion": "修正映射为 M115（其他押金）",
        "status": "fixed_in_our_variant",
    },
    {
        "id": "dup-numbering",
        "rows": [132, 133, 134],
        "severity": "low",
        "summary": "“十一、门店经营利润”“十一、企业所得税”编号重复，实为十一/十二/十三",
        "effect": "人工阅读易混；程序化生成时必须用稳定行号而非中文序号",
        "suggestion": "我们生成时只用 row/slug 作键，显示序号由程序统一编号",
        "status": "fixed_in_our_variant",
    },
    {
        "id": "platform-fee-in-two-places",
        "rows": [10, 118, 119, 120, 121],
        "severity": "medium",
        "summary": "平台扣费同时出现在“外卖折扣”（净额法收入抵减）与“财务费用-平台扣费”",
        "effect": "口径可用但不直观，做渠道毛利分析时容易重复扣减",
        "suggestion": "固定一份说明：哪些扣费进折扣、哪些进财务费用；渠道 ROI 只用折扣口径",
        "status": "documented",
    },
]


def level_of(label, prev_level):
    """层级判断基于模板实际排版（不是缩进宽度）：
    0 = 「一、销售收入」这类大类；1 = 「1、干货调料」「（1）银行手续费」「人工成本合计」；
    2 = 「1.1 厨房干料」「13.1 美团商户通」这类三级明细。"""
    stripped = label.lstrip()
    if CN_SECTION.match(stripped):
        return 0
    if re.match(r"^\d+\.\d+", stripped):
        return 2
    if re.match(r"^\d+\.[\s　]", stripped):
        return 1
    if re.match(r"^\d+、", stripped):
        return 1
    if re.match(r"^（\d+）", stripped):
        return 1
    if stripped.endswith("合计"):
        return 1
    return min(prev_level + 1, 2)


def kind_of(label, formula):
    stripped = label.lstrip()
    if CN_SECTION.match(stripped):
        return "section"
    if TOTAL_HINT.search(stripped):
        return "total"
    if isinstance(formula, str) and (formula.startswith("=SUM(") or "SUM(" in formula):
        return "subtotal"
    return "detail"


def build(workbook_path):
    wb = openpyxl.load_workbook(workbook_path, data_only=False)
    wbv = openpyxl.load_workbook(workbook_path, data_only=True)
    ws, wsv = wb[SHEET], wbv[SHEET]

    rows = []
    prev_level = 0
    for r in range(1, ws.max_row + 1):
        label_cell = ws.cell(row=r, column=1)
        label = label_cell.value
        if not isinstance(label, str) or not label.strip():
            continue
        if r == 1:
            continue  # 标题行
        label = label.replace("\n", "")
        level = level_of(label, prev_level)
        prev_level = level
        formula = ws.cell(row=r, column=13).value
        cached = wsv.cell(row=r, column=13).value
        rows.append({
            "row": r,
            "slug": "mg.%d" % r,
            "label": label.strip(),
            "raw_label": label,
            "level": level,
            "kind": kind_of(label, formula),
            "formula_m": formula if isinstance(formula, str) else None,
            "sep_value": cached if cached not in (None, "") else None,
            "data_source": DATA_SOURCE.get(r, "manual"),
            "ours": OURS.get(r, ""),
            "bold": bool(label_cell.font and label_cell.font.bold),
        })
    # 押金/备用金按决策移出损益：标记 in_pnl=false，并归入独立区块
    for row in rows:
        if 111 <= row["row"] <= 114:
            row["in_pnl"] = False
            row["block"] = "asset.deposits"
            row["ours"] = "资产：押金/备用金只做现金流，不进损益（已决策）"

    # 三级明细未单列来源时，继承最近的上级来源（例如 13.1 美团商户通 继承 13、广告和业务宣传费）
    inherited = "manual"
    for row in rows:
        if row["level"] <= 1 and row["data_source"] != "manual":
            inherited = row["data_source"]
        elif row["level"] <= 1:
            inherited = row["data_source"]
        elif row["level"] == 2 and row["data_source"] == "manual" and inherited != "manual":
            row["data_source"] = inherited
            row["inherited_from_parent"] = True
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(prog="build_report_map")
    parser.add_argument("--workbook", required=True)
    parser.add_argument("--out", default=os.path.join(ROOT, "schema", "finance", "report-map.json"))
    parser.add_argument("--month", default="9", help="用哪个月做样例校验（默认 9）")
    parser.add_argument("--store", default="示例门店（示例门店）")
    parser.add_argument("--opened", default="2026-06", help="开业月；早于该月的数据按 0 处理")
    args = parser.parse_args(argv)

    rows = build(args.workbook)
    doc = {
        "$comment": "由 tools/build_report_map.py 从财务系统导出报表自动生成。这是「单店月度报告」的唯一行项真源；改模板后重跑并 diff。",
        "version": "1.0.0",
        "template": "maodonggua-single-store-monthly",
        "store": args.store,
        "source_workbook": os.path.basename(args.workbook),
        "source_sheet": SHEET,
        "month_columns": MONTH_COLS,
        "period": {
            "opened": args.opened,
            "note": "门店 %s 开业，因此 %s 之前月份一律为 0，不是缺数据" % (args.opened, args.opened),
            "partial_months": [args.opened],
            "partial_note": "开业首月按半个月计：环比、趋势、月均、坪效/人效必须标注，不得与整月直接比较",
        },
        "decisions": DECISIONS,
        "units": "元",
        "chains": {
            "revenue_gross": "6.1 堂食应收 + 6.2 外卖应收（row 12）",
            "revenue_net": "5 堂食实际收 + 8 外卖实际收（row 11）",
            "discount": "row 13 = 12 − 11，含平台佣金/配送/商家补贴",
            "cogs": "row 14 = row 15 + sum(18..24)",
            "gross_profit": "row 25 = 11 − 14",
            "labor": "row 28 = 29 + 33 + 36 + 39 + 43 + 47",
            "variable": "row 54 = 55 + 56 + 59..63 + 71 + 82..89 + 93 + 97..99",
            "fixed_source_export": "row 100 = 101 + SUM(104:114)（财务系统原表口径，含税费与押金）",
            "fixed_ours": "我们生成时 = 101 + SUM(104:110)：押金移出损益；税费是否单列见 known_issues.dup-tax",
            "opex_total": "row 27 = 28 + 54 + 100",
            "store_profit": "row 115 = 25 − 26 − 27",
            "finance_cost": "row 116 = 117..122",
            "operating_profit": "row 132 = 115 − 116 − 123 + 124 − 129",
            "net_profit": "row 134 = 132 − 133",
            "deposits": "111–114 只进「押金与备用金」区块（现金流），不参与任何利润行",
            "margin_before_discount": "毛利率-折前 = (12 − 14) / 12",
            "margin_after_discount": "毛利率-折后 = 25 / 11",
            "net_margin_before_discount": "净利率-折前 = 134 / 12",
        },
        "rows": rows,
        "known_issues": KNOWN_ISSUES,
        "backtest": {
            "available_months": [6, 7, 8, 9],
            "target": "逐行比对 财务系统导出报表 的 M 列（或任一月）；差异 <0.5% 或列明原因",
            "sample_month": int(args.month),
        },
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1)
        fh.write("\n")

    print(json.dumps({
        "ok": True,
        "out": os.path.relpath(args.out, ROOT),
        "rows": len(rows),
        "levels": {str(lv): sum(1 for r in rows if r["level"] == lv) for lv in (0, 1, 2)},
        "kinds": {k: sum(1 for r in rows if r["kind"] == k) for k in ("section", "total", "subtotal", "detail")},
        "known_issues": len(KNOWN_ISSUES),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
