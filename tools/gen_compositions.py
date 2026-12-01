#!/usr/bin/env python3
"""从 config/capabilities.json 生成两份 DSH 组合：

1. packages/canteen-bundle/cordis.patch.yml  —— Desktop 用的 Agent Preset 声明
2. config/canteen.headless.yml               —— 无头（飞书桥接/脚本）用的 profile patch

同时校验两份产物里「技能目录 / MCP 条目 / persona」完全一致，防止本地与飞书答得不一样。

用法：python3 tools/gen_compositions.py [--check]
  --check 只校验产物是否与真源一致（CI 用），不写文件。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CAPABILITIES = os.path.join(ROOT, "config", "capabilities.json")
BUNDLE_PATCH = os.path.join(ROOT, "packages", "canteen-bundle", "cordis.patch.yml")
HEADLESS_PATCH = os.path.join(ROOT, "config", "canteen.headless.yml")

PKG = "@canteen/dsh-bundle"


def bundle_dir_expr(*parts):
    """在 Loader 里可求值的表达式：得到 bundle 的安装目录，再拼子路径。

    为什么不用 createRequire(...).resolve('@canteen/dsh-bundle/package.json')：
    当 bundle 以 `file:`/软链方式安装（开发期、内网安装都常见）时，baseUrl 解析出的真实
    路径不一定能沿目录树找到该包，createRequire 可能 MODULE_NOT_FOUND，导致 preset 激活失败。
    这里改为对 baseUrl 做纯字符串求 dirname：无论 baseUrl 是 file:// URL、带 %20 的 URL
    还是普通路径，都能稳定得到 patch 文件所在目录（即 bundle 根）。
    仍然保留 CANTEEN_BUNDLE_DIR 作为显式逃生口。
    """
    joined = ", ".join("'%s'" % p for p in parts)
    # 故意不使用正则与反斜杠：表达式最终会被写成 YAML 双引号标量，反斜杠会引入转义问题。
    base = (
        "process.env.CANTEEN_BUNDLE_DIR ?? "
        "process.getBuiltinModule('node:path').dirname(decodeURIComponent("
        "String(baseUrl).startsWith('file:') ? String(baseUrl).slice(7) : String(baseUrl)))"
    )
    return "!!js \"process.getBuiltinModule('node:path').join(%s, %s)\"" % (base, joined)


def yaml_block(lines, indent):
    pad = " " * indent
    return "\n".join(pad + line if line else "" for line in lines)


def persona_block(cap, indent):
    return yaml_block(cap["persona"], indent)


def tool_rows(cap, indent, skip_ids=()):
    """把 tools 声明渲染成 preset 子插件行。"""
    pad = " " * indent
    out = []
    for tool in cap["tools"]:
        if tool["id"] in skip_ids:
            continue
        out.append("%s- id: %s" % (pad, tool["id"]))
        out.append("%s  name: '%s'" % (pad, tool["name"]))
        if tool.get("config"):
            out.append("%s  config:" % pad)
            for key, value in tool["config"].items():
                out.append("%s    %s: %s" % (pad, key, json.dumps(value) if not isinstance(value, str) else value))
    return out


def mcp_row(cap, indent):
    """Host 层的 canteen-data MCP 行。

    为什么用 /bin/sh 启动器，而不是在 args 里写 `!!js` 拼路径：
    - `!!js` 的 baseUrl 在 bundle patch 里的确切取值不可控（file:// URL / 目录 / 相对路径都可能），
      一旦算错就是 "server is disconnected"，且没有任何日志。
    - 启动器按「环境变量 → profile 里的包目录 → 全 profile 通配」顺序找 bundle，
      找不到时把诊断写进 ~/CanteenData/logs/mcp-boot-error.log，而不是静默失败。
    """
    pad = " " * indent
    mcp = cap["mcp"]
    script = [
        'SNAP="${CANTEEN_SNAPSHOT_DIR:-$HOME/CanteenData/build}"',
        'SCOPE="${CANTEEN_SCOPE:-all}"',
        'PY="${CANTEEN_PYTHON:-/usr/bin/python3}"',
        'set -- "$CANTEEN_BUNDLE_DIR"',
        'set -- "$@" "$DSH_PROFILE_DIR/node_modules/@canteen/dsh-bundle"',
        'set -- "$@" "$HOME/.dsh/node_modules/@canteen/dsh-bundle"',
        'for d in "$HOME"/.dsh/profiles/*/node_modules/@canteen/dsh-bundle; do set -- "$@" "$d"; done',
        'for d in "$@"; do',
        '  if [ -n "$d" ] && [ -f "$d/py/data_mcp.py" ]; then',
        '    exec "$PY" "$d/py/data_mcp.py" --snapshot-dir "$SNAP" --scope "$SCOPE"',
        '  fi',
        'done',
        'mkdir -p "$HOME/CanteenData/logs" 2>/dev/null || true',
        '{',
        '  echo "=== $(date) canteen-data-mcp: bundle not found ==="',
        '  echo "HOME=$HOME"',
        '  echo "CANTEEN_BUNDLE_DIR=$CANTEEN_BUNDLE_DIR"',
        '  echo "DSH_PROFILE_DIR=$DSH_PROFILE_DIR"',
        '  echo "PATH=$PATH"',
        '  echo "python=$PY ($("$PY" --version 2>&1 || echo missing))"',
        '  ls -d "$HOME"/.dsh/profiles/*/node_modules/@canteen/* 2>/dev/null || true',
        '} >> "$HOME/CanteenData/logs/mcp-boot-error.log" 2>&1',
        'echo "canteen-data-mcp: bundle not found" >&2',
        'exit 1',
    ]
    lines = [
        "%s- id: mcp-canteen-data" % pad,
        "%s  name: '@deepseek-ai/dsh-mcp-client'" % pad,
        "%s  config:" % pad,
        "%s    serverName: %s" % (pad, mcp["server_name"]),
        "%s    transport: stdio" % pad,
        "%s    command: /bin/sh" % pad,
        "%s    args:" % pad,
        "%s      - '-c'" % pad,
        "%s      - |-" % pad,
    ]
    for line in script:
        lines.append("%s        %s" % (pad, line))
    lines.extend([
        "%s    startupTimeoutMs: %d" % (pad, mcp["startup_timeout_ms"]),
        "%s    toolCallTimeoutMs: %d" % (pad, mcp["tool_call_timeout_ms"]),
        # Python 侧缺失时不要让整个 profile 激活失败：工具列表照常出现，调用时报可操作错误
        "%s    failOnStartupError: false" % pad,
    ])
    return lines


def render_bundle_patch(cap):
    preset = cap["preset"]
    lines = [
        "# 本文件由 tools/gen_compositions.py 从 config/capabilities.json 生成，请勿手改。",
        "# Desktop 侧两件事：",
        "#   1) 在 Host 层挂 canteen-data MCP（它提供 MCP 服务、被 Host 的 mcp-resources 消费，",
        "#      放进 preset 作用域会因“服务跨 realm”导致 preset 激活失败）",
        "#   2) 插入 Agent Preset 声明；新会话在预设列表里选「%s」" % preset["name"],
        "- insert:",
    ]
    # MCP 放 Host 层：所有 preset 共享同一台数据服务
    lines.extend(mcp_row(cap, 4))
    lines.extend([
        "    - id: preset-%s" % preset["id"],
        "      name: '@deepseek-ai/dsh-agent-preset'",
        "      config:",
        "        id: %s" % preset["id"],
        "        name: %s" % preset["name"],
        "        description: %s" % preset["description"],
        "        order: %d" % preset["order"],
        "        plugins:",
        "          - id: persona",
        "            name: '@deepseek-ai/dsh-persona'",
        "            config:",
        "              prefix: |-",
        persona_block(cap, 16),
        "          - id: skill-filesystem",
        "            name: '@deepseek-ai/dsh-skill-filesystem'",
        "            config:",
        "              customSkillDirs:",
        "                - %s" % bundle_dir_expr(cap["skills_dir"]),
    ])
    lines.extend(tool_rows(cap, 10))
    if cap.get("include_compaction_group"):
        # 逐字照抄 dsh-web-app 的 standard preset：隔离组 + 三个压缩相关插件
        lines.extend([
            "          - id: compaction",
            "            name: cordis:group",
            "            group: true",
            "            isolate:",
            "              compaction: true",
            "              toolResultPruner: true",
            "            config:",
            "              - id: compaction-basic",
            "                name: '@deepseek-ai/dsh-compaction-basic'",
            "              - id: command-compact",
            "                name: '@deepseek-ai/dsh-command-compact'",
            "              - id: tool-result-pruner",
            "                name: '@deepseek-ai/dsh-compaction-tool-result-pruner'",
            "                config:",
            "                  thresholdChars: 8192",
            "                  headChars: 4096",
            "                  tailChars: 1024",
        ])
    return "\n".join(lines) + "\n"


def render_headless_patch(cap):
    lines = [
        "# 本文件由 tools/gen_compositions.py 从 config/capabilities.json 生成，请勿手改。",
        "# 无头侧（飞书桥接 / 定时任务）用法：",
        "#   dsh --profile headless --patch config/canteen.headless.yml --json -",
        "# 说明：headless 基于 dsh-base，工具已由 base 提供；此处只补 persona、技能目录与 MCP。",
        "- id: skill-filesystem",
        "  config:",
        "    customSkillDirs:",
        "      - %s" % bundle_dir_expr(cap["skills_dir"]),
        "- insert:",
        "    - id: persona",
        "      name: '@deepseek-ai/dsh-persona'",
        "      config:",
        "        prefix: |-",
    ]
    lines.append(persona_block(cap, 10))
    lines.extend(mcp_row(cap, 4))
    return "\n".join(lines) + "\n"


def parity_report(cap, bundle_text, headless_text):
    """粗粒度一致性检查：技能目录、MCP serverName、persona 首行必须两边一致。"""
    problems = []
    persona_first = next(line for line in cap["persona"] if line.strip())
    for label, text in (("bundle", bundle_text), ("headless", headless_text)):
        if cap["skills_dir"] not in text:
            problems.append("%s: 缺少技能目录引用" % label)
        if "serverName: %s" % cap["mcp"]["server_name"] not in text:
            problems.append("%s: 缺少 MCP serverName" % label)
        if persona_first not in text:
            problems.append("%s: persona 首行不一致" % label)
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(prog="gen_compositions")
    parser.add_argument("--check", action="store_true", help="只校验，不写文件")
    args = parser.parse_args(argv)

    with open(CAPABILITIES, "r", encoding="utf-8") as fh:
        cap = json.load(fh)

    bundle_text = render_bundle_patch(cap)
    headless_text = render_headless_patch(cap)
    problems = parity_report(cap, bundle_text, headless_text)
    if problems:
        print(json.dumps({"ok": False, "parity_problems": problems}, ensure_ascii=False, indent=2))
        return 1

    if args.check:
        stale = []
        for path, text in ((BUNDLE_PATCH, bundle_text), (HEADLESS_PATCH, headless_text)):
            if not os.path.exists(path):
                stale.append(os.path.relpath(path, ROOT) + ": missing")
            else:
                with open(path, "r", encoding="utf-8") as fh:
                    if fh.read() != text:
                        stale.append(os.path.relpath(path, ROOT) + ": out-of-date")
        print(json.dumps({"ok": not stale, "stale": stale}, ensure_ascii=False, indent=2))
        return 0 if not stale else 1

    for path, text in ((BUNDLE_PATCH, bundle_text), (HEADLESS_PATCH, headless_text)):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)

    print(json.dumps({
        "ok": True,
        "written": [os.path.relpath(BUNDLE_PATCH, ROOT), os.path.relpath(HEADLESS_PATCH, ROOT)],
        "parity": "ok",
        "skills_dir": cap["skills_dir"],
        "mcp": cap["mcp"]["server_name"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
