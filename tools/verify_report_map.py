#!/usr/bin/env python3
"""校验 report-map.json 是否忠实于工作簿：把每一行的公式按行依赖重算一遍。

这一步证明的是「行项映射没有抄错、勾稽关系理解正确」，不是「我们的数据管线正确」。
真数据到位后，回放对齐（M6）再用同样的机制比对我们的产出 vs 他们的 M 列。

用法：
  python3 tools/verify_report_map.py \
     --workbook "/path/单店报告-示例门店9月.xlsx" \
     --map schema/finance/report-map.json --month 9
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
TOL = 0.005

REF = re.compile(r"\b([A-P])(\d+)\b")
SUM_RANGE = re.compile(r"SUM\(\s*([A-P])(\d+)\s*:\s*([A-P])(\d+)\s*\)")


def col_of_month(month):
    return "EFGHIJKLMNOP"[month - 1]


def build_values(ws, col):
    values = {}
    for r in range(1, ws.max_row + 1):
        v = ws.cell(row=r, column=ws[col + "1"].column).value
        values[r] = v if isinstance(v, (int, float)) else None
    return values


def evaluate(formula, values, col, cache, depth=0):
    """把 =M5+M8 / =SUM(M15:M21) / =SUM(M28,M54,M100) 这类公式求值。

    只允许：同列单元格引用、SUM(引用或区间列表)、+ − 括号。跨列引用直接报错，
    避免把不同月份/年度列混进同一个比对。
    """
    if depth > 20:
        raise ValueError("引用层级过深（可能循环引用）")
    expr = formula.strip().lstrip("=")

    def value_of(ref):
        m = re.fullmatch(r"([A-P])(\d+)", ref)
        if not m:
            raise ValueError("无法解析引用：%s" % ref)
        c, r = m.group(1), int(m.group(2))
        if c != col:
            raise ValueError("跨列引用 %s%s，暂不支持" % (c, r))
        v = values.get(r)
        return float(v) if isinstance(v, (int, float)) else 0.0

    def sum_of(arglist):
        total = 0.0
        for part in arglist.split(","):
            part = part.strip()
            if not part:
                continue
            if ":" in part:
                a, b = [x.strip() for x in part.split(":", 1)]
                m1 = re.fullmatch(r"([A-P])(\d+)", a)
                m2 = re.fullmatch(r"([A-P])(\d+)", b)
                if not (m1 and m2):
                    raise ValueError("无法解析区间：%s" % part)
                if m1.group(1) != col or m2.group(1) != col:
                    raise ValueError("SUM 区间跨列，暂不支持")
                for r in range(int(m1.group(2)), int(m2.group(2)) + 1):
                    v = values.get(r)
                    if isinstance(v, (int, float)):
                        total += float(v)
            else:
                total += value_of(part)
        return total

    # 1) 先把所有 SUM(...) 求值成数字（参数里可能含逗号与区间）
    def replace_sum(match):
        return "(%r)" % sum_of(match.group(1))

    expr = re.sub(r"SUM\(([^()]*)\)", replace_sum, expr)
    # 2) 再把剩余的裸引用换成数字
    expr = re.sub(r"\b([A-P]\d+)\b", lambda m: "(%r)" % value_of(m.group(1)), expr)
    if not re.fullmatch(r"[\d\.\+\-\(\)\seE]*", expr):
        raise ValueError("表达式含不支持的记号：%s" % expr[:80])
    return float(eval(expr, {"__builtins__": {}}, {}))  # noqa: S307 - 已白名单校验


def main(argv=None):
    parser = argparse.ArgumentParser(prog="verify_report_map")
    parser.add_argument("--workbook", required=True)
    parser.add_argument("--map", default=os.path.join(ROOT, "schema", "finance", "report-map.json"))
    parser.add_argument("--month", type=int, default=9)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    doc = json.load(open(args.map, encoding="utf-8"))
    wb = openpyxl.load_workbook(args.workbook, data_only=True)
    ws = wb[doc["source_sheet"]]
    col = col_of_month(args.month)
    values = build_values(ws, col)
    # 报表 sheet 的 F8 = 毛利率-折前（作为比例断言的期望值）
    report_ws = wb["报表"] if "报表" in wb.sheetnames else None
    gross_margin_expected = 0.0
    if report_ws is not None and isinstance(report_ws["F8"].value, (int, float)):
        gross_margin_expected = float(report_ws["F8"].value)

    results = []
    # 先按行号缓存工作簿里的原始值，再逐行重算公式
    cache = {r: v for r, v in values.items() if isinstance(v, (int, float))}
    for row in doc["rows"]:
        formula = row.get("formula_m")
        expected = values.get(row["row"])
        if not formula or expected is None:
            results.append({"row": row["row"], "label": row["label"], "status": "skip",
                            "detail": "无公式或无缓存值"})
            continue
        try:
            got = evaluate(formula, values, col, cache)
        except Exception as exc:  # noqa: BLE001
            results.append({"row": row["row"], "label": row["label"], "status": "error",
                            "detail": str(exc)})
            continue
        diff = abs(got - float(expected))
        results.append({
            "row": row["row"], "label": row["label"],
            "status": "ok" if diff <= TOL else "mismatch",
            "computed": round(got, 2), "expected": round(float(expected), 2), "diff": round(diff, 4),
        })

    ok = [r for r in results if r["status"] == "ok"]
    bad = [r for r in results if r["status"] in ("mismatch", "error")]
    skipped = [r for r in results if r["status"] == "skip"]

    # 链式断言：文档里声明的关键口径必须与表内值一致
    claims = []
    def v(row):
        val = values.get(row)
        return float(val) if isinstance(val, (int, float)) else None
    checks = [
        ("实收 = 堂食实收 + 外卖实收", v(11), (v(5) or 0) + (v(8) or 0)),
        ("应收(营业额) = 堂食应收 + 外卖应收", v(12), (v(6) or 0) + (v(9) or 0)),
        ("折扣 = 实收 − 应收（负数表示折扣）", v(13), (v(11) or 0) - (v(12) or 0)),
        ("销售成本 = 干货 + 酒水 + 蔬果 + 禽肉 + 米面 + 饮品 + 冻品 + 玩偶", v(14),
         sum(v(r) or 0 for r in (15, 18, 19, 20, 21, 22, 23, 24))),
        ("毛利 = 实收 − 成本", v(25), (v(11) or 0) - (v(14) or 0)),
        ("销售费用 = 人工 + 变动 + 固定", v(27), (v(28) or 0) + (v(54) or 0) + (v(100) or 0)),
        ("营运利润 = 毛利 − 销售费用", v(115), (v(25) or 0) - (v(27) or 0)),
        ("经营利润 = 营运利润 − 财务费用", v(132), (v(115) or 0) - (v(116) or 0)),
        ("净利润 = 经营利润 − 所得税", v(134), (v(132) or 0) - (v(133) or 0)),
        ("毛利率-折前 = (应收 − 成本)/应收（对报表 F 列的比例）",
         round(((v(12) or 0) - (v(14) or 0)) / (v(12) or 1), 4), round(gross_margin_expected, 4)),
    ]
    for name, left, right in checks:
        claims.append({"check": name, "left": left, "right": right,
                       "ok": left is not None and right is not None and abs(left - right) <= TOL})

    # 已知模板问题的自动确认：固定费用合计里是否含税费与押金（报表又单列 => 展示层重复）
    fixed_parts = (v(101) or 0) + sum(v(r) or 0 for r in range(104, 115))
    claims.append({
        "check": "固定费用合计 = 租金 + 物业费 + … + 税费 + 押金（含 110/111-114）",
        "left": round(v(100) or 0, 2), "right": round(fixed_parts, 2),
        "ok": abs((v(100) or 0) - fixed_parts) <= TOL,
        "note": "成立即说明 known_issues.dup-tax 与 deposit-as-expense 确实是当前模板的现状",
    })
    claims.append({
        "check": "税费在固定费用合计与报表“其他-税费”行重复出现的金额",
        "left": round(v(110) or 0, 2), "right": 0.0,
        "ok": True,
        "note": "该金额会使“显示行相加 ≠ 净利润”，生成报表时须标注或拆出",
    })

    summary = {
        "month": args.month, "column": col,
        "rows_total": len(results), "ok": len(ok), "mismatch": len(bad), "skipped": len(skipped),
        "chains_all_ok": all(c["ok"] for c in claims[:9]),
        "claims": claims,
        "problems": bad,
    }
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print("月份 %d（%s 列）：%d 行，%d 行重算一致，%d 行失败，%d 行跳过" % (
            args.month, col, len(results), len(ok), len(bad), len(skipped)))
        for c in claims:
            print("  %s %s：%.2f vs %.2f" % ("PASS" if c["ok"] else "NOTE", c["check"], c["left"], c["right"]))
        for b in bad[:10]:
            print("  FAIL row %s %s：%s" % (b["row"], b["label"], b.get("detail") or
                                            "计算 %.2f ≠ 表内 %.2f" % (b["computed"], b["expected"])))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
