#!/usr/bin/env python3
"""校验「月度手工入账录入表」，让 M6 的入账入口有一个硬门禁。

检查项：
  1. sheet 与表头齐全
  2. 期间格式 YYYY-MM 且与 --period 一致
  3. 报表行号存在于 report-map，且固定入账表不得出现押金行（押金在单独表）
  4. 金额是数字；汇总行必须留空（由子项自动合计）
  5. 同一张表内报表行号不重复
  6. 支付方式在允许枚举内
  7. 归属期间格式合法
  8. 直接填但没填金额 → 警告（不阻断，但会显示为缺口）

用法：
  python3 tools/validate_manual_entries.py --file data/templates/手工入账录入表-2026-09.xlsx
退出码：0 无错误；1 有错误；2 用法/依赖问题
"""
import argparse
import json
import os
import re
import sys

try:
    import openpyxl
except ImportError:
    sys.exit("需要 openpyxl：请用 DSH 内置 Python 运行")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
MAP = os.path.join(ROOT, "schema", "finance", "report-map.json")

PERIOD_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
PAY_METHODS = {"银行转账", "现金", "个人垫付", "平台扣款", "微信/支付宝", "其他"}
HEADERS = {
    "固定入账": ["期间", "报表行号", "项目", "填报方式", "本月金额(元)"],
    "押金备用金": ["期间", "报表行号", "项目", "本期增加(元)", "本期减少(元)", "期末余额(元)"],
    "营业外": ["期间", "报表行号", "项目", "本月金额(元)"],
}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="validate_manual_entries")
    parser.add_argument("--file", required=True)
    parser.add_argument("--period", help="期望期间；省略则由文件名或首行推断")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    doc = json.load(open(MAP, encoding="utf-8"))
    rows_by_no = {r["row"]: r for r in doc["rows"]}
    deposit_rows = {r["row"] for r in doc["rows"] if r.get("block") == "asset.deposits"}

    wb = openpyxl.load_workbook(args.file, data_only=True)
    errors, warnings = [], []

    expected_period = args.period
    if not expected_period:
        m = re.search(r"(\d{4}-\d{2})", os.path.basename(args.file))
        expected_period = m.group(1) if m else None

    for sheet, headers in HEADERS.items():
        if sheet not in wb.sheetnames:
            errors.append({"sheet": sheet, "issue": "缺少工作表"})
            continue
        ws = wb[sheet]
        got = [ws.cell(row=1, column=i + 1).value for i in range(len(headers))]
        if [str(g or "").strip() for g in got] != headers:
            errors.append({"sheet": sheet, "issue": "表头不符", "got": got, "want": headers})
            continue

        seen = set()
        for r in range(2, ws.max_row + 1):
            period = ws.cell(row=r, column=1).value
            row_no = ws.cell(row=r, column=2).value
            label = ws.cell(row=r, column=3).value
            if row_no is None and label is None:
                continue
            # 合计/小计展示行（无报表行号）不参与校验
            if row_no is None and label and ("合计" in str(label) or "小计" in str(label)):
                continue
            if period and not PERIOD_RE.match(str(period).strip()):
                errors.append({"sheet": sheet, "row": r, "issue": "期间格式错误：%s" % period})
            if expected_period and str(period).strip() != expected_period:
                warnings.append({"sheet": sheet, "row": r,
                                 "issue": "期间 %s 与期望 %s 不一致" % (period, expected_period)})
            if row_no is None:
                errors.append({"sheet": sheet, "row": r, "issue": "缺少报表行号"})
                continue
            try:
                row_no = int(row_no)
            except (TypeError, ValueError):
                errors.append({"sheet": sheet, "row": r, "issue": "报表行号不是整数：%r" % row_no})
                continue
            if row_no in seen:
                errors.append({"sheet": sheet, "row": r, "issue": "报表行号重复：%d" % row_no})
            seen.add(row_no)
            if row_no not in rows_by_no:
                errors.append({"sheet": sheet, "row": r, "issue": "报表行号不存在于模板：%d" % row_no})
                continue
            if sheet == "固定入账" and row_no in deposit_rows:
                errors.append({"sheet": sheet, "row": r,
                               "issue": "押金/备用金不得出现在固定入账表（应填到「押金备用金」，且不进损益）"})
            if sheet == "押金备用金" and row_no not in deposit_rows:
                errors.append({"sheet": sheet, "row": r, "issue": "该行不是押金类科目：%d" % row_no})

            # 金额
            if sheet == "固定入账":
                mode = str(ws.cell(row=r, column=4).value or "")
                amount = ws.cell(row=r, column=5).value
                pay = ws.cell(row=r, column=9).value
                belong = ws.cell(row=r, column=11).value
                if "汇总" in mode:
                    if amount not in (None, ""):
                        errors.append({"sheet": sheet, "row": r,
                                       "issue": "汇总行不应填金额（由子项自动合计）：%r" % amount})
                else:
                    if amount in (None, ""):
                        warnings.append({"sheet": sheet, "row": r, "issue": "未填金额：%s" % rows_by_no[row_no]["label"]})
                    elif not isinstance(amount, (int, float)):
                        errors.append({"sheet": sheet, "row": r, "issue": "金额不是数字：%r" % amount})
                if pay and str(pay).strip() not in PAY_METHODS:
                    errors.append({"sheet": sheet, "row": r, "issue": "支付方式不在枚举内：%s" % pay})
                if belong and not PERIOD_RE.match(str(belong).strip()):
                    errors.append({"sheet": sheet, "row": r, "issue": "归属期间格式错误：%s" % belong})
            elif sheet == "押金备用金":
                for col, name in ((4, "本期增加"), (5, "本期减少"), (6, "期末余额")):
                    v = ws.cell(row=r, column=col).value
                    if v not in (None, "") and not isinstance(v, (int, float)):
                        errors.append({"sheet": sheet, "row": r, "issue": "%s不是数字：%r" % (name, v)})
            else:
                amount = ws.cell(row=r, column=4).value
                if amount not in (None, "") and not isinstance(amount, (int, float)):
                    errors.append({"sheet": sheet, "row": r, "issue": "金额不是数字：%r" % amount})

    summary = {
        "file": os.path.abspath(args.file),
        "period": expected_period,
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "counts": {"errors": len(errors), "warnings": len(warnings)},
    }
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print("%s  %s" % ("通过" if summary["ok"] else "未通过", summary["file"]))
        for e in errors:
            print("  ERROR [%s r%s] %s" % (e.get("sheet"), e.get("row", "?"), e["issue"]))
        for w in warnings[:10]:
            print("  WARN  [%s r%s] %s" % (w.get("sheet"), w.get("row", "?"), w["issue"]))
        print("  错误 %d / 警告 %d" % (len(errors), len(warnings)))
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
