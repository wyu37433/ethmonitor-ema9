#!/usr/bin/env bash
set -euo pipefail
ADB=${ADB:-adb}
"$ADB" devices -l
SERIAL=${ANDROID_SERIAL:?Set ANDROID_SERIAL to one verified device}
for key in ro.build.version.release ro.build.version.sdk ro.product.cpu.abilist sys.boot_completed; do printf '%s=' "$key"; "$ADB" -s "$SERIAL" shell getprop "$key"; done
"$ADB" -s "$SERIAL" shell ip route
"$ADB" -s "$SERIAL" shell dumpsys package com.tutpro.baresip | grep -E 'versionName=|versionCode=|minSdk=|targetSdk=' || true
