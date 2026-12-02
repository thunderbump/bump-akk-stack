#!/bin/sh
# One unattended stock RoF2 client session, run inside the stock-client container that joins a sealed hold
# (stock-run). Handed off by the stock-client automation thread (central-35hv); the steps are its
# session.sh as used for the 2026-12-02 runs.
#
# Mounts: /state (game copy and Wine prefix), /out (evidence, rw), /hold.json (the hold's account, ro).
# Env: FIGHT_CAP (s), RAT_X RAT_Y (screen position of a_large_rat001 after the walk), RUN_S WALK_S (s).
# Writes /out/network-before.txt, network-after.txt, timeline.txt, summary.txt (key=value; the last line is
# result=pass or result=fail step=NAME), screenshots, chatlog.txt, dbg.txt.
# Exit 0 = every step reached, 1 = a step failed, 3 = the network check refused (nothing started).
# Never starts LaunchPad.exe: eqgame.exe is run directly.
E=/out; G=/state/game; export DISPLAY=:99
CAP=${FIGHT_CAP:-90}; RAT_X=${RAT_X:-602}; RAT_Y=${RAT_Y:-500}; RUN_S=${RUN_S:-1.2}; WALK_S=${WALK_S:-1.5}
netstate(){ echo "--- interfaces"; cat /proc/net/dev; echo "--- ipv4 routes"; cat /proc/net/route; echo "--- ipv6 routes"; cat /proc/net/ipv6_route; }

# Fail closed: the client starts only in a namespace with loopback alone and no IPv4 route.
netstate > $E/network-before.txt
ifs=$(tail -n +3 /proc/net/dev | cut -d: -f1 | tr -d ' ' | tr '\n' ' ')
routes=$(tail -n +2 /proc/net/route | grep -c .)
if [ "$ifs" != "lo " ] || [ "$routes" != 0 ]; then
  echo "result=fail step=network ifs=[$ifs] ipv4_routes=$routes" >> $E/summary.txt; exit 3
fi

PW=$(sed -n 's/.*"password": *"\([^"]*\)".*/\1/p' /hold.json)
T(){ echo "$1 $(date -u +%H:%M:%S.%N)" >> $E/timeline.txt; }
S(){ echo "$1" >> $E/summary.txt; }
shot(){ xwd -root -silent | convert xwd:- $E/$1.png; }
click(){ xdotool mousemove $1 $2; sleep 0.25; xdotool mousedown 1; sleep 0.12; xdotool mouseup 1; }
cmd(){ xdotool key --delay 80 Return; sleep 0.4; xdotool type --delay 60 "$1"; sleep 0.3; xdotool key --delay 80 Return; }
collect(){ cp $G/Logs/dbg.txt $E/dbg.txt 2>/dev/null; chat > $E/chatlog.txt; netstate > $E/network-after.txt; }
fail(){ T "FAIL_$1"; S "result=fail step=$1"; shot fail-$1; wineserver -k; collect; exit 1; }
dbg(){ tr -d '\r' < $G/Logs/dbg.txt 2>/dev/null; }
chat(){ cat $G/Logs/eqlog_Clientab_*.txt 2>/dev/null | tr -d '\r'; }
# waitfor SOURCE PATTERN MIN_COUNT TIMEOUT_S
waitfor(){ n=0; while [ $n -lt $(($4*2)) ]; do [ "$($1 | grep -cE "$2")" -ge $3 ] && return 0; sleep 0.5; n=$((n+1)); done; return 1; }

Xvfb :99 -screen 0 1024x768x24 -nolisten tcp >/dev/null 2>&1 &
sleep 2
mkdir -p $G/Logs; : > $G/Logs/dbg.txt
cd $G; T launch
( DXVK_HUD=fps DXVK_LOG_PATH=$E WINEDEBUG=-all wine eqgame.exe patchme > $E/wine.log 2>&1 & )
waitfor dbg "INI file ./eqlsUIConfig.ini loaded" 1 60 || fail launch
sleep 6; shot 01-eula; click 677 608; sleep 3
for i in 1 2 3 4; do click 512 300; sleep 2.5; done; sleep 3
shot 02-mainmenu; click 641 358; sleep 4
click 700 357; sleep 0.4; for i in $(seq 14); do xdotool key --delay 50 BackSpace; done; xdotool type --delay 70 stockcap
click 645 420; sleep 0.4; printf %s "$PW" | xdotool type --delay 70 --file -; sleep 0.5
T login_click; click 641 473; sleep 6; shot 03-serverselect
click 322 301; sleep 1; T play_click; click 694 578
waitfor dbg "Starting char select" 1 150 || fail charselect
sleep 25; shot 04-charselect; T charselect
click 112 147; sleep 1.5
# A click that lands before the screen is ready does nothing, so retry until the client starts its zone connect.
for try in 1 2 3; do T enter_world_click_$try; click 126 630; waitfor dbg "Zone Connect" 1 15 && break; done
dbg | grep -q "Zone Connect" || fail enter_world
waitfor chat "You have entered" 1 150 || fail zonein
T zonein_logged; sleep 10; xdotool mousemove 700 250; shot 05-inzone
S "hmd_failures=$(dbg | grep -c 'Failed to init HMD')"

T sit; cmd "/sit"; sleep 4; shot 06-sit; T stand; cmd "/stand"; sleep 3
T run_down; xdotool keydown Up; sleep $RUN_S; xdotool keyup Up; T run_up; sleep 3
T walk_toggle; xdotool key --delay 80 ctrl+r; sleep 1
T walk_down; xdotool keydown Up; sleep $WALK_S; xdotool keyup Up; T walk_up; sleep 2
T run_toggle; xdotool key --delay 80 ctrl+r; sleep 1.5
xdotool mousemove 700 250; sleep 0.3; shot 07-before-click

T click_rat; click $RAT_X $RAT_Y; sleep 1.5; xdotool mousemove 700 250; sleep 0.3; shot 08-targeted
# The target window draws a red health bar here when something is targeted.
RED=$(convert $E/08-targeted.png -crop 150x4+412+510 -format "%[fx:mean.r-mean.b]" info:)
S "target_bar_redness=$RED"
[ "$(awk "BEGIN{print ($RED>0.25)}")" = 1 ] || fail target

T attack_on; cmd "/attack on"
# Approach: while the client keeps saying the target is too far, tap forward. Capped.
taps=0; seen=0; start=$(date +%s); kill=missing
while [ $(( $(date +%s) - start )) -lt $CAP ]; do
  chat | grep -q "You have slain" && { kill=seen; break; }
  # A server that sends no death message: the rat just leaves the target window. Give the message 2 s, then move on.
  if [ $(( $(date +%s) - start )) -gt 4 ]; then
    xwd -root -silent | convert xwd:- /tmp/t.png
    gone=$(convert /tmp/t.png -crop 150x4+412+510 -format "%[fx:(mean.r-mean.b)<0.05?1:0]" info:)
    if [ "$gone" = 1 ]; then sleep 2; chat | grep -q "You have slain" && kill=seen || kill=target_gone_no_slain_message; break; fi
  fi
  far=$(chat | grep -c "too far away")
  if [ $far -gt $seen ] && [ $taps -lt 12 ]; then
    seen=$far; taps=$((taps+1)); T tap${taps}_down; xdotool keydown Up; sleep 0.3; xdotool keyup Up; T tap${taps}_up; sleep 3.5
    seen=$(chat | grep -c "too far away")
  else sleep 1; fi
done
T fight_end_kill_$kill; shot 09-fight-end
S "kill=$kill taps=$taps hits=$(chat | grep -cE 'You (crush|hit|punch|strike|kick|bash|slash|pierce) a large rat')"
if [ $kill != seen ]; then T attack_off; cmd "/attack off"; sleep 2; fi
sleep 3
T camp; cmd "/camp"
waitfor dbg "completed camping" 1 60 || fail camp
waitfor dbg "Starting char select" 2 60 || fail charselect_after_camp
T charselect_after_camp; sleep 8; shot 10-charselect-after-camp
T quit; click 132 749; sleep 6; wineserver -k
collect
S "result=pass"; exit 0
