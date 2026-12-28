# ETHMonitor · EMA9 监听

从 2026-11-18 服务器备份恢复的 v47-quick-commands-20261112。监听 BTCUSDT 和 ETHUSDT 的 5 分钟、30 分钟已收盘 K 线。整根 K 线在 EMA9 上方或下方时识别方向，触线不触发。支持区间、点位、飞书和 Asterisk 电话告警。默认关闭通知和交易。

## 本地验证

在 macOS 或 Linux 的 Python 3.12+ 虚拟环境中，从仓库根目录执行以下命令。

```sh
python3 -m pip install -r requirements.txt
python3 -B verify_offline.py
cd app
python3 -B -m ethmonitor check-config
```

验证脚本只在测试进程内将语音目录指向项目自带的录音，校验 84 个文件，运行 412 项测试和模拟通知验收。生产环境仍使用 Asterisk 的语音目录。联网只读行情检查可在 app 目录执行 `python3 -B -m ethmonitor probe-market`。

## 部署范围

根目录的 preflight.sh、install.sh、check.py、stop.sh 和 clean-config.json 来自本地恢复工程，供全新 Ubuntu amd64 主机使用。安装器会安装软件、创建用户和 systemd 服务并配置本机 Asterisk。先审阅脚本，在空白主机运行 sudo bash preflight.sh。禁止直接覆盖已有实例。随附服务器使用的 Linux amd64 版 lark-cli 1.0.98。可用 sha256sum -c SHA256SUMS 校验文件。

原发布目录的 226 个文件与快照清单逐项匹配。仓库保留应用、前端、语音、测试和部署工具。面板地址改由 EM_PANEL_URL 配置，测试中的原服务器地址已替换。未收录历史部署补丁、现场报告、缓存、生产数据库、账号凭据和实际告警配置。重新部署需自行绑定飞书和 SIP。离线验收使用模拟回执，未验证线上通知或真实接听。
