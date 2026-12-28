#!/usr/bin/env bash
# Read-only diagnostics. Do not print env, authentication config or SIP account files.
set -euo pipefail
printf '\n---OS---\n'; uname -sr; python3 --version
printf '\n---V3 STAGING FILENAMES---\n'
find /opt/ethmonitor-v3/staging/v3-work -maxdepth 2 -type f -name '*.py' -print 2>/dev/null || true
printf '\n---SERVICES---\n'
systemctl is-active ethmonitor-v3-sample ethmonitor-v3-feishu ethmonitor-v3-voip ethmonitor-v3-watchdog ethmonitor-v3-console ethmonitor-asterisk || true
printf '\n---LISTENERS---\n'; ss -lun | grep -E ':506[08]|:100[0-9][0-9]|:10100' || true
printf '\n---ASTERISK---\n'; command -v asterisk || true
if test -S /run/ethmonitor-asterisk/asterisk.ctl; then
  asterisk -C /etc/ethmonitor-v3/asterisk/asterisk.conf -rx 'core show version'
  asterisk -C /etc/ethmonitor-v3/asterisk/asterisk.conf -rx 'pjsip show endpoints'
fi
