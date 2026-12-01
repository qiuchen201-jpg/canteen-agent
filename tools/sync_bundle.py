#!/usr/bin/env python3
"""把仓库根的 contracts/ 与 schema/ 同步进 bundle，使其成为自包含的安装包。

为什么需要：同事装的是 bundle 包，Python 侧用 common.repo_root() 从 py/ 向上找
`contracts/`；如果 bundle 里没有这两份目录，装完就会找不到契约与口径字典。

用法：
  python3 tools/sync_bundle.py           # 同步
  python3 tools/sync_bundle.py --check   # 只检查是否一致（CI 用）
"""
import argparse
import filecmp
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BUNDLE = os.path.join(ROOT, "packages", "canteen-bundle")
DIRS = ["contracts", "schema"]
SKIP = {".DS_Store"}


def iter_files(base):
    for dirpath, _dirnames, filenames in os.walk(base):
        for name in sorted(filenames):
            if name in SKIP or name.startswith("._"):
                continue
            full = os.path.join(dirpath, name)
            yield os.path.relpath(full, base)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="sync_bundle")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)

    problems = []
    copied = []
    for name in DIRS:
        src_root = os.path.join(ROOT, name)
        dst_root = os.path.join(BUNDLE, name)
        if not os.path.isdir(src_root):
            problems.append("missing source dir: %s" % name)
            continue
        for rel in iter_files(src_root):
            src = os.path.join(src_root, rel)
            dst = os.path.join(dst_root, rel)
            if args.check:
                if not os.path.exists(dst) or not filecmp.cmp(src, dst, shallow=False):
                    problems.append("%s/%s: out-of-date" % (name, rel))
            else:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copyfile(src, dst)
                copied.append("%s/%s" % (name, rel))
        # 检查多余文件（源头删除但 bundle 里还留着）
        if os.path.isdir(dst_root):
            for rel in iter_files(dst_root):
                if not os.path.exists(os.path.join(src_root, rel)):
                    problems.append("%s/%s: extra file in bundle" % (name, rel))

    print(json.dumps({
        "ok": not problems,
        "mode": "check" if args.check else "sync",
        "copied": 0 if args.check else len(copied),
        "files": [] if args.check else copied,
        "problems": problems,
    }, ensure_ascii=False, indent=2))
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
