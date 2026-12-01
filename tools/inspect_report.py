#!/usr/bin/env python3
"""读取现有财务报表（xlsx），输出结构化工件，供冻结 report-map.json 使用。

为什么需要它：财务模板是"人工表格"，行项目、层级、小计、正负号约定都在格式里，
不把这些先拆成结构化数据，后面的回放对齐就只能靠猜。

用法（需要 openpyxl，用 DSH 内置 Python）：
  python3 tools/inspect_report.py "<xlsx 路径>" --out data/reports-template

产出：
  data/reports-template/<name>.structure.json   机器可读：每个 sheet 的单元格、公式、值、样式标记
  data/reports-template/<name>.summary.md       人可读：逐 sheet 的行项目清单与公式关系
"""
import argparse
import json
import os
import re
import sys

try:
    import openpyxl
except ImportError:
    sys.exit("需要 openpyxl：请用 DSH 内置 Python 运行本脚本（load_workspace_dependencies 给出的 python）")

TOTAL_HINT = re.compile(r"(合计|小计|总计|总额|累计|小計)")


def cell_style(cell):
    fill = cell.fill
    fg = None
    if fill is not None and fill.fgColor is not None and fill.patternType:
        fg = fill.fgColor.rgb if isinstance(fill.fgColor.rgb, str) else None
    font = cell.font
    return {
        "bold": bool(font.bold) if font else False,
        "number_format": cell.number_format,
        "fill": fg,
        "indent": cell.alignment.indent if cell.alignment else 0,
    }


def dump(path, out_dir):
    formulas = openpyxl.load_workbook(path, data_only=False)
    values = openpyxl.load_workbook(path, data_only=True)
    name = os.path.splitext(os.path.basename(path))[0]
    os.makedirs(out_dir, exist_ok=True)

    doc = {"source": os.path.abspath(path), "sheets": []}
    md = ["# 报表结构解析：%s" % os.path.basename(path), ""]

    for ws in formulas.worksheets:
        wsv = values[ws.title]
        sheet = {
            "title": ws.title,
            "dimensions": ws.dimensions,
            "max_row": ws.max_row,
            "max_column": ws.max_column,
            "merged": [str(r) for r in ws.merged_cells.ranges],
            "cells": [],
        }
        md.append("## Sheet：%s（%s，%d 行 × %d 列）" % (ws.title, ws.dimensions, ws.max_row, ws.max_column))
        if sheet["merged"]:
            md.append("合并单元格：%s" % ", ".join(sheet["merged"]))
        md.append("")
        md.append("| 坐标 | 值/公式 | 缓存值 | 数字格式 | 粗体 | 缩进 |")
        md.append("|---|---|---|---|---|---|")

        for row in ws.iter_rows():
            for cell in row:
                if cell.value is None:
                    continue
                cached = wsv[cell.coordinate].value
                style = cell_style(cell)
                item = {
                    "coord": cell.coordinate,
                    "row": cell.row,
                    "col": cell.column,
                    "value": cell.value,
                    "cached": cached,
                    "is_formula": isinstance(cell.value, str) and cell.value.startswith("="),
                    "style": style,
                }
                sheet["cells"].append(item)
                shown_value = str(cell.value).replace("|", "\\|")
                shown_cached = str(cached).replace("|", "\\|") if cached is not None else ""
                md.append("| %s | %s | %s | %s | %s | %s |" % (
                    cell.coordinate,
                    shown_value[:120],
                    shown_cached[:40],
                    style["number_format"],
                    "是" if style["bold"] else "",
                    style["indent"] or "",
                ))
        md.append("")
        # 行项目线索：文本单元格 + 合计类
        labels = [c for c in sheet["cells"] if c["col"] == 1 and isinstance(c["value"], str)
                  and not str(c["value"]).startswith("=")]
        if labels:
            md.append("**A 列文本（疑似行项目，共 %d 条）：**" % len(labels))
            for c in labels:
                flag = " ← 合计类" if TOTAL_HINT.search(str(c["value"])) else ""
                md.append("- `%s` %s%s" % (c["coord"], c["value"], flag))
            md.append("")
        doc["sheets"].append(sheet)

    struct_path = os.path.join(out_dir, name + ".structure.json")
    with open(struct_path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1, default=str)
    md_path = os.path.join(out_dir, name + ".summary.md")
    with open(md_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(md) + "\n")
    return struct_path, md_path, doc


def main(argv=None):
    parser = argparse.ArgumentParser(prog="inspect_report")
    parser.add_argument("path")
    parser.add_argument("--out", default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                                      "data", "reports-template"))
    args = parser.parse_args(argv)
    struct_path, md_path, doc = dump(args.path, args.out)
    print(json.dumps({
        "ok": True,
        "structure": struct_path,
        "summary": md_path,
        "sheets": [{"title": s["title"], "rows": s["max_row"], "cols": s["max_column"],
                    "formulas": sum(1 for c in s["cells"] if c["is_formula"])} for s in doc["sheets"]],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
