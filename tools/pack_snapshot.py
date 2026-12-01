#!/usr/bin/env python3
"""把当前快照打包成可传输的 zip（发布侧用）。

产物：dist/snapshot/canteen-snapshot-<yyyymmdd-HHMM>.zip + 同名 .sha256 + _latest.json
发布侧拿到 zip 后放进**飞书云盘**的一个文件夹（或任何 https 直链位置），接收侧用
tools/sync_snapshot.py 一键取用。

用法：
  # 打包当前 data/build（全部分片）
  python3 tools/pack_snapshot.py

  # 打包指定目录
  python3 tools/pack_snapshot.py --src ~/CanteenData/build --out dist/snapshot
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="pack_snapshot")
    ap.add_argument("--src", default=os.path.join(ROOT, "data", "build"))
    ap.add_argument("--out", default=os.path.join(ROOT, "dist", "snapshot"))
    ap.add_argument("--name")
    args = ap.parse_args(argv)

    src = os.path.abspath(os.path.expanduser(args.src))
    out = os.path.abspath(os.path.expanduser(args.out))
    if not os.path.isdir(src):
        sys.exit("找不到快照目录：%s（先跑 etl build）" % src)
    os.makedirs(out, exist_ok=True)

    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
    name = args.name or "canteen-snapshot-%s.zip" % stamp
    zip_path = os.path.join(out, name)

    # 只打 all 与各门店分片的 sqlite + manifest，跳过临时文件
    scopes, files = [], 0
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for scope in sorted(os.listdir(src)):
            scope_dir = os.path.join(src, scope)
            if not os.path.isdir(scope_dir):
                continue
            scopes.append(scope)
            for fn in sorted(os.listdir(scope_dir)):
                if fn.startswith(".") or fn.endswith(".tmp"):
                    continue
                if not (fn.endswith(".sqlite") or fn.endswith(".json")):
                    continue
                zf.write(os.path.join(scope_dir, fn), arcname="%s/%s" % (scope, fn))
                files += 1

    digest = sha256_of(zip_path)
    size_mb = os.path.getsize(zip_path) / (1024 ** 2)

    meta = {
        "file": name,
        "sha256": digest,
        "size_mb": round(size_mb, 2),
        "packed_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "scopes": scopes,
        "entries": files,
        "unpack_to": "~/CanteenData/build",
        "how_to_use": "把 zip 放进飞书云盘共享文件夹；同事运行 tools/sync_snapshot.py 指向该文件",
    }
    with open(zip_path + ".sha256", "w", encoding="utf-8") as fh:
        fh.write("%s  %s\n" % (digest, name))
    with open(os.path.join(out, "_latest.json"), "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=2)
        fh.write("\n")

    print(json.dumps({"ok": True, "zip": os.path.relpath(zip_path, ROOT), **meta}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
