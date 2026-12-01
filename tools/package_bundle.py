#!/usr/bin/env python3
"""把 bundle 打包成可分发的 .tgz，并生成安装/升级说明与校验和。

为什么需要：同事不能引用你本机的 `link:` 目录；发给他们必须是**一个文件**（tgz）或一个
可拉取的来源（git / 私有 npm）。同时要明确"升级靠重新安装新版本"，DSH 不会自动升级。

用法：
  python3 tools/package_bundle.py                 # 先跑校验，再打包到 dist/
  python3 tools/package_bundle.py --skip-checks   # 跳过校验（只用于调试）
  python3 tools/package_bundle.py --index-base https://static.example.com/canteen
                                                  # 额外生成插件索引（需要静态 https 托管）

产物：
  dist/canteen-dsh-bundle-<version>.tgz
  dist/INSTALL-<version>.md
  dist/plugin-index.json（可选）
  dist/SHA256SUMS
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BUNDLE = os.path.join(ROOT, "packages", "canteen-bundle")
DIST = os.path.join(ROOT, "dist")


def run(cmd, cwd=ROOT, env=None):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, env=env)


def checks():
    results = []
    for label, cmd in (
        ("组合生成物与真源一致", [sys.executable, "tools/gen_compositions.py", "--check"]),
        ("bundle 内契约/schema 与仓库一致", [sys.executable, "tools/sync_bundle.py", "--check"]),
        ("preset 配置与 standard 对齐", [sys.executable, "tools/check_preset_configs.py"]),
    ):
        proc = run(cmd)
        results.append({"check": label, "ok": proc.returncode == 0,
                        "detail": (proc.stdout or proc.stderr).strip().splitlines()[-1][:160]})
    return results


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="package_bundle")
    parser.add_argument("--out", default=DIST)
    parser.add_argument("--skip-checks", action="store_true")
    parser.add_argument("--index-base", help="静态 https 基础地址，用于生成插件索引")
    args = parser.parse_args(argv)

    pkg = json.load(open(os.path.join(BUNDLE, "package.json"), encoding="utf-8"))
    name, version = pkg["name"], pkg["version"]
    os.makedirs(args.out, exist_ok=True)

    report = {"package": name, "version": version, "checks": [], "artifacts": {}}
    if not args.skip_checks:
        report["checks"] = checks()
        failed = [c for c in report["checks"] if not c["ok"]]
        if failed:
            print(json.dumps({"ok": False, "reason": "校验未通过，拒绝打包", "checks": report["checks"]},
                             ensure_ascii=False, indent=2))
            return 1

    # npm pack 不联网、不执行脚本，只按 files 列表打包
    # 用工作区内的临时 cache：避免命中用户 ~/.npm 里的历史权限问题（root 归属文件）
    cache_dir = os.path.join(args.out, ".npm-cache")
    os.makedirs(cache_dir, exist_ok=True)
    proc = run(["npm", "pack", BUNDLE, "--pack-destination", args.out],
               env={**os.environ, "npm_config_loglevel": "error", "npm_config_cache": cache_dir})
    if proc.returncode != 0:
        print(json.dumps({"ok": False, "reason": "npm pack 失败", "stderr": proc.stderr[-800:]},
                         ensure_ascii=False, indent=2))
        return 1
    tgz_name = proc.stdout.strip().splitlines()[-1]
    tgz = os.path.join(args.out, tgz_name)
    digest = sha256(tgz)
    size_kb = os.path.getsize(tgz) / 1024.0

    install_md = os.path.join(args.out, "INSTALL-%s.md" % version)
    with open(install_md, "w", encoding="utf-8") as fh:
        fh.write("""# 全能餐饮门店Agent 安装 / 升级（v%s）

包：`%s@%s` · SHA256：`%s`

## 一、第一次安装（同事机器）

1. 拿到 `%s`（放到任意本地目录，例如 `~/Downloads/`）。
2. 打开 DSH → **插件** → **安装本地组合包** → 选择该 tgz；
   或命令行：
   ```sh
   dsh plugin --profile desktop add "file:/绝对路径/%s"
   ```
3. 插件列表出现 `@canteen/dsh-bundle` 且已启用 → 新建会话 → 预设选「全能餐饮门店Agent」。

## 二、升级（你发了新版本之后）

DSH **不会自动升级**已安装的插件。新版本必须重新安装一次：

```sh
# 1) 先卸载旧版本（面板里点卸载，或命令行）
dsh plugin --profile desktop remove "%s"
# 2) 再安装新的 tgz
dsh plugin --profile desktop add "file:/绝对路径/%s"
```

面板方式：**插件** → 已安装里的 `@canteen/dsh-bundle` → 卸载 → 再「安装本地组合包」。
升级后**新建会话**才会用上新预设（已有会话保留原组合）。

## 三、数据更新与插件版本无关

分析用的数据快照在 `~/CanteenData/build`，由数据发布者同步；插件升级**不需要**重新发数据。
反之，数据更新也不需要同事重装插件。

## 四、校验

```sh
shasum -a 256 "%s"
# 应等于 %s
```
""" % (version, name, version, digest, tgz_name, tgz_name, name, tgz_name, tgz_name, digest))

    artifacts = {"tgz": os.path.relpath(tgz, ROOT), "install_doc": os.path.relpath(install_md, ROOT),
                 "sha256": digest, "size_kb": round(size_kb, 1)}

    if args.index_base:
        base = args.index_base.rstrip("/")
        index = {
            "format": 1,
            "title": {"zh": "餐饮门店 Agent 插件", "en": "Canteen Agent plugins"},
            "plugins": [{
                "name": name,
                "title": {"zh": "全能餐饮门店Agent", "en": "Canteen Store Agent"},
                "description": {"zh": pkg.get("description", ""), "en": pkg.get("description", "")},
                "author": "内部",
                "versions": [{
                    "version": version,
                    "publishTimestamp": int(dt.datetime.now().timestamp()),
                    "source": {"type": "npm"},
                }],
            }],
        }
        index_path = os.path.join(args.out, "plugin-index.json")
        with open(index_path, "w", encoding="utf-8") as fh:
            json.dump(index, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        artifacts["plugin_index"] = os.path.relpath(index_path, ROOT)
        artifacts["index_note"] = ("索引里的 source.type=npm 需要真的发布到 npm（或私有 registry：%s）。"
                                   "若只发 tgz，请不要分发该索引。" % base)

    sums = os.path.join(args.out, "SHA256SUMS")
    with open(sums, "w", encoding="utf-8") as fh:
        fh.write("%s  %s\n" % (digest, tgz_name))

    report.update({"ok": True, "artifacts": artifacts,
                   "next": "把 tgz + INSTALL-%s.md 发给同事；升级时先卸载再安装新 tgz" % version})
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
