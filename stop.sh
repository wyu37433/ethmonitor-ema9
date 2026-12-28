#!/bin/bash
set -eu
test "$(id -u)" = 0 || exit 1
test -f /opt/ethmonitor-v3/.clean-v47-install || { echo 'No matching installation marker';exit 1; }
for name in ethmonitor-v3-pbx-probe.timer ethmonitor-v3-feishu-control-btc.service ethmonitor-v3-feishu-control.service ethmonitor-v3-watchdog.service ethmonitor-v3-sample.service ethmonitor-v3-price.service ethmonitor-v3-console.service ethmonitor-v3-voip.service ethmonitor-v3-feishu.service ethmonitor-asterisk.service;do
 if test -f "/etc/systemd/system/$name";then systemctl disable --now "$name";fi
done
echo "Stopped this release. Configuration, packages and data are retained."
