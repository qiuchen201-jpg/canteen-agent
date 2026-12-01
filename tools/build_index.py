#!/usr/bin/env python3
"""生成 DSH 插件索引（plugin index, format 1）。

索引是一个静态 JSON：同事在「插件 → 发现 → 添加索引源」填它的 URL，就能看到版本并一键安装/升级。
两种来源模式：
  npm  —— 发到私有 registry（如内网 Verdaccio）或公共 npm；索引里写 name@version + registry
  git  —— 发到 https git 仓库（如 Gitee 公开仓库）；索引里写 git+<url>.git#<commit>[&path:/目录]

用法：
  # 内网私服（推荐，数据与代码都不出内网）
  python3 tools/build_index.py --mode npm --registry http://192.168.1.71:4873 \
      --base-url http://192.168.1.71:8787 --out dist/index.json

  # Gitee/GitLab 公开仓库
  python3 tools/build_index.py --mode git \
      --git-url https://gitee.com/<账号>/canteen-agent.git --git-commit <40位SHA> --git-path packages/canteen-bundle \
      --base-url https://gitee.com/<账号>/canteen-agent/raw/master/dist --out dist/index.json
"""
import argparse
import base64
import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BUNDLE = os.path.join(ROOT, "packages", "canteen-bundle")

TITLE_ZH = "全能餐饮门店Agent"
TITLE_EN = "Canteen Store Agent"


def icon_data_url(path):
    with open(path, "rb") as fh:
        raw = fh.read()
    if len(raw) > 32 * 1024:
        sys.exit("图标超过 32 KiB，索引会拒绝")
    return "data:image/svg+xml;base64," + base64.b64encode(raw).decode("ascii")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="build_index")
    ap.add_argument("--mode", choices=["npm", "git"], default="npm")
    ap.add_argument("--out", default=os.path.join(ROOT, "dist", "index.json"))
    ap.add_argument("--registry", help="npm 模式的 registry URL（默认公共 npm）")
    ap.add_argument("--git-url", help="git 模式的仓库 URL（https）")
    ap.add_argument("--git-commit", help="git 模式的 40 位 commit")
    ap.add_argument("--git-path", default="packages/canteen-bundle", help="包在仓库中的目录")
    ap.add_argument("--base-url", help="索引所在静态地址前缀（用于图标等相对资源）")
    ap.add_argument("--title", default="餐饮门店 Agent 插件索引")
    args = ap.parse_args(argv)

    pkg = json.load(open(os.path.join(BUNDLE, "package.json"), encoding="utf-8"))
    version = pkg["version"]
    now = int(dt.datetime.now().timestamp())

    if args.mode == "npm":
        source = {"type": "npm"}
        if args.registry:
            source["registry"] = args.registry
    else:
        if not (args.git_url and args.git_commit):
            sys.exit("git 模式需要 --git-url 与 --git-commit")
        if len(args.git_commit) != 40:
            sys.exit("--git-commit 必须是 40 位十六进制 SHA")
        # 索引格式要求 url 是不带 .git 后缀的仓库地址，DSH 安装时会自己拼 .git
        url = args.git_url[:-4] if args.git_url.endswith(".git") else args.git_url
        source = {"type": "git", "url": url, "commit": args.git_commit, "path": args.git_path}

    entry = {
        "name": pkg["name"],
        "title": {"zh": TITLE_ZH, "en": TITLE_EN},
        "description": {"zh": pkg.get("description", ""), "en": pkg.get("description", "")},
        "author": "内部团队",
        "icon": icon_data_url(os.path.join(BUNDLE, "icon.svg")),
        "versions": [{
            "version": version,
            "publishTimestamp": now,
            "source": source,
        }],
    }
    if pkg.get("engines", {}).get("dsh"):
        entry["versions"][0]["engines"] = {"dsh": pkg["engines"]["dsh"]}

    index = {
        "format": 1,
        "title": {"zh": args.title, "en": "Canteen Agent plugin index"},
        "metadata": {"categories": {"agent": {"title": {"zh": "Agent 能力包", "en": "Agent bundle"}}}},
        "plugins": [entry],
    }
    entry["metadata"] = {"category": "agent"}

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(index, fh, ensure_ascii=False, indent=2)
        fh.write("\n")

    problems = []
    if index.get("format") != 1:
        problems.append("format 必须为 1")
    if not index["title"].get("en"):
        problems.append("title.en 必填")
    if not entry["versions"]:
        problems.append("versions 不能为空")
    for v in entry["versions"]:
        if v["source"]["type"] not in ("npm", "git"):
            problems.append("source.type 只能是 npm 或 git")
        if v["source"]["type"] == "git" and not (len(v["source"].get("commit", "")) == 40):
            problems.append("git source 的 commit 必须是 40 位")
    if len(entry["icon"]) > 44 * 1024:
        problems.append("图标 data URL 过大")

    print(json.dumps({
        "ok": not problems,
        "problems": problems,
        "out": os.path.relpath(args.out, ROOT),
        "mode": args.mode,
        "package": pkg["name"],
        "version": version,
        "source": source,
        "install_spec": ("%s@%s" % (pkg["name"], version)) if args.mode == "npm"
                        else "git+%s.git#%s&path:/%s" % (source.get("url"), args.git_commit, args.git_path),
        "index_url_hint": (args.base_url.rstrip("/") + "/index.json") if args.base_url else "(未指定 --base-url)",
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
