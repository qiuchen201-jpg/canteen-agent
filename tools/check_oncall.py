#!/usr/bin/env python3
"""值班机预检（只读）：把「这台机器能不能可靠地跑定时任务」变成可执行清单。

不修改任何系统设置，只检查并打印修复命令。
用法：python3 tools/check_oncall.py [--json]
"""
import argparse
import datetime as dt
import json
import os
import platform
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

checks = []


def add(level, name, ok_detail, fix=""):
    checks.append({"level": level, "name": name, "detail": ok_detail, "fix": fix})


def run(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


def check_machine():
    host = run(["scutil", "--get", "ComputerName"]) or platform.node()
    add("PASS", "识别值班机", "%s · macOS %s · %s" % (host, platform.mac_ver()[0], platform.machine()))


def check_disks():
    """数据目录的卷类型：ExFAT 无日志，SQLite 在这种卷上断电易损坏。"""
    snapshot_dir = os.environ.get("CANTEEN_SNAPSHOT_DIR")
    repo_vol = "/Volumes/咸鱼"
    target = snapshot_dir or os.path.join(os.path.expanduser("~"), "CanteenData")

    def vol_of(path):
        best = None
        for line in run(["mount"]).splitlines():
            parts = line.split(" on ")
            if len(parts) < 2:
                continue
            mountpoint = parts[1].split(" (")[0]
            if path == mountpoint or path.startswith(mountpoint.rstrip("/") + "/"):
                if best is None or len(mountpoint) > len(best[0]):
                    best = (mountpoint, line)
        return best

    def df_free_gb(path):
        probe = path
        while probe and not os.path.exists(probe):
            parent = os.path.dirname(probe)
            if parent == probe:
                break
            probe = parent
        out = run(["df", "-k", probe]).splitlines()
        if len(out) < 2:
            return None
        parts = out[-1].split()
        try:
            return int(parts[3]) / (1024 ** 2)
        except (IndexError, ValueError):
            return None

    for label, path in (("代码仓库", ROOT), ("数据目录", target)):
        vol = vol_of(path)
        if not vol:
            add("FAIL", "%s 所在卷" % label, "无法识别卷：%s" % path, "检查路径是否在已挂载的磁盘上")
            continue
        mountpoint, line = vol
        fs = "APFS" if "apfs" in line else ("ExFAT" if "exfat" in line.lower() else "其他")
        free = df_free_gb(path)
        avail = "%.0f GB" % free if free is not None else "未知"
        if fs == "ExFAT" and label == "数据目录":
            add("FAIL", "数据目录所在卷 = ExFAT",
                "%s（可用 %s）。ExFAT 无日志、无 POSIX 权限，SQLite 断电易损坏" % (mountpoint, avail),
                "把运行数据放到内置 APFS 卷：在 .env 设 CANTEEN_SNAPSHOT_DIR=$HOME/CanteenData/build")
        elif fs == "ExFAT":
            add("WARN", "%s所在卷 = ExFAT" % label,
                "%s（可用 %s）。代码放这里可跑，但建议日后迁到内置盘（git 在 ExFAT 上无权限位）" % (mountpoint, avail),
                "mv 仓库到 $HOME 下，或保持现状但确保数据目录不在这里")
        else:
            add("PASS", "%s所在卷 = %s" % (label, fs), "%s（可用 %s）" % (mountpoint, avail))

    # 免费空间
    usage = shutil.disk_usage(target if os.path.isdir(target) else os.path.expanduser("~"))
    free_gb = usage.free / (1024 ** 3)
    add("PASS" if free_gb >= 20 else "WARN", "数据目录可用空间",
        "%.1f GB" % free_gb, "" if free_gb >= 20 else "清理空间；快照与看板会持续增长")


def check_power():
    out = run(["pmset", "-g"])
    if not out:
        add("WARN", "电源设置", "pmset 不可读", "")
        return
    keys = {"sleep", "disksleep", "displaysleep", "womp", "autorestart", "standby", "hibernatefile"}
    values = {}
    for line in out.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[0] in keys:
            values[parts[0]] = parts[1]
    sleep = values.get("sleep")
    disksleep = values.get("disksleep")
    womp = values.get("womp")
    autorestart = values.get("autorestart")

    add("PASS" if sleep in ("0", None) else "FAIL", "系统休眠（sleep）",
        "sleep=%s" % sleep,
        "" if sleep in ("0", None) else "sudo pmset -a sleep 0 disksleep 0")
    add("PASS" if disksleep in ("0", None) else "WARN", "磁盘休眠（disksleep）",
        "disksleep=%s" % disksleep, "" if disksleep in ("0", None) else "sudo pmset -a disksleep 0")
    add("PASS" if womp == "1" else "WARN", "网络唤醒（womp）",
        "womp=%s" % womp, "" if womp == "1" else "sudo pmset -a womp 1")
    add("PASS" if autorestart == "1" else "FAIL", "断电恢复后自动重启（autorestart）",
        "autorestart=%s" % (autorestart or "未设置"),
        "" if autorestart == "1" else "sudo pmset -a autorestart 1")


def check_autologin(accept_manual=False):
    user = run(["defaults", "read", "/Library/Preferences/com.apple.loginwindow", "autoLoginUser"])
    fv = run(["fdesetup", "status"])
    fv_on = "On" in fv
    if user:
        add("PASS", "自动登录", "autoLoginUser=%s（FileVault %s）" % (user, "开" if fv_on else "关"))
    elif accept_manual:
        add("WARN", "自动登录（方案 A：已接受人工登录）",
            "未配置。断电重启会停在登录界面，需人工登录一次（FileVault %s）" % ("开" if fv_on else "关"),
            "配合 UPS + 数据过期告警；计划内重启用 sudo fdesetup authrestart")
    else:
        add("FAIL", "自动登录",
            "未配置。断电重启会停在登录界面，所有定时任务停止（FileVault %s）" % ("开" if fv_on else "关"),
            "中文界面路径：系统设置 → 隐私与安全性 → 文件保险箱 → 关闭；重启后到 用户与群组 → 自动登录")


def check_python():
    py = os.environ.get("CANTEEN_PYTHON") or "python3"
    out = run([py, "--version"])
    ok = bool(out)
    add("PASS" if ok else "FAIL", "Python 可用", "%s → %s" % (py, out or "不可用"),
        "" if ok else "安装 Python 3.9+ 或设置 CANTEEN_PYTHON")


def check_snapshot():
    base = os.environ.get("CANTEEN_SNAPSHOT_DIR")
    scope = os.environ.get("CANTEEN_SCOPE") or "all"
    if not base:
        patch = os.path.join(ROOT, "packages", "canteen-bundle", "cordis.patch.yml")
        via_preset = False
        if os.path.exists(patch):
            with open(patch, encoding="utf-8") as fh:
                via_preset = "--snapshot-dir" in fh.read()
        if via_preset:
            add("PASS", "快照路径来源", "组合包用 --snapshot-dir 显式传入（默认 ~/CanteenData/build），无需环境变量")
        else:
            add("WARN", "快照路径来源", "未设置 CANTEEN_SNAPSHOT_DIR，且组合包未传 --snapshot-dir", "重新生成组合包")
        base = os.path.join(os.path.expanduser("~"), "CanteenData", "build")
    manifest = os.path.join(base, scope, "latest.manifest.json")
    if not os.path.exists(manifest):
        add("WARN", "快照存在性", "找不到 %s" % manifest, "先跑一次 etl build 并同步到该目录")
        return
    with open(manifest, encoding="utf-8") as fh:
        doc = json.load(fh)
    built = doc.get("built_at", "")
    age_h = None
    try:
        built_dt = dt.datetime.fromisoformat(built)
        age_h = (dt.datetime.now().astimezone() - built_dt).total_seconds() / 3600.0
    except Exception:  # noqa: BLE001
        pass
    level = "PASS" if age_h is not None and age_h < 36 else "WARN"
    add(level, "快照新鲜度", "%s，构建于 %s（%.1f 小时前）%s" % (
        scope, built, age_h or -1, "，partial" if doc.get("partial") else ""),
        "" if level == "PASS" else "检查 ETL 定时任务是否在跑")
    failed = [r["check"] for r in doc.get("recon", []) if not r.get("passed")]
    add("PASS" if not failed else "FAIL", "对账状态", "失败项：%s" % (failed or "无"),
        "" if not failed else "先解决对账差异再发布")


def check_dsh():
    home = os.environ.get("DSH_HOME") or os.path.expanduser("~/.dsh")
    add("PASS" if os.path.isdir(home) else "WARN", "DSH_HOME", home)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="check_oncall")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--accept-manual-login", action="store_true",
                        help="方案A：已决定保留文件保险箱、接受断电后人工登录（把 FAIL 降为 WARN）")
    args = parser.parse_args(argv)

    check_machine()
    check_disks()
    check_power()
    check_autologin(args.accept_manual_login)
    check_python()
    check_snapshot()
    check_dsh()

    if not args.json:
        for c in checks:
            print("[%s] %-28s %s" % (c["level"], c["name"], c["detail"]))
            if c["fix"] and c["level"] != "PASS":
                print("       修复：%s" % c["fix"])
        failed = [c for c in checks if c["level"] == "FAIL"]
        warned = [c for c in checks if c["level"] == "WARN"]
        print("\n%s  %d 项检查：%d FAIL / %d WARN" % (
            "可上线" if not failed else "暂不可靠", len(checks), len(failed), len(warned)))
    else:
        print(json.dumps({"checks": checks,
                          "failed": [c["name"] for c in checks if c["level"] == "FAIL"]},
                         ensure_ascii=False, indent=2))
    return 0 if not [c for c in checks if c["level"] == "FAIL"] else 1


if __name__ == "__main__":
    sys.exit(main())
