#!/usr/bin/env python3
"""生成「月度手工入账录入表」（xlsx）：把需要人工给数的 36 行变成一张可填的表。

为什么要有它：report-map 里 36 行（房租/物业/折旧/摊销/分摊/开办费/税费/押金/营业外/所得税/利息等）
拿不到系统数据，只能人工给。把它们固化成一张带行号锚点的表，M6 才能自动入账，
而不是每月靠财务在财务系统里重复敲一遍。

用法（DSH 内置 Python）：
  python3 tools/build_manual_entry_template.py --period 2026-09 \
      --out data/templates/手工入账录入表-2026-09.xlsx [--prefill-from-map]

产出 4 个 sheet：说明 / 固定入账 / 押金备用金 / 营业外
"""
import argparse
import json
import os
import sys

try:
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation
except ImportError:
    sys.exit("需要 openpyxl：请用 DSH 内置 Python 运行")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
MAP = os.path.join(ROOT, "schema", "finance", "report-map.json")

PZ_HEADERS = ["期间", "报表行号", "项目", "填报方式", "本月金额(元)", "成本中心/门店", "对方单位",
              "发票号", "支付方式", "费用发生日", "归属期间", "附件/凭证号", "备注"]
DEPOSIT_HEADERS = ["期间", "报表行号", "项目", "本期增加(元)", "本期减少(元)", "期末余额(元)",
                   "成本中心/门店", "对方单位", "收据/合同号", "备注"]
NONOP_HEADERS = ["期间", "报表行号", "项目", "本月金额(元)", "成本中心/门店", "事由", "附件/凭证号"]

HEAD_FILL = PatternFill("solid", fgColor="1F4E3D")
HEAD_FONT = Font(color="FFFFFF", bold=True, size=11)
THIN = Side(style="thin", color="C9C9C9")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
INPUT_FILL = PatternFill("solid", fgColor="FFF7E0")

PAY_METHODS = "银行转账,现金,个人垫付,平台扣款,微信/支付宝,其他"


def style_header(ws, headers, widths):
    for i, (h, w) in enumerate(zip(headers, widths), 1):
        c = ws.cell(row=1, column=i, value=h)
        c.fill, c.font, c.border = HEAD_FILL, HEAD_FONT, BORDER
        c.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"


def manual_rows(doc):
    """需要人工给数的行：level<=1 且来源属人工类；押金与营业外单独成表。"""
    manual_sources = {"manual", "fixed_param", "social_insurance", "housing_fund", "bank_fee"}
    fixed, deposits, nonop = [], [], []
    rows = doc["rows"]
    for idx, r in enumerate(rows):
        row, ds = r["row"], r["data_source"]
        if r.get("block") == "asset.deposits":
            deposits.append(r)
            continue
        if row in (124, 129):
            continue
        if row in (125, 126, 127, 128, 130, 131):
            nonop.append(r)
            continue
        if ds not in manual_sources:
            continue
        if r["label"].startswith(("四、", "十")):
            continue
        # 有子行的人工行 = 自动汇总，不让手填；只有明细行才填金额
        has_child = False
        for nxt in rows[idx + 1:]:
            if nxt["level"] <= r["level"]:
                break
            if nxt["level"] > r["level"]:
                has_child = True
                break
        r = dict(r)
        r["fill_mode"] = "汇总(自动)" if has_child else "直接填"
        fixed.append(r)
    return fixed, deposits, nonop


def main(argv=None):
    parser = argparse.ArgumentParser(prog="build_manual_entry_template")
    parser.add_argument("--period", default="2026-09")
    parser.add_argument("--out", default=None)
    parser.add_argument("--prefill-from-map", action="store_true",
                        help="用 report-map 里的样例月份数值预填（用于对照与自测）")
    args = parser.parse_args(argv)

    doc = json.load(open(MAP, encoding="utf-8"))
    out = args.out or os.path.join(ROOT, "data", "templates", "手工入账录入表-%s.xlsx" % args.period)
    os.makedirs(os.path.dirname(out), exist_ok=True)

    wb = openpyxl.Workbook()

    # ---------- 说明 ----------
    ws = wb.active
    ws.title = "说明"
    ws.column_dimensions["A"].width = 18
    ws.column_dimensions["B"].width = 96
    lines = [
        ("用途", "每月填一次，交给 canteen 生成该月门店损益表。只填黄色格子，其它列已锚定报表行号，不要改。"),
        ("期间格式", "YYYY-MM，例如 2026-09；与文件名一致。"),
        ("报表行号", "对应「财务系统导出报表」的行号，程序据此入账，**不要修改或删除行**。"),
        ("金额", "正数=费用/支出；营业外收入用正数（进收入侧）。退款/冲抵用负数并在备注写明。"),
        ("归属期间", "默认为空=按费用发生日所在月；跨月预提或摊销填目标期间，如 2026-09 的房租填 2026-09。"),
        ("押金备用金", "单独一张表：只做现金流，**不进损益**。已确认押金/备用金移出利润表。"),
        ("校验", "提交前跑 python3 tools/validate_manual_entries.py --file <本文件>，必须 0 错误。"),
        ("开业首月", "2026-06 为半月（开业），标注 partial_month；环比与月均不得直接比较。"),
        ("已决策口径", "外卖应收=平台流水；押金移出损益；6 月半月。详见 docs/report-template-analysis.md"),
    ]
    ws["A1"] = "月度手工入账录入表"
    ws["A1"].font = Font(bold=True, size=16)
    ws.merge_cells("A1:B1")
    for i, (k, v) in enumerate(lines, 3):
        ws.cell(row=i, column=1, value=k).font = Font(bold=True)
        ws.cell(row=i, column=2, value=v).alignment = Alignment(wrap_text=True, vertical="top")
        ws.row_dimensions[i].height = 34

    # ---------- 固定入账 ----------
    fixed, deposits, nonop = manual_rows(doc)
    ws1 = wb.create_sheet("固定入账")
    style_header(ws1, PZ_HEADERS, [11, 9, 30, 11, 15, 14, 20, 16, 14, 12, 11, 16, 24])
    for i, r in enumerate(fixed, 2):
        auto = r["fill_mode"] != "直接填"
        ws1.cell(row=i, column=1, value=args.period).fill = INPUT_FILL
        ws1.cell(row=i, column=2, value=r["row"])
        ws1.cell(row=i, column=3, value=("  " * r["level"]) + r["label"])
        mode = ws1.cell(row=i, column=4, value=r["fill_mode"])
        if auto:
            mode.font = Font(color="888888", size=9)
        amount = r.get("sep_value") if (args.prefill_from_map and not auto) else None
        cell = ws1.cell(row=i, column=5, value=amount if isinstance(amount, (int, float)) else None)
        cell.number_format = "#,##0.00"
        if auto:
            cell.font = Font(color="888888")
            ws1.cell(row=i, column=13, value="由下方子项自动合计，勿填")
        else:
            cell.fill = INPUT_FILL
        for col in (6, 7, 8, 9, 10, 11, 12, 13):
            if not auto:
                ws1.cell(row=i, column=col).fill = INPUT_FILL
        if r["data_source"] == "fixed_param":
            ws1.cell(row=i, column=13, value="固定资产/摊销台账驱动，可留空则由台账计算")
        for col in range(1, 14):
            ws1.cell(row=i, column=col).border = BORDER
    dv = DataValidation(type="list", formula1='"%s"' % PAY_METHODS, allow_blank=True)
    ws1.add_data_validation(dv)
    dv.add("I2:I%d" % (len(fixed) + 1))

    # ---------- 押金备用金 ----------
    ws2 = wb.create_sheet("押金备用金")
    style_header(ws2, DEPOSIT_HEADERS, [11, 9, 22, 14, 14, 14, 14, 20, 16, 24])
    for i, r in enumerate(deposits, 2):
        ws2.cell(row=i, column=1, value=args.period).fill = INPUT_FILL
        ws2.cell(row=i, column=2, value=r["row"])
        ws2.cell(row=i, column=3, value=r["label"])
        for col in (4, 5, 6, 7, 8, 9, 10):
            c = ws2.cell(row=i, column=col)
            c.fill, c.number_format = INPUT_FILL, "#,##0.00"
            c.border = BORDER
        ws2.cell(row=i, column=10, value="资产项：只影响现金流，不进利润表").font = Font(color="888888", size=9)
    ws2.cell(row=len(deposits) + 3, column=3, value="合计").font = Font(bold=True)
    ws2.cell(row=len(deposits) + 3, column=6, value="=SUM(F2:F%d)" % (len(deposits) + 1)).font = Font(bold=True)

    # ---------- 营业外 ----------
    ws3 = wb.create_sheet("营业外")
    style_header(ws3, NONOP_HEADERS, [11, 9, 22, 15, 14, 30, 16])
    for i, r in enumerate(nonop, 2):
        ws3.cell(row=i, column=1, value=args.period).fill = INPUT_FILL
        ws3.cell(row=i, column=2, value=r["row"])
        ws3.cell(row=i, column=3, value=r["label"])
        for col in (4, 5, 6, 7):
            c = ws3.cell(row=i, column=col)
            c.fill, c.border = INPUT_FILL, BORDER
        ws3.cell(row=i, column=4).number_format = "#,##0.00"

    wb.save(out)
    print(json.dumps({
        "ok": True, "out": os.path.relpath(out, ROOT), "period": args.period,
        "fixed_rows": len(fixed), "deposit_rows": len(deposits), "nonop_rows": len(nonop),
        "prefilled": args.prefill_from_map,
        "note": "黄色格子为待填；报表行号已锚定，勿改",
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
