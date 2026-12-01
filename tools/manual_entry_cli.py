#!/usr/bin/env python3
"""月度手工入账的命令行入口：让「和 Agent 对话」就能完成财务账单录入。

为什么不直接改数据库：M6 的凭证库还没建，现在最快能落地的载体就是那张录入表 xlsx。
本 CLI 只负责「按报表行号把值写进表 + 立刻校验」，M6 里把存储换成 fin_manual_entry 即可，
Agent 侧的对话流程与技能不用改。

用法（Agent 通过 bash 调用）：
  # 看这个月还差哪些行
  python3 tools/manual_entry_cli.py list --period 2026-09

  # 记一笔（固定入账）
  python3 tools/manual_entry_cli.py add --period 2026-09 --row 101 --amount 42000 \
      --counterparty 万达广场 --pay-method 银行转账 --occurred 2026-09-30 --belong 2026-09

  # 记一笔押金（资产，不进损益）
  python3 tools/manual_entry_cli.py add --period 2026-09 --row 111 --amount-in 50000 --counterparty 万达广场

  # 改错/撤销
  python3 tools/manual_entry_cli.py clear --period 2026-09 --row 101

  # 校验（等价于 validate_manual_entries.py）
  python3 tools/manual_entry_cli.py validate --period 2026-09

所有子命令输出 JSON，便于 Agent 直接转述。
"""
import argparse
import json
import os
import subprocess
import sys

try:
    import openpyxl
except ImportError:
    sys.exit("需要 openpyxl：请用 DSH 内置 Python 运行")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import build_manual_entry_template as tpl  # noqa: E402

MAP = os.path.join(ROOT, "schema", "finance", "report-map.json")
TPL_DIR = os.path.join(ROOT, "data", "templates")

COL = {
    "固定入账": {"period": 1, "row": 2, "label": 3, "mode": 4, "amount": 5,
                 "store": 6, "counterparty": 7, "invoice": 8, "pay": 9,
                 "occurred": 10, "belong": 11, "attachment": 12, "memo": 13},
    "押金备用金": {"period": 1, "row": 2, "label": 3, "amount_in": 4, "amount_out": 5,
                   "balance": 6, "store": 7, "counterparty": 8, "contract": 9, "memo": 10},
    "营业外": {"period": 1, "row": 2, "label": 3, "amount": 4, "store": 5, "memo": 6, "attachment": 7},
}


def template_path(period):
    return os.path.join(TPL_DIR, "手工入账录入表-%s.xlsx" % period)


def ensure_template(period):
    path = template_path(period)
    if not os.path.exists(path):
        tpl.main(["--period", period, "--prefill-from-map"])
    return path


def load_map():
    return json.load(open(MAP, encoding="utf-8"))


def sheet_of(rows_by_no, row_no):
    r = rows_by_no.get(row_no)
    if r is None:
        return None
    if r.get("block") == "asset.deposits":
        return "押金备用金"
    if row_no in (125, 126, 127, 128, 130, 131):
        return "营业外"
    return "固定入账"


def find_template_row(ws, row_no, sheet):
    for r in range(2, ws.max_row + 1):
        v = ws.cell(row=r, column=COL[sheet]["row"]).value
        try:
            if int(v) == int(row_no):
                return r
        except (TypeError, ValueError):
            continue
    return None


def cmd_list(args):
    doc = load_map()
    rows_by_no = {r["row"]: r for r in doc["rows"]}
    path = ensure_template(args.period)
    wb = openpyxl.load_workbook(path)
    out = {"period": args.period, "file": os.path.relpath(path, ROOT), "missing": [], "filled": [], "summary_rows": []}
    for sheet in ("固定入账", "押金备用金", "营业外"):
        ws = wb[sheet]
        amount_col = COL[sheet].get("amount") or COL[sheet].get("amount_in")
        for r in range(2, ws.max_row + 1):
            row_no = ws.cell(row=r, column=COL[sheet]["row"]).value
            label = ws.cell(row=r, column=COL[sheet]["label"]).value
            if row_no is None:
                continue
            try:
                row_no = int(row_no)
            except (TypeError, ValueError):
                continue
            mode = str(ws.cell(row=r, column=COL[sheet].get("mode", 1)).value or "") if sheet == "固定入账" else ""
            value = ws.cell(row=r, column=amount_col).value
            item = {"row": row_no, "label": str(label).strip(), "sheet": sheet}
            if "汇总" in mode:
                out["summary_rows"].append(item)
            elif value in (None, ""):
                out["missing"].append(item)
            else:
                item["value"] = value
                out["filled"].append(item)
    out["counts"] = {"missing": len(out["missing"]), "filled": len(out["filled"]),
                     "summary": len(out["summary_rows"])}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_add(args):
    doc = load_map()
    rows_by_no = {r["row"]: r for r in doc["rows"]}
    sheet = sheet_of(rows_by_no, args.row)
    if sheet is None:
        print(json.dumps({"ok": False, "error": "报表行号不存在于模板：%s" % args.row}, ensure_ascii=False))
        return 1
    if args.amount is None and args.amount_in is None:
        print(json.dumps({"ok": False, "error": "需要 --amount（固定入账/营业外）或 --amount-in（押金）"}, ensure_ascii=False))
        return 1
    path = ensure_template(args.period)
    wb = openpyxl.load_workbook(path)
    ws = wb[sheet]
    tr = find_template_row(ws, args.row, sheet)
    if tr is None:
        print(json.dumps({"ok": False, "error": "模板里找不到该行，请重新生成模板"}, ensure_ascii=False))
        return 1

    mode = str(ws.cell(row=tr, column=COL[sheet].get("mode", 1)).value or "")
    if sheet == "固定入账" and "汇总" in mode:
        print(json.dumps({"ok": False,
                          "error": "这是汇总行（%s），请填它的子项" % rows_by_no[args.row]["label"]},
                         ensure_ascii=False))
        return 1

    c = COL[sheet]
    ws.cell(row=tr, column=c["period"], value=args.period)
    if sheet == "固定入账":
        ws.cell(row=tr, column=c["amount"], value=float(args.amount))
        for key, field in (("store", "store"), ("counterparty", "counterparty"), ("invoice", "invoice"),
                           ("pay", "pay_method"), ("occurred", "occurred"), ("belong", "belong"),
                           ("attachment", "attachment"), ("memo", "memo")):
            val = getattr(args, key, None)
            if val:
                ws.cell(row=tr, column=c[field], value=val)
    elif sheet == "押金备用金":
        if args.amount_in is not None:
            ws.cell(row=tr, column=c["amount_in"], value=float(args.amount_in))
        if args.amount_out is not None:
            ws.cell(row=tr, column=c["amount_out"], value=float(args.amount_out))
        if args.balance is not None:
            ws.cell(row=tr, column=c["balance"], value=float(args.balance))
        for key, field in (("store", "store"), ("counterparty", "counterparty"), ("contract", "contract"),
                           ("memo", "memo")):
            val = getattr(args, key, None)
            if val:
                ws.cell(row=tr, column=c[field], value=val)
    else:
        ws.cell(row=tr, column=c["amount"], value=float(args.amount))
        for key, field in (("store", "store"), ("memo", "memo"), ("attachment", "attachment")):
            val = getattr(args, key, None)
            if val:
                ws.cell(row=tr, column=c[field], value=val)
    wb.save(path)

    validation = run_validate(path)
    print(json.dumps({
        "ok": True,
        "period": args.period,
        "sheet": sheet,
        "row": args.row,
        "label": rows_by_no[args.row]["label"],
        "value": args.amount if args.amount is not None else args.amount_in,
        "in_pnl": rows_by_no[args.row].get("in_pnl", True),
        "file": os.path.relpath(path, ROOT),
        "validation": {"ok": validation.get("ok"), "errors": validation.get("errors", [])[:5],
                       "error_count": len(validation.get("errors", [])),
                       "warning_count": len(validation.get("warnings", []))},
    }, ensure_ascii=False, indent=2))
    return 0 if validation.get("ok") else 1


def cmd_clear(args):
    doc = load_map()
    rows_by_no = {r["row"]: r for r in doc["rows"]}
    sheet = sheet_of(rows_by_no, args.row)
    if sheet is None:
        print(json.dumps({"ok": False, "error": "报表行号不存在：%s" % args.row}, ensure_ascii=False))
        return 1
    path = ensure_template(args.period)
    wb = openpyxl.load_workbook(path)
    ws = wb[sheet]
    tr = find_template_row(ws, args.row, sheet)
    if tr is None:
        print(json.dumps({"ok": False, "error": "模板里找不到该行"}, ensure_ascii=False))
        return 1
    c = COL[sheet]
    # 注意：openpyxl 的 ws.cell(..., value=None) 会忽略 None，必须直接赋值才能清空
    for field in ("amount", "amount_in", "amount_out", "balance"):
        if field in c:
            ws.cell(row=tr, column=c[field]).value = None
    wb.save(path)
    print(json.dumps({"ok": True, "cleared": args.row, "sheet": sheet,
                      "file": os.path.relpath(path, ROOT)}, ensure_ascii=False))
    return 0


def run_validate(path):
    proc = subprocess.run([sys.executable, os.path.join(HERE, "validate_manual_entries.py"),
                           "--file", path, "--json"], capture_output=True, text=True)
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "errors": [{"issue": proc.stderr.strip()[:200] or "校验器执行失败"}], "warnings": []}


def cmd_validate(args):
    path = template_path(args.period)
    if not os.path.exists(path):
        print(json.dumps({"ok": False, "error": "模板不存在：%s" % path}, ensure_ascii=False))
        return 1
    result = run_validate(path)
    result["file"] = os.path.relpath(path, ROOT)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog="manual_entry_cli")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="列出本月待填/已填的行")
    p_list.add_argument("--period", required=True)
    p_list.set_defaults(func=cmd_list)

    p_add = sub.add_parser("add", help="按报表行号记一笔")
    p_add.add_argument("--period", required=True)
    p_add.add_argument("--row", type=int, required=True)
    p_add.add_argument("--amount", type=float)
    p_add.add_argument("--amount-in", type=float)
    p_add.add_argument("--amount-out", type=float)
    p_add.add_argument("--balance", type=float)
    p_add.add_argument("--store")
    p_add.add_argument("--counterparty")
    p_add.add_argument("--invoice")
    p_add.add_argument("--pay-method")
    p_add.add_argument("--occurred")
    p_add.add_argument("--belong")
    p_add.add_argument("--attachment")
    p_add.add_argument("--memo")
    p_add.add_argument("--contract")
    p_add.set_defaults(func=cmd_add)

    p_clear = sub.add_parser("clear", help="清空某行金额")
    p_clear.add_argument("--period", required=True)
    p_clear.add_argument("--row", type=int, required=True)
    p_clear.set_defaults(func=cmd_clear)

    p_val = sub.add_parser("validate", help="校验录入表")
    p_val.add_argument("--period", required=True)
    p_val.set_defaults(func=cmd_validate)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
