#!/bin/sh
# 发布到 Gitee 公开仓库（git 源插件索引路线）
#
# 做法：代码推上去 → 生成 index.json（指向该 commit）→ 把 index.json 也推上去。
# 同事的索引源填：https://gitee.com/<账号>/<仓库>/raw/master/index.json
#
# 前置（一次性）：
#   git init                                            # 本脚本也会自动 init
#   git remote add origin https://gitee.com/<账号>/<仓库>.git
#
# 用法：
#   sh ops/git-release.sh "修复月度报表税费行"
#   sh ops/git-release.sh --remote https://github.com/<账号>/<仓库>.git "首个版本"   # 顺便加远程
#   sh ops/git-release.sh --dry-run                                                  # 只看会做什么
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

REMOTE_INPUT=""
DRY_RUN=""
MSG=""
while [ $# -gt 0 ]; do
  case "$1" in
    --remote) REMOTE_INPUT="$2"; shift 2 ;;
    --remote=*) REMOTE_INPUT="${1#--remote=}"; shift ;;
    --dry-run) DRY_RUN="1"; shift ;;
    *) MSG="$1"; shift ;;
  esac
done
MSG="${MSG:-release}"
VERSION="$(/usr/bin/python3 -c "import json;print(json.load(open('packages/canteen-bundle/package.json'))['version'])")"
echo "==> 发布版本：$VERSION"

echo "==> 1/5 验收 + 隐私门禁"
/usr/bin/python3 tools/verify_m0.py >/dev/null || { echo "!! 验收未通过，先修再发"; /usr/bin/python3 tools/verify_m0.py | tail -20; exit 1; }
echo "    验收通过"
/usr/bin/python3 tools/check_public_repo.py >/dev/null || {
  echo "!! 公开仓库门禁未通过：发现真实业务数据/禁词，拒绝发布"
  /usr/bin/python3 tools/check_public_repo.py | tail -30
  exit 1; }
echo "    隐私门禁通过（无门店名/真实金额/敏感目录）"

echo "==> 2/5 准备仓库"
git rev-parse --is-inside-work-tree >/dev/null 2>&1 || { git init -q; echo "    已 git init"; }
if ! git remote get-url origin >/dev/null 2>&1; then
  if [ -n "$REMOTE_INPUT" ]; then
    git remote add origin "$REMOTE_INPUT"
    echo "    已添加 origin: $REMOTE_INPUT"
  else
    echo "!! 还没有 origin 远程。先在 GitHub 建一个**公开**仓库，然后二选一："
    echo "   ① git remote add origin https://github.com/<你的账号>/canteen-agent.git"
    echo "   ② sh ops/git-release.sh --remote https://github.com/<你的账号>/canteen-agent.git \"首个版本\""
    echo "   注意：GitHub 仓库要先在网页上创建（Public，且不要勾 README），否则推送会 404。"
    exit 1
  fi
fi
REMOTE_URL="$(git remote get-url origin)"
# 兼容 SSH 形态：git@github.com:user/repo.git → https://github.com/user/repo
case "$REMOTE_URL" in
  git@github.com:*) REMOTE_URL="https://github.com/${REMOTE_URL#git@github.com:}" ;;
  # SSH over 443：ssh://git@ssh.github.com:443/<owner>/<repo>.git
  ssh://git@ssh.github.com:*/*)
    _p="${REMOTE_URL#ssh://git@ssh.github.com:}"; _p="${_p#*/}"
    REMOTE_URL="https://github.com/$_p" ;;
  ssh://git@github.com/*) REMOTE_URL="https://github.com/${REMOTE_URL#ssh://git@github.com/}" ;;
  git@gitee.com:*) REMOTE_URL="https://gitee.com/${REMOTE_URL#git@gitee.com:}" ;;
esac
REMOTE_URL="${REMOTE_URL%.git}"
OWNER="$(echo "$REMOTE_URL" | sed -E 's|https://[^/]+/([^/]+)/(.+)|\1|')"
REPO="$(echo "$REMOTE_URL" | sed -E 's|https://[^/]+/([^/]+)/(.+)|\2|')"
BRANCH="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo main)"

# 索引地址：GitHub Pages（github.io 在墙内可达；raw.githubusercontent 不可达，别用 raw）
case "$REPO" in
  "$OWNER.github.io") INDEX_URL="https://$OWNER.github.io/index.json" ;;
  *) INDEX_URL="https://$OWNER.github.io/$REPO/index.json" ;;
esac

if [ -n "$DRY_RUN" ]; then
  echo
  echo "================ dry-run（未做任何改动）================"
  echo "版本      : v$VERSION"
  echo "仓库      : $REMOTE_URL"
  echo "分支      : $BRANCH"
  echo "索引地址  : $INDEX_URL"
  echo "待提交文件: $(git status --porcelain | wc -l | tr -d ' ') 个变更"
  echo "本地 HEAD : $(git rev-parse --short HEAD)"
  echo "======================================================"
  exit 0
fi

echo "==> 3/5 提交代码"
git add -A
if git diff --cached --quiet; then
  echo "    没有变更需要提交"
else
  git commit -q -m "release v$VERSION: $MSG"
  echo "    已提交：$(git rev-parse --short HEAD)"
fi
COMMIT="$(git rev-parse HEAD)"
git tag -f "v$VERSION" >/dev/null

echo "==> 4/5 推送代码与标签"
git push -q origin HEAD || {
  echo "!! push 失败。国内网络常见原因是 HTTPS 上行超时，按这个顺序试："
  echo "   ① 改用 SSH over 443（不用代理、不用新账号）："
  echo "      git remote set-url origin ssh://git@ssh.github.com:443/$OWNER/$REPO.git"
  echo "      （前提：已 ssh-keygen 并把公钥加到 GitHub → Settings → SSH and GPG keys）"
  echo "   ② 用代理后再推（export HTTPS_PROXY=http://127.0.0.1:<端口>）"
  echo "   ③ 换成 Gitee 仓库（国内原生，raw 也可访问）"
  exit 1
}
git push -q -f origin "v$VERSION" || true
echo "    已推送 HEAD=$COMMIT"

echo "==> 5/5 生成并推送索引"
/usr/bin/python3 tools/build_index.py --mode git \
  --git-url "$REMOTE_URL" --git-commit "$COMMIT" \
  --base-url "https://$OWNER.github.io/$REPO" \
  --out index.json >/dev/null
git add -f index.json
git commit -q -m "index: v$VERSION -> ${COMMIT%????????????????????????}" || true
git push -q origin HEAD || { echo "!! 索引推送失败"; exit 1; }

echo
echo "================ 完成 ================"
echo "仓库      : $REMOTE_URL"
echo "版本      : v$VERSION (commit ${COMMIT%????????????????????????})"
echo "索引地址  : $INDEX_URL"
echo
echo "⚠️ 首次发布需在 GitHub 仓库里开启 Pages："
echo "   Settings → Pages → Source: Deploy from a branch → Branch: $BRANCH / (root) → Save"
echo "   开启后等 1–2 分钟，再用浏览器打开上面的索引地址确认能看到 JSON。"
echo
echo "同事首次安装：插件 → 打开「自定义插件索引」→ 发现 → 添加索引源 → 填上面的地址"
echo "同事升级    ：发现页看到「有新版本」→ 点安装 → 新建会话"
echo "====================================="
