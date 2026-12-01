#!/bin/sh
# 值班机一次性初始化（本机 = 咸鱼的 Mac mini）
#
# 做三件事：
#   1. 在【内置 APFS 卷】建数据目录（不要放在 /Volumes/咸鱼，ExFAT 断电易损坏 SQLite）
#   2. 把当前快照与原始数据搬过去（如果还没有）
#   3. 打印要写进 $DSH_HOME/.env 的行
#
# 用法：sh tools/bootstrap_oncall.sh
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DATA_DIR="${CANTEEN_DATA_DIR:-$HOME/CanteenData}"
SNAP_DIR="$DATA_DIR/build"
RAW_DIR="$DATA_DIR/raw"
PY="${CANTEEN_PYTHON:-python3}"

echo "==> 数据目录：$DATA_DIR"
mkdir -p "$SNAP_DIR" "$RAW_DIR" "$DATA_DIR/dashboards" "$DATA_DIR/reports" "$DATA_DIR/logs" "$DATA_DIR/state"

# 1. 原始数据（如果仓库里有样例且目标为空，先拷样例，便于自测）
if [ ! -d "$RAW_DIR/pos" ] && [ -d "$ROOT/data/sample/raw/pos" ]; then
  echo "==> 拷贝样例原始数据（仅用于自测，真实数据由取数插件写入）"
  cp -R "$ROOT/data/sample/raw/." "$RAW_DIR/"
fi

# 2. 构建快照到 APFS 卷
if [ -d "$RAW_DIR/pos" ]; then
  echo "==> 构建快照到 $SNAP_DIR"
  "$PY" "$ROOT/packages/canteen-bundle/py/etl.py" build --raw "$RAW_DIR" --out "$SNAP_DIR" > "$DATA_DIR/logs/build-$(date +%Y%m%d-%H%M%S).json" || {
    echo "!! 构建失败，最近一次日志："; ls -t "$DATA_DIR/logs" | head -1 | xargs -I{} cat "$DATA_DIR/logs/{}"; exit 1; }
fi

# 3. 校验数据的确落在 APFS 上
VOL="$(df "$SNAP_DIR" | tail -1 | awk '{print $1}')"
FS="$(diskutil info "$VOL" 2>/dev/null | awk -F: '/File System Personality/{gsub(/^ +/,"",$2); print $2}')"
echo "==> 数据卷：$VOL（$FS）"
case "$FS" in
  *APFS*) : ;;
  *) echo "!! 警告：数据目录不在 APFS 上，请改到内置盘";;
esac

echo
echo "================ 把下面几行写进 \$DSH_HOME/.env（chmod 600） ================"
cat <<EOF
CANTEEN_SNAPSHOT_DIR=$SNAP_DIR
CANTEEN_SCOPE=all
CANTEEN_PYTHON=$PY
CANTEEN_RAW_DIR=$RAW_DIR
CANTEEN_DATA_DIR=$DATA_DIR
EOF
echo "=========================================================================="
echo
echo "==> 预检："
"$PY" "$ROOT/tools/check_oncall.py" || true
