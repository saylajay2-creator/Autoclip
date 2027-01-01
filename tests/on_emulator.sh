#!/usr/bin/env bash
set -u
P=app.autoclip
adb install -g app/build/outputs/apk/release/app-release.apk
adb install -g app/build/outputs/apk/androidTest/release/app-release-androidTest.apk
adb logcat -c
try() { adb shell am instrument -w -e class app.autoclip.WholeAppTest#$1 $P.test/androidx.test.runner.AndroidJUnitRunner; }
screen() { adb shell uiautomator dump /sdcard/ui.xml > /dev/null 2>&1; adb shell cat /sdcard/ui.xml; }
press() { # tap the element with this text
  local b=$(screen | grep -oE "text=\"$1\"[^>]*bounds=\"[^\"]*\"" | head -1 | grep -oE '[0-9]+' | tail -4 | tr '\n' ' ')
  [ -n "$b" ] || return 1
  set -- $b; adb shell input tap $((($1 + $3) / 2)) $((($2 + $4) / 2))
}
try makesClips | tee out/result.txt
try choosesTagalog | tee out/result3.txt
try makesGameClips | tee out/result4.txt

echo "== the app is closed in the middle"
try leavesInTheMiddle | tee out/result2.txt
sleep 3; adb shell am start -n $P/.MainActivity > /dev/null; sleep 5
adb exec-out screencap -p > out/8-cut-off.png
press Continue && echo "Continue was offered" | tee out/resume.txt
sleep 12; adb exec-out screencap -p > out/9-continued.png

echo "== the phone kills only the process: it should come back by itself"
adb root > /dev/null; sleep 3; adb wait-for-device
adb shell input keyevent HOME; sleep 4
adb exec-out screencap -p > out/11-floating.png
adb shell dumpsys activity activities | grep -E "mode=pinned|windowingMode=pinned|pinned" | head -3
adb shell dumpsys activity activities | grep -qi "pinned" && echo "small window shown" | tee -a out/resume.txt
old=$(adb shell pidof $P); adb shell kill -9 $old
for i in $(seq 40); do sleep 3; new=$(adb shell pidof $P); [ -n "$new" ] && [ "$new" != "$old" ] && adb shell dumpsys activity services $P | grep -q "isForeground=true" && break; done
echo "process $old, then $new; foreground: $(adb shell dumpsys activity services $P | grep -c 'isForeground=true')" | tee -a out/resume.txt
[ -n "$new" ] && [ "$new" != "$old" ] && echo "came back" | tee -a out/resume.txt
adb shell am start -n $P/.MainActivity > /dev/null
for i in $(seq 60); do sleep 10; screen | grep -q 'text="Show report"' && break; done
press "Show report"; sleep 2; adb exec-out screencap -p > out/10-report.png
screen | grep -oE 'text="[^"]+"' | tr '\n' ' ' | tee -a out/resume.txt; echo

adb logcat -d > out/logcat.txt
grep -E "AndroidRuntime|FATAL|python" out/logcat.txt | tail -40
adb pull /sdcard/Android/data/$P/files/test out/ | tail -1
cat out/test/log.txt
grep -q "^OK" out/result.txt && grep -q "^OK" out/result2.txt && grep -q "^OK" out/result3.txt && grep -q "^OK" out/result4.txt && grep -q "Continue was" out/resume.txt && grep -q "came back" out/resume.txt && grep -q "small window" out/resume.txt && grep -q "clips made" out/resume.txt
