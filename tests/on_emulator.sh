#!/usr/bin/env bash
set -u
adb install -g app/build/outputs/apk/release/app-release.apk
adb install -g app/build/outputs/apk/androidTest/release/app-release-androidTest.apk
adb logcat -c
adb shell am instrument -w app.autoclip.test/androidx.test.runner.AndroidJUnitRunner | tee out/result.txt
adb logcat -d > out/logcat.txt
grep -E "AndroidRuntime|FATAL|python" out/logcat.txt | tail -40
adb pull /sdcard/Android/data/app.autoclip/files/test out/ | tail -1
cat out/test/log.txt
grep -q "^OK" out/result.txt
