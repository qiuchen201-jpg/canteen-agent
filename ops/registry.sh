#!/bin/sh
# 内网私服（Verdaccio）+ 静态索引托管：一键管理脚本
#
# 为什么要跑在这台 Mac mini：没有云服务器，同事在同一局域网；
# GitHub 在本网络不可达，Gitee 可用但会把代码公开——内网私服能让代码和数据都不出内网。
#
# 用法：
#   sh ops/registry.sh start          # 启动 Verdaccio(4873) + 静态索引(8787)
#   sh ops/registry.sh status
#   sh ops/registry.sh publish        # 把 packages/canteen-bundle 发布到本机私服
#   sh ops/registry.sh stop
#
# 目录：
#   ~/CanteenData/registry/storage    Verdaccio 存储
#   ~/CanteenData/registry/logs       日志
#   dist/                             索引与 tgz（静态托管目录）
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REG_HOME="${CANTEEN_REGISTRY_HOME:-$HOME/CanteenData/registry}"
STORAGE="$REG_HOME/storage"
LOGS="$REG_HOME/logs"
CONF="$REG_HOME/config.yaml"
PORT_REG="${CANTEEN_REGISTRY_PORT:-4873}"
PORT_IDX="${CANTEEN_INDEX_PORT:-8787}"
NPM="${CANTEEN_NPM:-npm}"
# npx/npm 用的 cache 放到私服目录，避开 ~/.npm 的历史权限问题
export npm_config_cache="$REG_HOME/npm-cache"

lan_ip() {
  for i in en1 en0 en2; do
    ip=$(ipconfig getifaddr "$i" 2>/dev/null || true)
    [ -n "${ip:-}" ] && { echo "$ip"; return; }
  done
  echo 127.0.0.1
}

mkdir -p "$STORAGE" "$LOGS" "$ROOT/dist"

write_conf() {
  cat > "$CONF" <<EOF
# Verdaccio：仅内网、无鉴权（同事在同一局域网）
storage: $STORAGE
listen: 0.0.0.0:$PORT_REG
max_body_size: 20mb
uplinks: {}
log: { type: stdout, format: pretty, level: warn }
packages:
  '@canteen/*':
    access: \$all
    publish: \$all
    unpublish: \$all
EOF
}

is_up() { nc -z 127.0.0.1 "$1" 2>/dev/null; }

case "${1:-status}" in
  start)
    write_conf
    if ! is_up "$PORT_REG"; then
      echo "==> 启动 Verdaccio :${PORT_REG}（首次会下载，稍等）"
      nohup npx --yes verdaccio@6 --config "$CONF" > "$LOGS/verdaccio.log" 2>&1 &
      echo $! > "$REG_HOME/verdaccio.pid"
    fi
    if ! is_up "$PORT_IDX"; then
      echo "==> 启动静态索引 :${PORT_IDX}（目录 dist/）"
      nohup /usr/bin/python3 -m http.server "$PORT_IDX" --bind 0.0.0.0 --directory "$ROOT/dist" \
        > "$LOGS/index.log" 2>&1 &
      echo $! > "$REG_HOME/index.pid"
    fi
    sleep 2
    is_up "$PORT_REG" && echo "registry: http://$(lan_ip):$PORT_REG  ✅" || { echo "registry 启动失败，看 $LOGS/verdaccio.log"; tail -5 "$LOGS/verdaccio.log" 2>/dev/null || true; }
    is_up "$PORT_IDX" && echo "index   : http://$(lan_ip):$PORT_IDX/index.json  ✅" || echo "index 启动失败，看 $LOGS/index.log"
    ;;
  status)
    is_up "$PORT_REG" && echo "registry :$PORT_REG 运行中" || echo "registry :$PORT_REG 未运行"
    is_up "$PORT_IDX" && echo "index    :$PORT_IDX 运行中" || echo "index    :$PORT_IDX 未运行"
    ;;
  publish)
    write_conf
    is_up "$PORT_REG" || { echo "私服没起，先跑：sh ops/registry.sh start"; exit 1; }
    VERSION="$(/usr/bin/python3 -c "import json;print(json.load(open('$ROOT/packages/canteen-bundle/package.json'))['version'])")"
    echo "==> 发布 @canteen/dsh-bundle@$VERSION 到本机私服"
    ( cd "$ROOT/packages/canteen-bundle" && "$NPM" publish --registry "http://127.0.0.1:$PORT_REG" ) || {
      echo "!! 发布失败。若提示需要登录，先执行一次："
      echo "   npm adduser --registry http://127.0.0.1:$PORT_REG   # 随便填用户名/密码/邮箱"
      exit 1; }
    echo "==> 生成插件索引"
    /usr/bin/python3 "$ROOT/tools/build_index.py" --mode npm \
      --registry "http://$(lan_ip):$PORT_REG" \
      --base-url "http://$(lan_ip):$PORT_IDX" \
      --out "$ROOT/dist/index.json"
    ;;
  stop)
    for f in verdaccio.pid index.pid; do
      [ -f "$REG_HOME/$f" ] && kill "$(cat "$REG_HOME/$f")" 2>/dev/null || true
      rm -f "$REG_HOME/$f"
    done
    echo "已停止（若仍占用端口，手动 kill 对应进程）"
    ;;
  *) echo "用法: sh ops/registry.sh {start|status|publish|stop}"; exit 2;;
esac
