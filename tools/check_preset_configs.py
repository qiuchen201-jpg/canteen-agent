#!/usr/bin/env python3
"""对比我们的 preset 与官方 standard preset 的插件配置，防止"漏必填配置"。

背景：2026-12-01 预设加载失败，根因是 tool-fs-search 与 tool-todo 的**必填配置项**没给：
  tool-fs-search: $.sampleOverCapGlobResults missing required value
  tool-todo:      $.allowParallelInProgress missing required value
官方 standard preset 是已知可用的组合，它给每个插件配了什么，我们共享的插件就必须一致；
否则会被 Loader 的 schema 校验拒绝，而错误只显示在预设卡片的诊断里。

用法：python3 tools/check_preset_configs.py
退出码：0 一致；1 有缺失/差异
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OURS = os.path.join(ROOT, "packages", "canteen-bundle", "cordis.patch.yml")

ID_RE = re.compile(r"^(\s*)-\s+id:\s*(\S+)\s*$")
NAME_RE = re.compile(r"^\s*name:\s*'?([^'\s]+)'?\s*$")
KEY_RE = re.compile(r"^(\s*)([A-Za-z_][A-Za-z0-9_]*):")


def parse_plugins(path):
    """扫描 YAML 文本，返回 {plugin 包名: {"row_id": ..., "config_keys": [...], "config_raw": [...]}}。

    只解析本仓库生成的 patch 会出现的子集：插入列表 + 插件行 + 一层 config。
    """
    with open(path, "r", encoding="utf-8") as fh:
        lines = fh.read().splitlines()

    plugins = {}
    current = None          # 当前插件的包名
    current_id = None
    config_indent = None
    for line in lines:
        m = ID_RE.match(line)
        if m:
            current_id = m.group(2)
            current = None
            config_indent = None
            continue
        m = NAME_RE.match(line)
        if m and current_id:
            current = m.group(1)
            plugins.setdefault(current, {"row_id": current_id, "config_keys": [], "config_raw": []})
            continue
        if current is None:
            continue
        stripped = line.strip()
        if stripped.startswith("config:"):
            config_indent = len(line) - len(line.lstrip())
            continue
        if config_indent is not None:
            indent = len(line) - len(line.lstrip())
            if stripped and indent <= config_indent:
                config_indent = None
                continue
            km = KEY_RE.match(line)
            if km and indent == config_indent + 2:
                plugins[current]["config_keys"].append(km.group(2))
                plugins[current]["config_raw"].append(stripped)
    return plugins


def load_standard():
    """从安装目录读 dsh-web-app 的 standard preset。"""
    install = os.environ.get("DSH_INSTALL_DIR")
    if not install:
        return None
    # install 是 .../node_modules/@deepseek-ai/dsh，dsh-web-app 与它同级
    for rel in (("../dsh-web-app/presets/standard.patch.yml",),
                ("../../dsh-web-app/presets/standard.patch.yml",)):
        candidate = os.path.abspath(os.path.join(install, *rel))
        if os.path.exists(candidate):
            return candidate
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(prog="check_preset_configs")
    parser.add_argument("--standard", help="standard.patch.yml 路径；默认从 DSH_INSTALL_DIR 推断")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    std_path = args.standard or load_standard()
    if not std_path:
        # asar 里的文件 Python 看不到，用 tools/copy 或 Electron 预先把 standard preset 拷到本地
        cached = os.path.join(ROOT, "data", "reference", "standard.patch.yml")
        std_path = cached if os.path.exists(cached) else None
    ours = parse_plugins(OURS)
    report = {"ours": os.path.relpath(OURS, ROOT), "standard": std_path, "problems": [], "checked": 0, "skipped": []}

    if not std_path or not os.path.exists(std_path):
        report["problems"].append({"issue": "找不到 standard preset，无法对比（可设 DSH_INSTALL_DIR 或用 --standard）"})
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 1

    std = parse_plugins(std_path)
    for name, info in sorted(ours.items()):
        if name == "@deepseek-ai/dsh-agent-preset" or str(info.get("row_id", "")).startswith("preset-"):
            continue
        ref = std.get(name)
        if ref is None:
            report["skipped"].append({"plugin": name, "reason": "standard 未使用该插件，无法对比"})
            continue
        report["checked"] += 1
        missing = [k for k in ref["config_keys"] if k not in info["config_keys"]]
        if missing:
            report["problems"].append({
                "plugin": name,
                "issue": "缺少 standard 里给过的配置项（很可能其中含必填项）",
                "missing_keys": missing,
                "standard_config": ref["config_raw"],
            })

    ok = not report["problems"]
    report["ok"] = ok
    if args.json or not ok:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("OK  与 standard 对齐：%d 个插件；跳过 %d 个（standard 未使用）" % (
            report["checked"], len(report["skipped"])))
        for s in report["skipped"]:
            print("   skip:", s["plugin"])
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
