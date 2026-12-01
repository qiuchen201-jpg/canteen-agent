#!/usr/bin/env python3
"""发布前门禁：确保公开仓库里**没有任何真实业务数据**。

背景：2026-12-01 首次发布时，report-map.json 里带着 73 行真实月度财务数值与门店名被推到了公开仓库。
这个脚本就是为了让同类事故不可能再发生——它是 `ops/git-release.sh` 的第 1 步，失败即拒绝发布。

检查项：
  1. 禁词表（config/privacy-blocklist.txt）：门店名、品牌名、人名等
  2. 禁止被跟踪的敏感目录/扩展名：data/、dist/、exports/、*.sqlite、*.xlsx
  3. report-map.json 里不得出现真实数值（仅允许结构/公式/来源）
  4. 手机号 / 身份证号 / 银行卡号 形态的字符串
  5. 大额金额形态（≥6 位数且带千分位）出现在文档里时给出警告

用法：python3 tools/check_public_repo.py [--staged]
"""
import argparse
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
# 支持两个位置：本地真实名单（不提交）优先，其次示例名单
BLOCKLIST_CANDIDATES = [
    os.path.join(ROOT, "config", "privacy-blocklist.local.txt"),
    os.path.join(ROOT, "config", "privacy-blocklist.txt"),
]
# 扫描时跳过禁词表自身，避免"自己拦自己"
SKIP_FILES = {"config/privacy-blocklist.local.txt", "config/privacy-blocklist.txt",
              "config/privacy-blocklist.example.txt"}

FORBIDDEN_PATHS = re.compile(r"^(data/|dist/|exports/|.*\.sqlite$|.*\.xlsx$|.*\.env$)")
PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
ID_CARD = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
BANK_CARD = re.compile(r"(?<!\d)\d{16,19}(?!\d)")
MONEY = re.compile(r"\d{1,3}(?:,\d{3})+\.\d{2}")


def tracked_files(staged_only=False):
    args = ["git", "diff", "--cached", "--name-only"] if staged_only else ["git", "ls-files"]
    out = subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
    return [f for f in out.stdout.splitlines() if f.strip()]


def load_blocklist():
    path = next((p for p in BLOCKLIST_CANDIDATES if os.path.exists(p)), None)
    if path is None:
        return []
    words = []
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#"):
            words.append(line)
    return words


def main(argv=None):
    ap = argparse.ArgumentParser(prog="check_public_repo")
    ap.add_argument("--staged", action="store_true", help="只检查暂存区（发布前用）")
    args = ap.parse_args(argv)

    problems, warnings = [], []
    words = load_blocklist()
    files = tracked_files(args.staged)

    for f in files:
        if FORBIDDEN_PATHS.match(f):
            problems.append({"kind": "forbidden-path", "file": f, "detail": "该目录/类型不允许进公开仓库"})

    for f in files:
        if f in SKIP_FILES:
            continue
        path = os.path.join(ROOT, f)
        if not os.path.isfile(path):
            continue
        try:
            text = open(path, encoding="utf-8").read()
        except (UnicodeDecodeError, OSError):
            continue
        for w in words:
            if w in text:
                problems.append({"kind": "blocklisted-word", "file": f, "detail": w})
        for name, rx, sev in (("手机号", PHONE, "problem"), ("身份证", ID_CARD, "problem"),
                             ("银行卡", BANK_CARD, "warn")):
            for m in rx.finditer(text):
                target = problems if sev == "problem" else warnings
                target.append({"kind": name, "file": f, "detail": m.group(0)[:6] + "…"})

    # report-map 结构校验：不得含真实数值
    for f in files:
        if not f.endswith("report-map.json"):
            continue
        try:
            doc = json.load(open(os.path.join(ROOT, f), encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        for row in doc.get("rows", []):
            for key in ("sep_value", "amount", "value"):
                if isinstance(row.get(key), (int, float)):
                    problems.append({"kind": "report-map-amount", "file": f,
                                     "detail": "%s: 含真实数值 %s" % (row.get("label"), row.get(key))})
        store = doc.get("store", "")
        if store and any(w in store for w in words):
            problems.append({"kind": "report-map-store", "file": f, "detail": store})

    # 文档里的大额金额只给警告（脱敏值的示意写法允许）
    for f in files:
        if not f.endswith(".md"):
            continue
        text = open(os.path.join(ROOT, f), encoding="utf-8").read()
        for m in MONEY.finditer(text):
            if re.search(r"\d{3},\d{3}\.\d{2}", m.group(0)):
                warnings.append({"kind": "大额金额（请确认已脱敏）", "file": f, "detail": m.group(0)})

    report = {
        "ok": not problems,
        "checked_files": len(files),
        "blocklist_words": len(words),
        "problems": problems[:40],
        "warnings": warnings[:20],
        "counts": {"problems": len(problems), "warnings": len(warnings)},
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
