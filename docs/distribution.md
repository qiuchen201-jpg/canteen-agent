# 分发通道：插件索引（Discovery）路线

> **2026-12-01 决策（最终）**：团队**异地**，内网私服不可用；用户有 GitHub 账号、无 Gitee。
> 已选定：**GitHub 公开仓库 + GitHub Pages 索引 + git 源安装**。数据走飞书云盘，见 [data-sync.md](data-sync.md)。

## 〇、GitHub 路线（当前采用）

### 网络实测（本机，2026-12-01）

| 目标 | 结果 |
|---|---|
| github.com | ✅ 200（早前一次超时属临时） |
| api.github.com | ✅ 200 |
| git clone over https | ✅ 可用（ls-remote 成功） |
| **raw.githubusercontent.com** | ❌ 不可达 → **不能用 raw 托管索引** |
| **cdn.jsdelivr.net** | ❌ 不可达 |
| **github.io（GitHub Pages）** | ✅ 200 → 用 Pages 托管索引 |
| registry.npmjs.org / registry.npmmirror.com | ✅ 200（备选通道） |

### 一次性设置

1. GitHub → New repository → 名称 `canteen-agent` → **Public** → 不勾 README/ .gitignore/ license → Create。
2. 仓库 → Settings → **Pages** → Source: **Deploy from a branch** → Branch: `main` / `(root)` → Save。
3. 本地：
   ```sh
   cd "/Volumes/咸鱼/dsh-Agent for canteen"
   git remote add origin https://github.com/<账号>/canteen-agent.git
   sh ops/git-release.sh "首个版本"
   ```
4. 认证：https 推送要 **Personal Access Token**（Settings → Developer settings → Personal access tokens → 勾 `repo`），密码位粘贴令牌；或改用 SSH key。
5. 等 1–2 分钟，浏览器打开脚本打印的索引地址确认是 JSON：
   `https://<账号>.github.io/canteen-agent/index.json`

### 同事安装/升级

- 插件 → 打开「自定义插件索引」→ 发现 → 添加索引源 → 填上面地址 → 安装。
- 升级：发现页看到「有新版本」→ 点安装 → 新建会话。

### 本网络实测：HTTPS 推送会超时，用 SSH over 443

| 操作 | 结果 |
|---|---|
| `git clone` over https（下行） | ✅ 可用 |
| `git push` over https（上行） | ❌ `Recv failure: Operation timed out` |
| `ssh.github.com:443` | ✅ 可达 ← **解法** |

一次性配置（不用代理、不用新账号）：

```sh
ssh-keygen -t ed25519 -C "canteen-agent" -N "" -f ~/.ssh/id_ed25519   # 已有密钥就跳过
cat ~/.ssh/id_ed25519.pub                                             # 复制整行
# GitHub → Settings → SSH and GPG keys → New SSH key → 粘贴 → Add

ssh -T -p 443 git@ssh.github.com        # 应返回 Hi <账号>! You've successfully authenticated

cd "/Volumes/咸鱼/dsh-Agent for canteen"
git remote set-url origin ssh://git@ssh.github.com:443/<账号>/canteen-agent.git
sh ops/git-release.sh "首个版本"
```

> `git-release.sh` 会把 `ssh://git@ssh.github.com:443/...` 正确还原成 `https://github.com/...` 再写进索引，
> 同事侧仍然按 https 地址拉代码（他们的网络若能 clone 即可）。

### 风险与备选

| 风险 | 备选 |
|---|---|
| 同事网络拉 github 慢/失败（git clone 走 github.com） | 发布到 npmjs（公开），索引 `source.type=npm`，并把 `registry` 指向 `https://registry.npmmirror.com`（国内快） |
| 想私有 | 只能上公网小服务器（Verdaccio + HTTPS），或退回 tgz 链接让 agent 装 |
| 索引不可达 | Pages 之外不要用 raw/jsDelivr（实测不可达） |

> 下面的「A 内网私服」保留为将来有公网服务器时的升级路径；「B Gitee」仅在你日后注册 Gitee 时可用。

目标：同事**装一次索引源**，以后你在「发现」页发布新版本，他们点一下就能升级；数据走另一条通道（快照同步），互不影响。

## 一、两条路线（已按本机网络条件筛选）

| | **A. 内网私服（推荐）** | **B. Gitee 公开仓库** |
|---|---|---|
| 索引地址 | `http://192.168.1.71:8787/index.json` | Gitee raw 上的 `dist/index.json` |
| 包来源 | Verdaccio 私服 `http://192.168.1.71:4873` | `git+https://gitee.com/<账号>/canteen-agent.git#<commit>&path:/packages/canteen-bundle` |
| 代码是否公开 | **否**（只在内网） | **是**（公开仓库） |
| 同事网络要求 | 需与这台 Mac mini 同一局域网（或 VPN） | 任意网络 |
| 额外成本 | 这台机器常开 + 端口 4873/8787 | Gitee 账号 + 仓库 |
| 适合 | 团队同一办公室 | 有远程/多地同事 |

> 本机实测：GitHub **不可达**（连接超时），npmjs 与 Gitee 可达。所以「GitHub Pages」不可用。
> 下面先写 A 的完整步骤，B 在第六节。

## 二、A：内网私服一次性搭建（约 5 分钟）

```sh
cd "/Volumes/咸鱼/dsh-Agent for canteen"

# 1. 启动私服 + 静态索引（第一次会下载 verdaccio，约 1-2 分钟）
sh ops/registry.sh start

# 2. 确认两个服务都起来
sh ops/registry.sh status
#    registry :4873 运行中
#    index    :8787 运行中
```

**排错**：
- `registry 启动失败` → 看 `~/CanteenData/registry/logs/verdaccio.log`；
- 端口被占 → `CANTEEN_REGISTRY_PORT=4874 CANTEEN_INDEX_PORT=8788 sh ops/registry.sh start`；
- 同事访问不到 → 检查 macOS 防火墙（系统设置 → 网络 → 防火墙），放行 4873/8787，或临时关闭测试。

**第一次发布前可能要一次登录**（Verdaccio 默认登录后发布）：

```sh
npm adduser --registry http://127.0.0.1:4873   # 用户名/密码/邮箱随便填
```

## 三、发布新版本 = 一条命令

```sh
# 1) 改版本号（必须，否则被判为已安装）
#    packages/canteen-bundle/package.json  "version": "0.1.1"

# 2) 跑验收（29 项）
python3 tools/verify_m0.py

# 3) 打包 + 发布 + 重新生成索引
sh ops/registry.sh publish
```

`publish` 会依次做：`npm publish` → `tools/build_index.py --mode npm` → 更新 `dist/index.json`。
索引里的 `versions[]` 只保留当前版本（每次发布覆盖写；历史版本仍在私服里，可手动加回索引做回滚）。

## 四、同事第一次安装（约 2 分钟）

1. DSH → **插件** → 打开实验性开关 **自定义插件索引**；
2. **发现** → **添加索引源** → 填 `http://192.168.1.71:8787/index.json`；
3. 卡片「全能餐饮门店Agent」→ **安装**（确认框会显示来源与版本）；
4. 新建会话 → 预设选「全能餐饮门店Agent」；
5. 数据目录按 `docs/install.md` 配置（或等快照同步脚本落地）。

## 五、同事升级

**DSH 不会自动升级**。新版本发布后：

1. 插件 → **发现** → 该插件卡片会显示**有新版本**；
2. 点 **安装**（或先在已安装里卸载再装）；
3. **新建会话**才用上新组合；已有会话保留原组合。

## 六、B：Gitee 公开仓库替代方案

1. 在 Gitee 建**公开**仓库（例如 `canteen-agent`），把本仓库推上去（`data/`、`dist/` 已在 .gitignore 里）。
2. 生成索引（把 `<账号>` 和 commit 换成实际值；commit 是 40 位 SHA）：
   ```sh
   python3 tools/build_index.py --mode git \
     --git-url https://gitee.com/<账号>/canteen-agent.git \
     --git-commit "$(git rev-parse HEAD)" \
     --out dist/index.json
   ```
3. 把 `dist/index.json` 也提交进仓库；同事的索引源填：
   `https://gitee.com/<账号>/canteen-agent/raw/master/dist/index.json`
4. 升级 = push 新 commit + 重新生成索引（commit 变了）+ 推上去。

> 注意：索引格式要求 `source.url` **不带 `.git` 后缀**（工具已自动去掉），DSH 安装时会拼 `.git#<commit>`。

## 七、常驻（值班机）

`ops/registry.sh start` 是前台拉起 + nohup，重启后需要重跑。要真正常驻：

```sh
# 把两个 launchd 任务放进用户目录
mkdir -p ~/Library/LaunchAgents
cp ops/launchd/com.canteen.registry.plist ~/Library/LaunchAgents/
cp ops/launchd/com.canteen.index.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.canteen.registry.plist
launchctl load ~/Library/LaunchAgents/com.canteen.index.plist
```

> plist 里的路径是 `/Volumes/咸鱼/dsh-Agent for canteen`；仓库迁到内置盘后记得同步改。

## 八、安全说明（别忽略）

| 风险 | 现状 | 缓解 |
|---|---|---|
| 私服无鉴权 | 同一局域网任何人都能发/删包 | 仅内网 + 后续加 `htpasswd`（Verdaccio `auth` 配置）；或换到内网服务器 |
| 索引走 http 可被篡改 | 局域网中间人可替换索引 | 内网可接受；要更严就上 TLS（Verdaccio + `https` 反代） |
| 端口暴露范围 | `0.0.0.0` 监听 | 确认路由器未做端口转发；只在内网可达 |
| Vite? 无关 | — | — |

## 九、回滚

- 私服保留历史版本：把 `dist/index.json` 里 `versions` 加回旧版本号，同事即可装回旧版；
- 或直接给同事发旧 tgz（`dist/` 里保留的包），走 tgz 流程。

## 十、当前状态

- `dist/index.json` 已按 **A（内网私服）** 生成：`http://192.168.1.71:8787/index.json`；
- `dist/canteen-dsh-bundle-0.1.0.tgz` 可用作兜底；
- 私服与本机验证记录见会话；若这台机器 IP 变了（DHCP），重建索引即可：`sh ops/registry.sh publish`。
