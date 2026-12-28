# ETHMonitor · EMA9 行情监听与告警

ETHMonitor 持续读取 Binance U 本位永续合约的公开行情，跟踪 **BTCUSDT 和 ETHUSDT** 的 **5 分钟、30 分钟** K 线。你可以在中文面板查看 EMA9 信号、设置价格提醒和免打扰区间，通过飞书文字或 SIP 中文语音接收通知。

行情采集无需交易所 API Key。项目不提供下单功能。首次安装后，系统会采集行情、记录事件，默认关闭对外告警。

[本地试用](#本地试用) · [服务器部署](#服务器部署) · [面板操作](#面板操作) · [飞书接入](#飞书接入) · [老机器人迁移](#飞书-cli-与原机器人迁移) · [参数表](#参数与双机器人) · [电话提醒](#电话提醒) · [运维与排错](#运维与排错)

## 功能与触发条件

| 功能 | 触发与处理方式 |
| --- | --- |
| EMA9 方向 | 使用至少 200 根已收盘 K 线，以收盘价计算 EMA9。最低价严格高于 EMA9 为上方，最高价严格低于 EMA9 为下方。触线或跨线时没有新方向。 |
| 方向去重 | `legacy` 模式在首次出现有效方向或方向改变时记录信号。同一根 K 线重复采样不会重复触发。四组交易对与周期分别保存状态。 |
| 区间过滤 | `range` 模式默认用 3 次交替方向信号建立区间，取这些 K 线的最低价和最高价作为边界。锁定后过滤区间内波动，收盘价严格越界才判突破。 |
| 价格点位 | 可选向上、向下或双向，支持单次和重复冷却。实时模式按采样价格判断触达或跨越，收盘模式比较相邻已收盘 K 线。 |
| 免打扰 | 规则按交易对和周期匹配，包含上下边界。命中时保留事件记录，同时抑制文字和电话。 |
| 通知与诊断 | 按信号、点位、异常分别选择通道。SQLite 保存状态、投递记录和通话回执，面板显示行情更新时间、进程健康和配置变更。 |

**区间示例**　假设某组信号依次为上方、下方、上方，三根信号 K 线形成 2400–2500 的区间。之后一根 K 线最高到 2510、收盘 2490，按默认收盘规则仍在区间内。若下一根收盘 2501，则记录向上突破，并以这根 K 线作为下一轮的第一根。切换为 `wick` 后，影线越界也参与判断。

### 两份配置怎么选

| 配置项 | [本地示例](app/config.example.json) | [服务器初始配置](clean-config.json) |
| --- | --- | --- |
| 信号模式 | `legacy`，方向变化 | `range`，3 次信号建区间，突破后重新开始 |
| 点位 | `closed`，收盘判断 | `realtime`，约每 2 秒采样 |
| 免打扰 | 已收盘 K 线与区间重叠 | 实时点位看当前采样价，K 线信号看收盘价 |
| SIP 分机 | 9001 | 1001，带市场周期的电话提醒默认只放行 30m |
| 飞书与电话 | 均关闭 | 均关闭 |

直接在 `app/` 运行时默认读取本地示例。下方试用步骤复制服务器配置，便于提前熟悉部署后的行为。配置字段与取值范围见 [config.py](app/ethmonitor/config.py)。

## 本地试用

适用于 macOS 或 Linux，准备 Git、Python 3.12 或更高版本及 venv。Windows 可使用 WSL 的 Linux 环境。先做离线验收，再按需连接行情。无需安装 Asterisk 或绑定飞书。

### 1. 下载并验证

```bash
git clone https://github.com/wyu37433/ethmonitor-ema9.git
cd ethmonitor-ema9
python3 --version
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 -B verify_offline.py
```

依赖安装需要访问软件源。验收脚本使用仓库里的 84 段语音、临时数据库和模拟回执。当前版本应看到 `VOICE_BANK_OK 84`、`Ran 412 tests`、`OK` 和 `OFFLINE_ACCEPTANCE_OK`。最后一行的 `real_notifications=0 real_calls=0` 表示测试没有发出真实告警。

### 2. 创建独立配置并采样

继续在仓库根目录执行。运行数据保存在仓库旁边的 `ema9-local/`，已有配置会保留。请保持这个终端打开。

```bash
umask 077
mkdir -p ../ema9-local
export EM_CONFIG="$(cd ../ema9-local && pwd)/config.json"
export EM_DB="$(cd ../ema9-local && pwd)/state.sqlite3"
export EM_LIVE_NOTIFICATIONS=NO
test -f "$EM_CONFIG" || cp clean-config.json "$EM_CONFIG"
cd app
python3 -B -m ethmonitor check-config
python3 -B -m ethmonitor probe-market
python3 -B -m ethmonitor sample --once
python3 -B -m ethmonitor price --once
python3 -B -m ethmonitor status
```

- `check-config` 成功时输出 `CONFIG_OK`。新配置应显示 `trading=false feishu=false voip=false`。
- `probe-market` 联网读取四组 K 线，打印 `symbol`、`period`、`ema9` 和 `direction`，不写入面板数据库。`direction: null` 表示该 K 线没有明确方向。
- `sample --once` 和 `price --once` 分别写入 K 线和价格。`status` 读取同一数据库。只想离线看界面时，可跳过三个联网命令，页面将等待首次采样。

### 3. 启动中文面板

在上一步的 `app/` 目录继续执行。口令只在自己的终端查看，不要把它贴进工单或截图。

```bash
export EM_CONSOLE_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(40))')"
printf '%s\n' "$EM_CONSOLE_TOKEN"
python3 -B -m ethmonitor console --port 8088
```

访问 [本地工作台](http://127.0.0.1:8088/)，粘贴口令，点击「进入工作台」。按 Ctrl+C 停止面板。单次采样只会显示快照，面板本身不抓取行情。

如需连续观察，另开一个终端，在同一个仓库根目录执行下面的命令。按 Ctrl+C 结束，并确认两个采集进程都已退出。这个示例只启动采集，完整的诊断和投递服务由服务器安装器管理。

```bash
source .venv/bin/activate
export EM_CONFIG="$(cd ../ema9-local && pwd)/config.json"
export EM_DB="$(cd ../ema9-local && pwd)/state.sqlite3"
export EM_LIVE_NOTIFICATIONS=NO
cd app
(
  python3 -B -m ethmonitor sample & sample_pid=$!
  python3 -B -m ethmonitor price & price_pid=$!
  trap 'kill "$sample_pid" "$price_pid" 2>/dev/null || true' EXIT
  trap 'exit 0' INT TERM
  wait
)
```

## 服务器部署

### 1. 准备全新主机

推荐全新 Ubuntu 24.04 LTS amd64 主机，使用 systemd、系统 Python 3.12+ 和 sudo。仓库附带的 `lark-cli` 1.0.98 是 Linux amd64 可执行文件。Apple Silicon、ARM 云主机和普通无 systemd 容器不适用这套安装脚本。

- 确认能够访问 Ubuntu 软件源和 `fapi.binance.com`，系统时钟已同步。飞书功能另需访问飞书服务。
- 预检要求 `/var` 可用空间大于 350 MiB、`/opt` 大于 100 MiB。实际运行还需给数据库、日志和备份留空间。
- 预检会检查 8088、5068 端口、既有 Asterisk、服务账号和项目目录。安装时无需开放这两个公网端口。
- **只用于首次安装。** 脚本会安装系统包、创建用户、生成口令、配置独立 Asterisk、初始化空数据库，并启用开机自启。已有实例请先备份，不要删除冲突目录来绕过检查。

### 2. 校验、预检、安装

在服务器执行，使用一份干净的克隆。安装器会复制整个 `app/` 目录，别把本地数据库或私人配置放进去。

```bash
sudo apt-get update
sudo apt-get install -y git ca-certificates python3 iproute2 curl
git clone https://github.com/wyu37433/ethmonitor-ema9.git
cd ethmonitor-ema9
sha256sum --quiet -c SHA256SUMS
sudo bash preflight.sh
```

校验应无报错，预检最后应出现 `PREFLIGHT_OK`。阅读 [安装脚本](install.sh) 确认系统变更后再执行下一步。校验清单包含 README，安装前修改仓库文件也会导致校验失败。

```bash
sudo bash install.sh
```

看到 `FRESH_DATABASE_OK` 和 `INSTALL_OK` 后，等待首次行情采集完成，再运行以下检查。

```bash
sudo /opt/ethmonitor-v3/admin/check.py
```

`CHECK_OK` 表示通过新装验收，包括 4 组 K 线、2 路价格、5 个工作进程、数据库、面板鉴权和语音资源。**应在绑定账号和开启通知之前运行**，该检查要求没有呼叫、投递尝试或真实通知记录。日常检查请使用「运行诊断」。

### 3. 从电脑访问服务器面板

在服务器的私有终端读取口令，只复制等号右侧的值。

```bash
sudo cat /etc/ethmonitor-v3/console.env
```

在自己电脑的新终端建立 SSH 隧道，将 `user@server` 替换为 SSH 登录账号和主机地址，保持连接。

```bash
ssh -N -L 127.0.0.1:8088:127.0.0.1:8088 user@server
```

浏览器打开 http://127.0.0.1:8088/ 登录。若本机正在试用，请先停止本地面板。远端服务独立运行，关闭隧道不影响服务器采样。

## 面板操作

第一次使用建议保持发送关闭，先观察一条规则从创建到触发的全过程。

1. **监控总览**　切换 ETH / BTC 和 5 分钟 / 30 分钟，检查更新时间。图表显示已收盘 K 线、EMA9 和自动区间。出现连接中断提示时，先检查采样服务。
2. **区间策略**　选择方向变化或区间过滤。建区间信号数可设为 1–10，突破可按收盘或影线判断。`restart` 重新建区间，`expand` 扩大原边界。修改策略后，下一次处理新 K 线时会按新参数建立状态。
3. **点位提醒**　新建 ETHUSDT、5m、2500 USDT、向上触达的单次规则，启用后点击「验证并保存」。若相邻采样从 2498 到 2502，即使没采到 2500 也可触发。这里的价格只用于说明。单次触发后若需再次布防，可删除并新建规则。
4. **免打扰区间**　若为同一交易对和周期启用 2490–2510，前例的 2502 在范围内，系统记录事件并抑制投递。实时点位的周期用于规则归属和过滤，不必等到 5 分钟收盘。两次采样之间短暂触价后回落可能漏报。
5. **通知通道**　选择文字、电话或组合，检查点位单独指定的通道及异常提醒设置。通道选择不能越过服务器总开关。首次试用建议把文字连发调为 1 条。
6. **运行诊断**　点击「运行只读自检」，对照最近信号、投递概况和通话回执。事件记录只能说明规则命中，确认送达还要看接收端。分享导出的诊断文件前请检查其中的配置与行情记录。

## 飞书接入

### 先选接入方式

| 需求 | 做法 | 是否需要入站端口 |
| --- | --- | --- |
| 老机器人继续向原群发新服务器的行情 | 复用原应用和群 ID，按下方「群告警」配置 | 无需，服务主动请求飞书 HTTPS API |
| 原机器人收私聊、回卡片、修改规则 | 在新机为原应用初始化 CLI，切换到长连接 | 无需，允许出站 HTTPS/WSS 443 |
| 保留旧面板地址或换本地端口 | 通过 SSH 映射到新机面板 | 仅需现有 SSH 入口 |
| 旧业务要求把任意 HTTP 消息转给另一个端口 | 需保留原业务接收器或另写适配器 | 本版本没有通用消息中继接口 |

**先完成新机的 `CHECK_OK`，保持 `EM_LIVE_NOTIFICATIONS=NO`。** 旧机先记录应用 ID、群 ID、订阅方式、原回调 URL、服务名和路由，按文末备份。切换前确认同一应用有没有其他业务使用 HTTP 回调，改成长连接会影响它们。仅迁移群告警时无需动原订阅。

### 端口映射与旧接口

`127.0.0.1:8088` 提供管理面板。配置校验要求 `integrations.feishu_listener_port` 为 JSON 的 `null`。面板的 `/api/feishu/control` 用于管理指令状态，不能接收飞书事件。不要将飞书回调或普通消息 POST 到这里。

例如，在原来访问面板的电脑上执行以下命令，保留本地入口 18088，目标换成新机。将 `user@new-server` 换成实际 SSH 地址。要沿用其他本地端口，只改左边的 18088，先确认端口空闲。

```bash
ssh -NT -o ExitOnForwardFailure=yes -L 127.0.0.1:18088:127.0.0.1:8088 user@new-server
```

另开终端运行 `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:18088/api/status`，未登录应返回 401。打开 http://127.0.0.1:18088/ 使用**新机**口令。关闭 SSH 即停止转发，飞书收发独立运行。应用支持 `console --port`，但新装检查固定访问 8088，建议保留服务端默认值。

若原接口是群自定义机器人的 `/bot/v2/hook/…`，仅有 Webhook URL 无法直接填入本项目。需使用有机器人能力的企业自建应用，或保留原 Webhook 发送程序。若旧系统必须继续接收 HTTP 事件，先保留其原订阅，只接入下方发信流程。当前程序不会搬运旧群历史，也不会转发群里所有人的聊天。

### 群告警

1. 在[飞书开发者后台](https://open.feishu.cn/app)打开原自建应用，核对 App ID 和 App Secret，启用机器人能力、申请 `im:message:send_as_bot` 并发布生效。确认机器人已在目标群中。从群设置复制群 ID，或用该应用在[获取群列表](https://open.feishu.cn/document/server-docs/im-v1/chat/list)中按群名核对 `chat_id`。使用 `oc_…`，不要填群邀请链接或用户 ID。
2. 新机执行 `sudoedit /etc/ethmonitor-v3/feishu.env`。以下占位符全部换成实际值，文件中每行一项，省略 `export`。只发群通知时可跳过 CLI 初始化。

```dotenv
FEISHU_APP_ID=cli_REPLACE
FEISHU_APP_SECRET=REPLACE
FEISHU_CHAT_ID=oc_REPLACE
```

3. 若 BTC 要走独立机器人或群，用 `sudoedit /etc/ethmonitor-v3/feishu-btc.env` 写入以下三项。共用默认渠道时保持此文件为空。ETH 专属路由同理，在第一个文件使用 `FEISHU_ETHUSDT_` 前缀。

```dotenv
FEISHU_BTCUSDT_APP_ID=cli_REPLACE
FEISHU_BTCUSDT_APP_SECRET=REPLACE
FEISHU_BTCUSDT_CHAT_ID=oc_REPLACE
```

```bash
sudo chmod 600 /etc/ethmonitor-v3/feishu{,-btc}.env
sudo systemctl restart ethmonitor-v3-feishu.service
sudo systemctl is-active ethmonitor-v3-feishu.service
```

[发送器](app/ethmonitor/feishu.py)按事件选路。完整的币种三项优先，否则尝试默认 CLI 的已绑定群，最后才用默认环境变量。无币种的事件走默认渠道。**专属三项不齐可能发到默认群，默认 CLI 已激活但群为空会报 `feishu_chat_not_bound`。** 已选渠道发送失败不会自动换群。BTC 指令实例的群设置不会自动变成 BTC 专属告警路由。要固定两个群，请分别配齐两套币种变量。

直连使用 `https://open.feishu.cn/open-apis/` 下的 `POST auth/v3/tenant_access_token/internal` 获取租户令牌，再以 Bearer 令牌调用 `POST im/v1/messages?receive_id_type=chat_id`。接收人为群 ID，消息类型为 text，content 为序列化的文本对象。程序自动管理令牌，两个环境文件仅由发送服务加载。不要把密钥提交到仓库、贴进聊天或写入命令历史。

### 飞书 CLI 与原机器人迁移

安装器已将 Linux amd64 的 CLI 放在 `/opt/ethmonitor-v3/tools/lark-cli-1.0.98/lark-cli`。执行 `sudo -u ethmonitor /opt/ethmonitor-v3/tools/lark-cli-1.0.98/lark-cli --version` 检查。服务使用 `EM_LARK_CLI`、独立 HOME、名为 `ethmonitor` 的 profile 和 `--as bot` 身份。管理员自己登录的 CLI 配置不会自动生效。

**以下 A、B 二选一。** 仅用于刚验收的新机默认实例。若已有 active-home、管理员或接收人限制文件，先核查现有绑定，避免把旧管理员权限交给另一个应用。

#### A. 保留原应用

跳过面板的「创建飞书应用机器人」。在新机私有交互终端执行，输入原应用凭据。密钥通过标准输入传给 CLI。此步骤仅初始化配置，暂不启用指令。

```bash
sudo -u ethmonitor bash <<'BASH'
set -eu
umask 077
root=/etc/ethmonitor-v3/settings/feishu-onboarding
mkdir -p "$root"
cd "$root"
test ! -e active-home && test ! -e candidate-home || exit 1
HOME="$(mktemp -d "$root/attempt-XXXXXXXX")"
export HOME
export XDG_CONFIG_HOME="$HOME/config" XDG_CACHE_HOME="$HOME/cache"
cd "$HOME"
read -rp 'App ID: ' appid </dev/tty
read -rsp 'App Secret: ' secret </dev/tty
echo
printf '%s\n' "$secret" | /opt/ethmonitor-v3/tools/lark-cli-1.0.98/lark-cli config init --name ethmonitor --app-id "$appid" --app-secret-stdin --brand feishu
unset secret
printf '%s\n' "$HOME" > "$root/candidate-home"
BASH
```

#### B. 新建应用

在「集成配置」保持回调监听端口为空，点击「创建飞书应用机器人」，用目标企业账号打开专用链接并刷新状态。[注册流程](app/ethmonitor/onboarding.py)成功后只写入 `candidate-home`，状态为 `candidate_ready`。在开发者后台核对新应用、创建人和目标群，把机器人加入群。创建链接和绑定码均需保密。

#### 激活并切换

1. 在开发者后台核对[注册脚本](app/ethmonitor/registration_worker.py)请求的应用权限 `im:message.p2p_msg:readonly`、`im:message:readonly`、`im:message:send_as_bot`，确认操作者在应用可用范围内。核对候选应用身份、目标群与管理员后，用下面的命令让[指令服务](app/ethmonitor/bot_control.py)识别候选目录。命令拒绝覆盖已有指针。激活也会改变默认告警选路，继续保持总开关关闭。

```bash
sudo -u ethmonitor bash <<'BASH'
set -eu
umask 077
cd /etc/ethmonitor-v3/settings/feishu-onboarding
home=$(cd -- "$(cat candidate-home)" && pwd -P)
test -d "$home" && test "$(dirname "$home")" = "$PWD" || exit 1
[[ $(basename "$home") == attempt-* ]] || exit 1
set -C
printf '%s\n' "$home" > active-home
BASH
```

2. 到切换窗口后暂停旧机告警和旧消费者。旧机也是本项目时，在**旧机**执行 `sudo systemctl stop ethmonitor-v3-{feishu,feishu-control,feishu-control-btc}.service`，仅停止本次要迁移的实例，注意旧机仍可能积累待发事件。其他程序按实际服务名停用。避免两台机器同时消费同一应用。
3. 新机面板刷新「集成配置」，填入正式接收群 ID，启用「飞书指令连接与指令回复」并保存。飞书后台的事件和回调均选长连接，分别添加接收消息 `im.message.receive_v1` 和卡片交互 `card.action.trigger`，保存并发布。若提示没有连接，先确认新机服务已启动并正在连接，再回后台保存。
4. 查看下方日志和面板状态。[工作进程](app/ethmonitor/bot_worker.py)自动运行两条 `event consume`，消息和卡片应进入 `connected`。私聊回复走 `im +messages-reply`，CLI 群告警走 `im +messages-send`。无需手动再起常驻消费者。
5. 点击「生成老板绑定码」，10 分钟内**私聊**机器人发送 `绑定 实际绑定码`。收到成功提示后发送 `查看状态` 和 `菜单`，再点一次只读按钮。确认只有新实例响应。此时私聊可回复，正式告警仍关闭。

```bash
sudo systemctl status ethmonitor-v3-feishu-control.service --no-pager
sudo journalctl -u ethmonitor-v3-feishu-control -u ethmonitor-v3-feishu -n 60 --no-pager
```

`awaiting_app` 先查 active-home 路径及服务账号权限，`disabled` 查指令开关，`authorization_required` 查应用授权和发布版本，`retrying` 查出站网络、事件和卡片订阅。`feishu_auth_failed` 查应用凭据，`feishu_message_failed` 查群 ID、机器人入群及发信权限。

### 参数与双机器人

| 参数与位置 | 新装值和用途 |
| --- | --- |
| `runtime.env` 的 `EM_LIVE_NOTIFICATIONS` | 默认 NO，正式投递用 YES。指令回复独立控制 |
| `settings/config.json` 的 `notifications` | `feishu_enabled`、`voip_enabled` 初始均为 false。文字测试先设 `repeat=1`（1–20，默认 5），`interval_seconds=2`（2–120），`max_age_seconds=600`（30–3600） |
| `alert_routes.signal / point / fault` | 分别控制信号、点位、异常。可选 inherit、feishu、voip、both、none。单个点位另查 notify |
| `poll_seconds`、`point_policy.tick_seconds` | K 线轮询默认 20 秒（5–300），实时点位默认 2 秒（2–60） |
| systemd 的 `EM_CONFIG`、`EM_DB` | 分别指向下文配置和数据库，所有角色应保持一致 |
| `EM_FEISHU_SYMBOLS`、`EM_FEISHU_CONTROL_ROOT` | 默认服务管理 ETHUSDT，目录为 settings/feishu-onboarding。后缀 -btc 的服务管理 BTCUSDT，目录为 settings/feishu-onboarding-btc |

仅用一个机器人管理两币时，保持 BTC 指令实例未绑定，在新机执行 `sudo systemctl edit ethmonitor-v3-feishu-control.service`，写入以下内容，再执行 `sudo systemctl restart ethmonitor-v3-feishu-control.service`。这只改变指令范围。

```ini
[Service]
Environment="EM_FEISHU_SYMBOLS=ETHUSDT,BTCUSDT"
```

若使用两个独立应用，第二个应用按 A 和激活脚本各执行一次，将两段中的目录末尾都改成 `feishu-onboarding-btc`。默认面板管理第一套。为第二套完成权限和订阅配置，用下列命令设置群并生成私聊绑定码，先替换群 ID。命令会启用第二个应用的指令回复。

```bash
cd /opt/ethmonitor-v3/current
sudo -u ethmonitor env EM_FEISHU_CONTROL_ROOT=feishu-onboarding-btc python3 -B - <<'PY'
from ethmonitor.bot_control import Control
bot = Control('/etc/ethmonitor-v3/settings/config.json')
bot.settings(True, 'oc_REPLACE')
print(bot.pairing()['instruction'])
PY
```

### 验收与回退

在「通知通道」启用飞书文字，保持电话关闭，先将连发调为 1，指定文字路由。按下节打开总开关后，使用授权测试群和一个接近当前行情的单次点位，等实际穿越且未命中免打扰时，核对事件、投递记录、群名、机器人和消息条数。两币分群时各测一次。清理测试点位并恢复目标群和正式参数。切换稳定后再取消旧服务自启。

如需回退，先关闭新机总开关并按下节重启，再停新机对应指令服务和发送服务。恢复飞书原订阅方式和回调 URL，发布后检查旧机待发队列、有效期和群配置，再启动原先停止的服务。核对私聊与下一条群通知，避免重复发送。切换期间可能漏掉实时事件。

### 常用私聊指令

| 私聊指令示例 | 用途 |
| --- | --- |
| `查看状态`、`查看异常`、`查看提醒` | 查询运行情况和近期事件 |
| `查看点位`、`查看免打扰`、`查看通知` | 核对现有规则及通知方式 |
| `添加点位 ETHUSDT 5m 2500 向上 文字` | 创建向上触达的文字提醒 |
| `添加免打扰 ETHUSDT 5m 2400 2450` | 设置该交易对和周期的静默范围 |
| `消息连发 1 2` | 每个事件发送 1 条，间隔参数为 2 秒 |
| `删除点位 规则ID` | 将规则 ID 换成查询结果中的实际值 |

修改指令会返回预览与确认码，核对后再发送 `确认 实际确认码`。Web 和机器人共用规则。按币种分开的机器人只能管理各自范围内的点位和免打扰，通知方式、连发和区间策略属于全局设置。

### 开启或暂停正式告警

只有目标通道已启用、路由允许且 `EM_LIVE_NOTIFICATIONS=YES` 时才会尝试正式投递。新装默认值为 `NO`。开启前先确认接收对象，建议先只开文字通道。默认每个事件最多按配置连发 5 条，最小间隔 2 秒，事件有效期 600 秒。

```bash
sudoedit /etc/ethmonitor-v3/runtime.env
```

把该文件中的 `EM_LIVE_NOTIFICATIONS=NO` 改成 `EM_LIVE_NOTIFICATIONS=YES` 并保存。在服务器 Bash 中执行以下命令，让采集、诊断、面板和投递服务重新读取环境。

```bash
sudo systemctl restart ethmonitor-v3-{sample,price,watchdog,console,feishu,voip,feishu-control,feishu-control-btc}.service
```

刷新面板，核对发送总开关与有效通道。等待一条新事件，在接收群确认消息。要暂停正式通知，把同一项改回 `NO` 并重复重启。关闭期间产生的事件不会在重新开启时补发。若要停止机器人回复，还需单独关闭指令连接。

## 电话提醒

电话通道通过 Asterisk 呼叫 SIP 分机，播放预录的中文语音。项目不支持直接输入手机号码外呼。可先在服务器面板「通知通道」中试听，试听不会发起呼叫。

**新装状态下，外部手机无法直接注册。** 安装器将 Asterisk 放在独立网络命名空间中（`PrivateNetwork=true`），SIP 仅绑定其中的 `127.0.0.1`。安装 WireGuard 工具并不会建立隧道。要接入实体设备，需另行设计受控的网络连通方案、配置 SIP 与媒体路径并验证双向音频。仅开启面板开关或放行公网端口无法完成接入。

- 分机默认 `1001`，账号文件位于 `/etc/ethmonitor-v3/sip-account.private.txt`，仅供服务器管理员使用。
- 默认只允许带 `30m` 周期的行情和点位电话。系统异常使用单独路由。冷却 1800 秒、每日上限 10 次，最多重试 1 次，重试间隔 60 秒。
- 接入后依次核对分机注册、授权测试接听、语音播放完成和回执。未完成前保持电话关闭。离线验收使用模拟回执。

## 运维与排错

### 文件和服务

| 位置 | 用途 |
| --- | --- |
| `/opt/ethmonitor-v3/current` | 当前发布目录，指向 v47 版本 |
| `/etc/ethmonitor-v3/settings/config.json` | 面板和机器人共同维护的生效配置 |
| `/etc/ethmonitor-v3/runtime.env`、`console.env` | 正式告警总开关与面板访问口令 |
| `/var/lib/ethmonitor-v3/state.sqlite3` | 市场缓存、规则状态、事件、投递与审计记录 |
| `/opt/ethmonitor-v3/admin/` | 新装验收、停止脚本和安装时的校验清单 |

`sample` 处理 K 线，`price` 处理实时点位，`watchdog` 检查数据和进程健康，`console` 提供面板，`feishu` 和 `voip` 负责投递。两个 `feishu-control` 实例处理指令。Asterisk 和 PBX 探针计时器单独运行。

```bash
sudo systemctl list-units --all 'ethmonitor*'
sudo journalctl -u ethmonitor-v3-sample -u ethmonitor-v3-price -n 80 --no-pager
sudo journalctl -u ethmonitor-v3-feishu -u ethmonitor-v3-voip -n 80 --no-pager
sudo systemctl status ethmonitor-asterisk ethmonitor-v3-pbx-probe.timer --no-pager
```

| 现象 | 排查顺序 |
| --- | --- |
| 校验失败 | 查看失败文件名，在干净克隆中重新校验。不要直接改清单来忽略差异。 |
| 面板无法登录 | 确认 SSH 隧道、8088 端口和口令。访问受保护的 `/api/status` 返回 401 表示需要鉴权。 |
| 有界面但没有行情 | 检查 `sample`、`price` 和日志。确认配置与数据库路径一致，再用 `probe-market` 检查行情可用性。 |
| 有行情但没有新信号 | 核对 K 线是否已收盘、是否触线、方向是否重复，以及区间是否已锁定。 |
| 有事件但没收到消息 | 依次检查免打扰、单次规则、有效期、事件路由、通道开关、总开关和群权限。电话另查 30m 过滤、冷却与注册状态。 |
| 本地出现 `voice_asset_unavailable` | 在仓库根目录运行 `python3 -B verify_offline.py`。原始测试默认使用服务器的 Asterisk 语音路径。 |
| 新装检查失败 | 先确认首轮采样完成。已启用通知或有投递历史时，改用面板诊断和日志，保留现有数据。 |

### 停机和备份

仅需临时重启某个角色时，可执行 `sudo systemctl restart ethmonitor-v3-sample.service` 等对应命令。计划停用整套服务时，执行 `sudo bash /opt/ethmonitor-v3/admin/stop.sh`。它会停止服务并取消开机自启，保留软件包、配置和数据。

迁移前保存 `/etc/ethmonitor-v3/`、`/var/lib/ethmonitor-v3/` 和当前版本号。停机后再复制完整数据目录，在线备份请使用 SQLite 一致性备份接口。备份可能含机器人凭据、口令和私人记录，应限制访问并与公开仓库分开保存。当前安装脚本没有原地升级或自动恢复旧账号的流程。

---

**版本说明**　源码来自 2026-11-18 服务器备份，发布目录为 `v47-quick-commands-20261112`，面板显示 V3.1，服务沿用 `ethmonitor-v3` 命名。公开仓库保留应用、面板、测试、语音和部署工具，排除了生产凭据、历史数据库和现场报告。可从 [命令入口](app/ethmonitor/__main__.py)、[信号引擎](app/ethmonitor/engine.py)、[区间与点位规则](app/ethmonitor/rules.py) 和 [离线验收脚本](verify_offline.py) 开始阅读。
