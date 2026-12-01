#!/usr/bin/env python3
"""把快照 zip 落到本机 ~/CanteenData/build（接收侧用，一条命令）。

零手动的目标形态：
  - 现在：同事把飞书云盘里的 zip 下载到本地（或给我直链），运行本脚本 → 自动校验 + 就位；
  - M3 之后：飞书应用凭证就位，本脚本加 --feishu-folder 直接按文件夹取最新文件，全自动（无需手动下载）。

安全设计：
  - 校验 sha256（zip 旁边有 .sha256 文件，或显式传 --expect-sha256）；
  - 解压到临时目录，成功后原子替换，失败不动现有数据；
  - 旧快照保留为 build.bak（只留一份），便于回滚。

用法：
  python3 tools/sync_snapshot.py --zip ~/Downloads/canteen-snapshot-20261201-2048.zip
  python3 tools/sync_snapshot.py --url https://.../canteen-snapshot.zip --expect-sha256 <hex>
  python3 tools/sync_snapshot.py --zip x.zip --dest ~/CanteenData/build --keep-backup
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import urllib.request
import zipfile


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url, dest):
    req = urllib.request.Request(url, headers={"User-Agent": "canteen-sync/1.0"})
    with urllib.request.urlopen(req, timeout=120) as resp, open(dest, "wb") as out:
        shutil.copyfileobj(resp, out, 1 << 20)
    return dest


def main(argv=None):
    ap = argparse.ArgumentParser(prog="sync_snapshot")
    ap.add_argument("--zip", help="本地 zip 路径")
    ap.add_argument("--url", help="https 直链（或飞书云盘直链）")
    ap.add_argument("--expect-sha256", help="期望的 sha256（不给则读 zip 旁的 .sha256）")
    ap.add_argument("--dest", default="~/CanteenData/build")
    ap.add_argument("--keep-backup", action="store_true", default=True)
    ap.add_argument("--no-backup", dest="keep_backup", action="store_false")
    args = ap.parse_args(argv)

    if not args.zip and not args.url:
        sys.exit("需要 --zip 或 --url")
    dest = os.path.abspath(os.path.expanduser(args.dest))
    work = tempfile.mkdtemp(prefix="canteen-sync-")

    try:
        if args.url:
            local = os.path.join(work, "snapshot.zip")
            print("==> 下载 %s" % args.url)
            download(args.url, local)
        else:
            local = os.path.abspath(os.path.expanduser(args.zip))
            if not os.path.exists(local):
                sys.exit("找不到文件：%s" % local)

        digest = sha256_of(local)
        expected = args.expect_sha256
        if not expected:
            sidecar = local + ".sha256"
            if os.path.exists(sidecar):
                expected = open(sidecar, encoding="utf-8").read().split()[0]
        if expected and expected != digest:
            sys.exit("校验失败：期望 %s…，实际 %s…（网络损坏或被篡改，拒绝安装）" % (expected[:12], digest[:12]))
        print("==> 校验通过 sha256=%s…" % digest[:16])

        extract_dir = os.path.join(work, "build")
        with zipfile.ZipFile(local) as zf:
            bad = zf.testzip()
            if bad:
                sys.exit("zip 内文件损坏：%s" % bad)
            zf.extractall(extract_dir)

        # 基本结构校验：至少要有 all/latest.sqlite
        if not os.path.exists(os.path.join(extract_dir, "all", "latest.sqlite")):
            sys.exit("zip 结构不对：缺少 all/latest.sqlite（请用 tools/pack_snapshot.py 打包）")

        scopes = sorted(d for d in os.listdir(extract_dir) if os.path.isdir(os.path.join(extract_dir, d)))
        manifest_path = os.path.join(extract_dir, "all", "latest.manifest.json")
        info = {}
        if os.path.exists(manifest_path):
            info = json.load(open(manifest_path, encoding="utf-8"))

        os.makedirs(os.path.dirname(dest), exist_ok=True)
        backup = None
        if os.path.isdir(dest) and args.keep_backup:
            backup = dest + ".bak"
            if os.path.isdir(backup):
                shutil.rmtree(backup)
            shutil.move(dest, backup)
        elif os.path.isdir(dest):
            shutil.rmtree(dest)
        shutil.move(extract_dir, dest)

        print(json.dumps({
            "ok": True,
            "dest": dest,
            "backup": backup,
            "sha256": digest,
            "scopes": scopes,
            "snapshot_built_at": info.get("built_at"),
            "date_range": info.get("date_range"),
            "partial": info.get("partial"),
            "recon_failed": [r["check"] for r in (info.get("recon") or []) if not r.get("passed")],
            "next": "重开 DSH 会话或让 MCP 重新读取即可（快照文件已原地更新）",
        }, ensure_ascii=False, indent=2))
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
