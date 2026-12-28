# ETHMonitor · EMA9 行情监听与告警

ETHMonitor 持续读取 Binance U 本位永续合约的公开行情，跟踪 **BTCUSDT 和 ETHUSDT** 的 **5 分钟、30 分钟** K 线。你可以在中文面板查看 EMA9 信号、设置价格提醒和免打扰区间，通过飞书文字或 SIP 中文语音接收通知。

行情采集无需交易所 API Key。项目不提供下单功能。首次安装后，系统会采集行情、记录事件，默认关闭对外告警。

[本地试用](#本地试用) · [服务器部署](#服务器部署) · [面板操作](#面板操作) · [飞书接入](#飞书接入) · [电话提醒](#电话提醒) · [运维与排错](#运维与排错)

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
sudo apt-get install -y git ca-certificates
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

### 绑定机器人与接收群

1. 在「集成配置」中保持回调监听端口为空，点击「创建飞书应用机器人」。用目标企业的飞书账号打开本次专用链接，完成后刷新状态。不要公开创建链接或绑定码。
2. 在飞书应用后台核对机器人能力、接收消息事件 `im.message.receive_v1` 及所需的读取和发送权限，按组织要求发布应用。将机器人加入目标群。
3. 启用「飞书指令连接与指令回复」，保存正式告警接收群 ID。指令使用长连接，启用后机器人可以回复指令，正式行情通知仍由总开关控制。
4. 点击「生成老板绑定码」，在有效期内**私聊**机器人发送 `绑定 实际绑定码`。收到成功提示后发送 `菜单` 或 `查看状态`。能收到私聊回复只说明指令链路可用。
5. 在「通知通道」启用飞书文字并保存。确认目标群、发送条数和事件路由后，再按下节开启正式告警。

| 私聊指令示例 | 用途 |
| --- | --- |
| `查看状态`、`查看异常`、`查看提醒` | 查询运行情况和近期事件 |
| `查看点位`、`查看免打扰`、`查看通知` | 核对现有规则及通知方式 |
| `添加点位 ETHUSDT 5m 2500 向上 文字` | 创建向上触达的文字提醒 |
| `添加免打扰 ETHUSDT 5m 2400 2450` | 设置该交易对和周期的静默范围 |
| `消息连发 1 2` | 每个事件发送 1 条，间隔参数为 2 秒 |
| `删除点位 规则ID` | 将规则 ID 换成查询结果中的实际值 |

修改指令会返回预览与确认码，核对后再发送 `确认 实际确认码`。Web 和机器人共用规则。按币种分开的机器人只能管理各自范围内的点位和免打扰，通知方式、连发和区间策略属于全局设置。

**已有应用的运维人员**可查看 [飞书发送逻辑](app/ethmonitor/feishu.py)。服务读取 `/etc/ethmonitor-v3/feishu.env` 和 `feishu-btc.env`。完整的币种专用变量（例如 `FEISHU_BTCUSDT_APP_ID`、`FEISHU_BTCUSDT_APP_SECRET`、`FEISHU_BTCUSDT_CHAT_ID`）优先，其次使用已绑定的 CLI 应用，最后才使用默认的 `FEISHU_APP_ID`、`FEISHU_APP_SECRET`、`FEISHU_CHAT_ID`。CLI 已接入但未绑定群时会报错。环境文件只保留在服务器，变更后重启 `ethmonitor-v3-feishu.service`。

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
