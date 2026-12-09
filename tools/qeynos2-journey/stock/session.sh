#!/bin/sh
# One unattended stock RoF2 client session, run inside the stock-client container that joins a sealed hold
# (stock-run). With ZONING and either RELOG or RESTART, a solo client considers and kills the Hills
# field rat, leaves its corpse, camps and re-enters the Hills.
#
# Mounts: /state (game copy and Wine prefix), /out (evidence, rw), /hold.json (the hold's account, ro: account,
# password and, for a second client, character; Clientab when absent).
# Env: FIGHT_CAP (s), RAT_X RAT_Y (screen position of spawn 10865, a_large_rat003, after the walk), RUN_S WALK_S (s),
# RELOG=1 to play the log-back-in round (stock-run --relog), DISPLAY_NUM (the X display number, 99).
# RESTART=1 starts a fresh client for round two. It writes /out/restart-request after the first client exits
# and waits for /out/restart-done or /out/restart-failed before the next login.
# ZONING=1 to cross into the Hills and back, CROSS_CAP (seconds per crossing, default 20).
# Two clients (stock-run --clients 2, central-enys): PEER names the other client's character and /barrier (rw) is
# shared. Each client touches /barrier/CHARACTER.zone, .target or .failed; AFTER_PEER=1 (the second client) waits
# for the peer's .zone before it launches. Both clients then wait for each other in the zone, target the nearest
# NPC with F8, wait for each other's target, and exit after Clientab says the scripted line.
# TWO_ZONES=1 (stock-run --clients 2 --zoning) gives ZONING=1 only to Clientab. Clientcd fights in
# Qeynos2 and touches /barrier/Clientcd.attack after /attack on. Clientab waits for that marker, then
# crosses into the Hills, targets with F8 and fights; once Clientcd is back at character select after its camp
# (/barrier/Clientcd.camped), it backs up into Qeynos2 (BACK_CAP s, default 40) and camps there.
# SHARED_FIGHT=1 has Clientcd enter during the solo kill's respawn, then both fight the respawn and camp: Clientcd
# first (/barrier/Clientcd.camp), Clientab CAMP_STAGGER s later (default 5).
# ENTER_DELAY is the interval from the solo chat timestamp to the Enter World click (default 7.0 s).
# KICK=1 (stock-run --kick) kicks the rat twice before /attack on; TARGET_CHANGE=1 (stock-run --target-change)
# switches to the other rat at the first hit, clears the target, then targets the rat again (central-k2i1).
# MERCHANT=1 sells the sword in slot 28 to Tubal Weaver, buys a Torch and relogs before camping again.
# DEATH=1 crosses at the wisp, dies, respawns at bind, then visits the Hills corpse and camps.
# CREATE_CHARACTER (stock-run --create) creates that character at select, enters North Qeynos and camps.
# L0=1 (stock-run --l0) idles in Qeynos2 without input, camps, enters again, idles, camps and quits (central-00d6.2.1).
# L1=1 (stock-run --l1) approaches a rat, says a line, walks, turns, runs, taps and walks into a wall, logging each input
# to /out/inputs.txt (central-00d6.4.1).
# Writes /out/network-before.txt, network-after.txt, timeline.txt, summary.txt (key=value; the last line is
# result=pass, result=fail step=NAME, or, when eqgame.exe had already exited at the failed step NAME,
# result=fail step=client_exited exit_status=N at=NAME), screenshots, chatlog.txt, dbg.txt.
# Exit 0 = every step reached, 1 = a step failed, 3 = the network check refused (nothing started).
# Never starts LaunchPad.exe: eqgame.exe is run directly.
E=/out; G=/state/game; D=${DISPLAY_NUM:-99}; export DISPLAY=:$D
X=/tmp/eqgame-exit  # eqgame.exe's exit status, written when it exits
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
ACCOUNT=$(sed -n 's/.*"account": *"\([^"]*\)".*/\1/p' /hold.json)
CHAR=$(sed -n 's/.*"character": *"\([^"]*\)".*/\1/p' /hold.json); CHAR=${CHAR:-Clientab}
T(){ echo "$1 $(date -u +%H:%M:%S.%N)" >> $E/timeline.txt; }
S(){ echo "$1" >> $E/summary.txt; }
shot(){ xwd -root -silent | convert xwd:- $E/$1.png; }
# Hover and hold for longer than a frame: with two clients on the CPU, character select ran at 5 fps and a 0.12 s
# press of Quit went unanswered (central-iezo native run 2, 20261203T234626Z).
click(){ xdotool mousemove $1 $2; sleep 0.4; xdotool mousedown 1; sleep 0.3; xdotool mouseup 1; }
cmd(){ xdotool key --delay 80 Return; sleep 0.4; xdotool type --delay 60 "$1"; sleep 0.3; xdotool key --delay 80 Return; }
collect(){ cp $G/Logs/dbg.txt $E/dbg.txt 2>/dev/null; chat > $E/chatlog.txt; netstate > $E/network-after.txt; }
# fail STEP: a step was not reached. A client that has already exited (a crash: central-igif saw status 139, a
# segfault inside lavapipe) is reported as that, with its exit status, not as the step it could no longer answer.
fail(){
  if [ -e $X ]; then T "FAIL_client_exited_at_$1"; S "result=fail step=client_exited exit_status=$(cat $X) at=$1"
  else T "FAIL_$1"; S "result=fail step=$1"; fi
  [ -n "$PEER" ] && touch /barrier/$CHAR.failed
  shot fail-$1; wineserver -k; collect; exit 1
}
dbg(){ tr -d '\r' < $G/Logs/dbg.txt 2>/dev/null; }
chat(){ cat $G/Logs/eqlog_${CHAR}_*.txt 2>/dev/null | tr -d '\r'; }
# waitfor SOURCE PATTERN MIN_COUNT TIMEOUT_S
waitfor(){ n=0; while [ $n -lt $(($4*2)) ]; do [ "$($1 | grep -cE "$2")" -ge $3 ] && return 0; sleep 0.5; n=$((n+1)); done; return 1; }
# peerwait EVENT TIMEOUT_S: the other client's /barrier/PEER.EVENT; fails at once if the other client failed.
peerwait(){ n=0; while [ $n -lt $(($2*2)) ]; do [ -e /barrier/$PEER.$1 ] && return 0; [ -e /barrier/$PEER.failed ] && return 1; sleep 0.5; n=$((n+1)); done; return 1; }

# cross KEY STEP: release the movement key as soon as the client starts a new zone connection.
cross(){
  n0=$(dbg | grep -c "Zone Connect -- 0")
  xdotool keydown "$1"
  polls=0
  cap=$((${CROSS_CAP:-20} * 10))
  while [ "$polls" -lt "$cap" ]; do
    sleep 0.1
    if [ "$(dbg | grep -c "Zone Connect -- 0")" -gt "$n0" ]; then
      xdotool keyup "$1"
      return
    fi
    polls=$((polls + 1))
  done
  xdotool keyup "$1"
  fail "$2"
}

# Record /loc before the first of two camps. After /camp, count character selects in the current client process.
camp(){
  r=$1
  if { [ "${RELOG:-0}" = 1 ] || [ "${RESTART:-0}" = 1 ]; } && [ $r = 1 ]; then  # where the camp leaves the client, as evidence for the relog round
    cmd "/loc"; sleep 1.5
    S "camp_loc$r=$(chat | grep "Your Location is" | tail -1 | sed 's/.*Your Location is //' | tr -d ' ')"
  fi
  T camp_$r; cmd "/camp"
  process_round=$r
  [ "${RESTART:-0}" = 1 ] && process_round=1
  waitfor dbg "completed camping" "$process_round" 60 || fail camp_$r
  waitfor dbg "Starting char select" $((process_round + 1)) 60 || fail charselect_after_camp_$r
  T charselect_after_camp_$r
  if [ -n "$loot_attempted" ]; then
    if chat | grep -qi 'Mouse control .*activated'; then fail loot_key_side_effect; fi
    if [ -n "$loot_summary_round" ]; then
      S "loot$loot_summary_round=$(($(chat | grep -c 'You have looted') - taken))"
      loot_summary_round=
    fi
  fi
  # Two zones: Clientab crosses back to Qeynos2 only once Clientcd has left it (central-4ahh).
  if [ "${TWO_ZONES:-0}" = 1 ] && [ "${ZONING:-0}" != 1 ]; then touch /barrier/$CHAR.camped; fi
  sleep 8; shot charselect-after-camp-$r
}

# leave: Quit at character select returns the client to server select; require its "Quitting normally" (a client that
# crashed loading character select, central-igif, never answers). Character select sometimes drops a click: answered
# Quits logged it within 1.2 s, and the spot is empty on server select, so retry after 5 s (central-g7o3).
leave(){
  S "hits=$(chat | grep -cE 'You (crush|hit|punch|strike|kick|bash|slash|pierce) a large (field )?rat')"
  for try in 1 2 3; do T server_select_$try; click 132 749; waitfor dbg "Quitting normally" 1 5 && break; done
  dbg | grep -q "Quitting normally" || fail server_select
  sleep 6; wineserver -k
  wait "$wine_pid"
  collect
  [ "$1" = restart ] && return
  S "result=pass"; exit 0
}

Xvfb :$D -screen 0 1024x768x24 -nolisten tcp >/dev/null 2>&1 &
sleep 2
if [ "${AFTER_PEER:-0}" = 1 ]; then T wait_peer_zone; peerwait zone 600 || fail peer_zone_before_launch; fi
login(){
  mkdir -p $G/Logs; : > $G/Logs/dbg.txt
  rm -f "$X"
  cd $G; T launch
  ( DXVK_HUD=fps DXVK_LOG_PATH=$E WINEDEBUG=-all wine eqgame.exe patchme >> $E/wine.log 2>&1; echo $? > $X ) &
  wine_pid=$!
  waitfor dbg "INI file ./eqlsUIConfig.ini loaded" 1 60 || fail launch
  sleep 6; shot 01-eula; click 677 608; sleep 3
  for i in 1 2 3 4; do click 512 300; sleep 2.5; done; sleep 3
  shot 02-mainmenu; click 641 358; sleep 4
  click 700 357; sleep 0.4; for i in $(seq 14); do xdotool key --delay 50 BackSpace; done; xdotool type --delay 70 "$ACCOUNT"
  click 645 420; sleep 0.4; printf %s "$PW" | xdotool type --delay 70 --file -; sleep 0.5
  T login_click; click 641 473; sleep 6; shot 03-serverselect
  click 322 301; sleep 1; T play_click; click 694 578
  waitfor dbg "Starting char select" 1 150 || fail charselect
  sleep 25; shot 04-charselect; T charselect
}
cd "$G"
login
# Keep the mouse over each control through the next frame after releasing the button.
choose(){ click "$1" "$2"; sleep 0.5; }

# OP_CharacterCreateRequest must bring up the race grid. Its human portrait covers
# a dark, empty part of the character list until the server answers.
create_character(){
  CHAR=$CREATE_CHARACTER
  T open_create
  click 126 484
  for i in $(seq 15); do
    sleep 1
    shown=$(xwd -root -silent | convert xwd:- -crop 32x28+42+240 -format '%[fx:mean.r>0.35]' info:)
    [ "$shown" = 1 ] && break
  done
  [ "$shown" = 1 ] || fail create_screen
  T create_screen
  sleep 5
  click 102 383; sleep 3  # male
  click 58 253; sleep 3   # human
  click 970 190; sleep 3  # monk
  choose 964 377; choose 898 399  # agnostic
  choose 964 402; choose 899 437  # North Qeynos
  # A checked Tutorial has yellow text (green minus blue 0.178, unchecked 0.061).
  # The city dropdown can consume the first click. Read the button away from hover.
  for try in 1 2 3; do
    xdotool mousemove 700 250; sleep 1
    off=$(xwd -root -silent | convert xwd:- -crop 48x12+873+493 -format '%[fx:mean.g-mean.b<0.11]' info:)
    [ "$off" = 1 ] && break
    [ "$try" = 3 ] || choose 895 498
  done
  [ "$off" = 1 ] || fail tutorial
  choose 512 712; xdotool type --delay 120 "$CHAR"
  sleep 1; shot create-character
  T submit_character
  click 898 581  # Enter World submits the name and character, then enters the zone.
}
shared=${SHARED_FIGHT:-0}
# Schedule against the chat timestamp, which is UTC with whole-second precision.
wait_after_slain(){
  delay=$(awk -v epoch="$1" -v offset="$2" -v now="$(date +%s.%N)" 'BEGIN {printf "%.3f", epoch + offset - now}')
  case "$delay" in
    -*) if [ "$3" = enter ] && awk "BEGIN {exit !($delay < -1)}"; then S "enter_late_s=${delay#-}"; fi ;;
    *) sleep "$delay" ;;
  esac
}
if [ "$shared" = 1 ] && [ "$AFTER_PEER" = 1 ]; then touch /barrier/$CHAR.charselect; fi
if [ -n "$CREATE_CHARACTER" ]; then
  create_character
  waitfor dbg "Zone Connect" 1 45 || fail create_enter_world
else
  click 112 147; sleep 1.5
  if [ "$shared" = 1 ] && [ "$AFTER_PEER" = 1 ]; then
    peerwait slain 600 || fail peer_slain
    wait_after_slain "$(cat /barrier/$PEER.slain)" "${ENTER_DELAY:-7.0}" enter
    S "enter_world_at=$(date +%s.%N)"
  fi
  # A click that lands before the screen is ready does nothing, so retry until the client starts its zone connect.
  for try in 1 2 3; do T enter_world_click_$try; click 126 630; waitfor dbg "Zone Connect" 1 15 && break; done
  dbg | grep -q "Zone Connect" || fail enter_world
fi
waitfor chat "You have entered" 1 150 || fail zonein
{ [ "${TWO_ZONES:-0}" = 1 ] || [ "$shared" = 1 ]; } && touch /barrier/$CHAR.zone
T zonein_logged; sleep 10; xdotool mousemove 700 250; shot 05-inzone
S "hmd_failures=$(dbg | grep -c 'Failed to init HMD')"

if [ -n "$CREATE_CHARACTER" ]; then
  click 627 337  # close the new character's Copy Layout window
  camp 1
  leave
fi

if [ "${MERCHANT:-0}" = 1 ]; then
  T open_merchant
  xdotool mousemove 515 330; sleep 0.4; xdotool mousedown 3; sleep 0.25; xdotool mouseup 3
  # The Purchase/Sell tab is yellow when the merchant window opens in this layout.
  for i in $(seq 12); do
    sleep 0.5
    open=$(xwd -root -silent | convert xwd:- -format '%[fx:p{164,103}.r>.9&&p{164,103}.g>.9&&p{164,103}.b<.1]' info:)
    [ "$open" = 1 ] && break
  done
  [ "$open" = 1 ] || fail merchant_open
  shot merchant-open
  T select_sword; click 488 459
  waitfor chat "Tubal Weaver tells you, .*for the Rusty Short Sword" 1 8 || fail merchant_sword
  T sell_sword; click 48 509
  waitfor chat "You receive .* from Tubal Weaver for the Rusty Short Sword" 1 8 || fail merchant_sale
  T select_torch; click 70 322
  waitfor chat "Tubal Weaver tells you, .*for the Torch" 1 8 || fail merchant_torch
  T buy_torch; click 48 509
  waitfor chat "You give .* to Tubal Weaver" 1 8 || fail merchant_purchase
  shot merchant-purchase
  T close_merchant; click 357 507; sleep 1
fi

# L0=1 (stock-run --l0, central-00d6.2.1): no input in the zone. About 60 s from the zone-in line to /camp, Enter World
# again from character select, the same idle, camp, and quit.
if [ "${L0:-0}" = 1 ] || [ "${MERCHANT:-0}" = 1 ]; then
  if [ "${L0:-0}" = 1 ]; then T idle_1; sleep 50; fi
  camp 1
  click 112 147; sleep 1.5
  # The first entry logged several "Zone Connect" lines: count connection starts only.
  for try in 1 2 3; do T enter_world_2_click_$try; click 126 630; waitfor dbg "Zone Connect -- 0" 2 15 && break; done
  [ "$(dbg | grep -c "Zone Connect -- 0")" -ge 2 ] || fail enter_world_2
  waitfor chat "You have entered" 2 150 || fail zonein_2
  T zonein_2_logged; sleep 10; xdotool mousemove 700 250; shot 11-inzone-2
  if [ "${L0:-0}" = 1 ]; then T idle_2; sleep 50; fi
  camp 2
  leave
fi

# L1=1 (stock-run --l1, central-00d6.4.1): the real client's approach, say, walk, turn, run, taps and wall for the client
# core's L1. Each input goes to /out/inputs.txt as "WALL_CLOCK KIND KEY_OR_TEXT", the time read just before xdotool
# sends it; stock-run puts it on the capture's clock. The client has no /face and turns at a frame-dependent rate, so
# the path needs no aim: a_large_rat003 (-928, 1279) stands 85 units straight ahead of the spawn's heading 0, and
# native's qeynos2.map is flat at Z 0 with the line y ~1270 clear from x -560 to the wall at x -1100 (whose end at
# y 1399 must not be passed). Heading is 2048 a circle and Right lowers it; three runs turned 538-551 with Left 0.76 s
# and 919-988 with Right 1.30 s, hence the holds below. A run hold T covers 29.9 T + 0.9 units (29.9 units/s steady,
# 8.6 lost in the start, about 9.4 coasted), a walk hold 12.7 T + 0.8.
LINE="Hello from L1"
I(){ echo "$(date +%s.%N) $1 $2" >> $E/inputs.txt; }
down(){ I key_down "$1"; xdotool keydown "$1"; }
up(){ I key_up "$1"; xdotool keyup "$1"; }
hold(){ down "$1"; sleep "$2"; up "$1"; }
press(){ I key "$1"; xdotool key --delay 80 "$1"; }
# The run toggle (Ctrl+R), held for more than a frame.
run_toggle(){ down Control_L; down r; sleep 0.3; up r; up Control_L; }
# A typed command: the time is the Return that sends it.
say_cmd(){ xdotool key --delay 80 Return; sleep 0.4; xdotool type --delay 60 "$1"; sleep 0.3; I command "$1"; xdotool key --delay 80 Return; }
# where: /loc (client-side, nothing sent) as "y x"; nonzero when the client does not answer within 5 s.
where(){
  n=$(chat | grep -c "Your Location is"); say_cmd "/loc"; waitfor chat "Your Location is" $((n + 1)) 5 || return 1
  chat | grep "Your Location is" | tail -1 | sed 's/.*Your Location is //' | awk -F, '{print $1 + 0, $2 + 0}'
}
if [ "${L1:-0}" = 1 ]; then
  T settle; sleep 2
  T approach; press Escape; sleep 1; say_cmd "/target a_large_rat003"; sleep 1.5; hold Up 2.51; sleep 5
  T say; press Escape; sleep 1.5; say_cmd "/say $LINE"; sleep 3; say_cmd "/target a_large_rat003"; sleep 1.5
  say_cmd "/say $LINE"; sleep 3; press Escape; sleep 1
  T walk; run_toggle; sleep 1.5; hold Left 0.73; sleep 3; hold Up 4; sleep 5
  T run; run_toggle; sleep 1.5; hold Up 8; sleep 5
  T taps; for i in 1 2 3; do hold Up 0.3; sleep 3; done
  # Run toward the wall to about 25 units short of it, then walk into it: about 2 s of travel and 2 s against it.
  T wall; hold Right 1.36; sleep 3; at=$(where) || fail loc_wall
  run_s=$(echo "$at" | awk '{t = ($2 + 1100 - 25 - 0.9) / 29.9; printf "%.2f", (t < 0.3 ? 0.3 : t)}')
  S "wall_from=$(echo "$at" | tr ' ' ,) wall_run=$run_s"
  hold Up "$run_s"; sleep 3; run_toggle; sleep 1.5; hold Up 4; sleep 5
  T camp_1; say_cmd "/camp"
  waitfor dbg "completed camping" 1 60 || fail camp_1
  waitfor dbg "Starting char select" 2 60 || fail charselect_after_camp_1
  T charselect_after_camp_1; sleep 8; shot charselect-after-camp-1
  leave
fi

hunt=0
if [ "${ZONING:-0}" = 1 ]; then
  if [ -z "$PEER" ] && { [ "${RELOG:-0}" = 1 ] || [ "${RESTART:-0}" = 1 ]; }; then hunt=1; fi
  if [ "${TWO_ZONES:-0}" = 1 ]; then
    T wait_peer_attack
    peerwait attack 600 && [ ! -e /barrier/$PEER.failed ] || fail peer_attack
  fi
  if [ "${DEATH:-0}" = 1 ]; then
    # /loc prints y, x, z. Wait for a fresh line before calculating the next movement.
    coordinate(){
      count=$(chat | grep -c "Your Location is")
      cmd "/loc"
      waitfor chat "Your Location is" $((count + 1)) 5 || return 1
      chat | awk -F ', *' -v field="$1" '/Your Location is / {sub(/^.*Your Location is /,""); loc=$field} END {print loc}'
    }
    # The north line keeps x. Strafe along it to the wisp's x without changing the zoning seed or its bind.
    for try in $(seq 8); do
      x=$(coordinate 2) || fail wisp_loc
      T wisp_x_$x
      step=$(awk -v x="$x" 'BEGIN {d=x+957; print (d<=4 ? 0 : d/36)}')
      [ "$step" != 0 ] || break
      xdotool keydown 94; sleep "$step"; xdotool keyup 94
    done
    awk -v x="$x" 'BEGIN {exit !(x>=-962 && x<=-953)}' || fail wisp_x
  fi
  T cross_out; cross Up cross_out
  waitfor chat "You have entered" 2 150 || fail zonein_hills
  T zonein_hills_logged; sleep 10; shot 06-hills

  if [ "${DEATH:-0}" = 1 ]; then
    # The arrival faces north at y -220. Step back so the wisp at -225 is ahead and in melee range.
    for try in 1 2 3 4; do
      y=$(coordinate 1) || fail wisp_loc
      step=$(awk -v y="$y" 'BEGIN {print (y <= -231 ? 0 : (y+233)/20)}')
      [ "$step" != 0 ] || break
      xdotool keydown Down; sleep "$step"; xdotool keyup Down
    done
    sleep 1; xdotool key --delay 80 F8; sleep 1
    T attack_wisp; cmd "/attack on"
    waitfor chat "You have been slain|You died" 1 "$CAP" || fail player_death
    T player_death
    waitfor chat "You have entered" 3 60 || fail respawn_at_bind
    T respawn_at_bind; sleep 8
    T return_to_corpse; cross Up return_to_corpse
    waitfor chat "You have entered The Qeynos Hills" 2 150 || fail corpse_zonein
    T corpse_zonein; sleep 8
    camp 1; leave
  fi

  if [ "${TWO_ZONES:-0}" != 1 ] && [ "$hunt" = 0 ]; then
    T target_hills; xdotool key --delay 80 F8; sleep 1.5; xdotool mousemove 700 250; sleep 0.3; shot 08-targeted
    RED=$(convert $E/08-targeted.png -crop 150x4+412+510 -format "%[fx:mean.r-mean.b]" info:)
    S "target_bar_redness=$RED"
    [ "$(awk "BEGIN{print ($RED>0.25)}")" = 1 ] || fail target_hills

    T cross_back; cross Down cross_back
    waitfor chat "You have entered" 3 150 || fail zonein_back
    T zonein_back_logged; sleep 10; shot 09-back
    camp 1
    leave
  fi
fi

# Two clients: both in the zone at once, each targets the nearest NPC, then both exit.
if [ -n "$PEER" ] && [ "${TWO_ZONES:-0}" != 1 ] && [ "$shared" != 1 ]; then
  touch /barrier/$CHAR.zone
  peerwait zone 600 || fail peer_zone
  T both_in_zone
  T target; xdotool key --delay 80 F8; sleep 1.5; xdotool mousemove 700 250; sleep 0.3; shot 08-targeted
  RED=$(convert $E/08-targeted.png -crop 150x4+412+510 -format "%[fx:mean.r-mean.b]" info:)
  S "target_bar_redness=$RED"
  [ "$(awk "BEGIN{print ($RED>0.25)}")" = 1 ] || fail target
  touch /barrier/$CHAR.target
  peerwait target 300 || fail peer_target
  T both_targeted
  if [ "${AFTER_PEER:-0}" != 1 ]; then T say; say_cmd "/say $TWO_CLIENT_SAY"; fi
  sleep 5; shot 09-both-targeted
  wineserver -k; collect
  S "result=pass"; exit 0
fi

if [ "$shared" != 1 ]; then
  T sit; cmd "/sit"; sleep 4; shot 06-sit; T stand; cmd "/stand"; sleep 3
fi
T run_down; xdotool keydown Up; sleep $RUN_S; xdotool keyup Up; T run_up; sleep 3
T walk_toggle; xdotool key --delay 80 ctrl+r; sleep 1
T walk_down; xdotool keydown Up; sleep $WALK_S; xdotool keyup Up; T walk_up; sleep 2
T run_toggle; xdotool key --delay 80 ctrl+r; sleep 1.5
xdotool mousemove 700 250; sleep 0.3; shot 07-before-click

# The target window draws a red health bar here when something is targeted. A click can go unregistered when two
# clients share the CPU (central-iezo: Clientcd at 10-12 fps missed its only click), so it is tried up to 3 times.
target_rat(){
  for try in 1 2 3; do
    if [ "$shared" = 1 ]; then
      T "${1}_$try"; xdotool key --delay 80 F8
    elif [ "${ZONING:-0}" = 1 ]; then
      T target_hills_$try; xdotool key --delay 80 F8
    else
      T click_rat_$try; click $RAT_X $RAT_Y
    fi
    sleep 1.5; xdotool mousemove 700 250; sleep 0.3; shot 08-targeted
    RED=$(convert $E/08-targeted.png -crop 150x4+412+510 -format "%[fx:mean.r-mean.b]" info:)
    [ "$(awk "BEGIN{print ($RED>0.25)}")" = 1 ] && break
    [ "$1" = target_respawn ] && sleep 0.2
  done
  S "target_bar_redness=$RED target_tries=$try"
  [ "$(awk "BEGIN{print ($RED>0.25)}")" = 1 ] || fail "$1"
}
target_rat target
if [ "$hunt" = 1 ]; then
  T consider; cmd "/consider"
  if waitfor chat "a large field rat .* -- " 1 6; then
    S consider_chat=seen
  else
    S consider_chat=missing
  fi
fi

# fight ROUND: /attack on, then approach while the client says the target is too far (capped), until the kill.
fight(){
  r=$1; slain_before=$(chat | grep -c "You have slain")
  if [ "$r" = shared ]; then peer_before=$(chat | grep -c "has been slain by"); fi
  if [ "$2" != noattack ]; then T attack_on_$r; cmd "/attack on"; fi
  if [ "${TWO_ZONES:-0}" = 1 ] && [ "${ZONING:-0}" != 1 ]; then touch /barrier/$CHAR.attack; fi
  taps=0; seen=$(chat | grep -c "too far away"); behind=$(chat | grep -c "cannot see your target")
  start=$(date +%s); kill=missing
  while [ $(( $(date +%s) - start )) -lt $CAP ]; do
    [ "$(chat | grep -c "You have slain")" -gt $slain_before ] && { kill=seen; break; }
    if [ "$r" = shared ] && [ "$(chat | grep -c "has been slain by")" -gt "$peer_before" ]; then kill=peer_slain; break; fi
    # A server that sends no death message: the rat just leaves the target window. Give the message 2 s, then move on.
    if [ $(( $(date +%s) - start )) -gt 4 ]; then
      xwd -root -silent | convert xwd:- /tmp/t.png
      # The bar's first 6 pixels: they stay red down to the last hit point (an 11 HP rat at 1 HP is 9%), while the
      # whole bar's mean read a 1 HP rat as gone (central-iezo native run 5, 20261204T000743Z).
      gone=$(convert /tmp/t.png -crop 6x4+412+510 -format "%[fx:(mean.r-mean.b)<0.05?1:0]" info:)
      if [ "$gone" = 1 ]; then
        sleep 2; [ "$(chat | grep -c "You have slain")" -gt $slain_before ] && kill=seen || kill=target_gone_no_slain_message
        if [ "$r" = shared ] && [ "$kill" != seen ] && [ "$(chat | grep -c "has been slain by")" -gt "$peer_before" ]; then kill=peer_slain; fi
        break
      fi
    fi
    far=$(chat | grep -c "too far away")
    if [ $far -gt $seen ] && [ $taps -lt 12 ]; then
      seen=$far; taps=$((taps+1)); T tap${r}_${taps}_down; xdotool keydown Up; sleep 0.3; xdotool keyup Up; T tap${r}_${taps}_up
      behind=$(chat | grep -c "cannot see your target"); sleep 3.5; seen=$(chat | grep -c "too far away")
    # A tap that carried the client past the rat leaves it behind ("You cannot see your target"): two clients on the
    # CPU render at 5-12 fps, so a 0.3 s press moves at least a 200 ms frame (central-iezo final runs 1 and 2). Back
    # up past it, so it is in front again; the same cap of 12 taps. Lines logged while it waits after a tap count.
    elif [ "$(chat | grep -c "cannot see your target")" -gt $behind ] && [ $taps -lt 12 ]; then
      taps=$((taps+1)); T back${r}_${taps}_down; xdotool keydown Down; sleep 0.3; xdotool keyup Down; T back${r}_${taps}_up
      behind=$(chat | grep -c "cannot see your target"); sleep 3.5; seen=$(chat | grep -c "too far away")
    else sleep 1; fi
  done
  if [ "$r" = solo ]; then
    [ "$kill" = seen ] || fail solo_kill
    stamp=$(chat | sed -n 's/^\[\([^]]*\)\] You have slain .*/\1/p' | tail -1)
    [ -n "$stamp" ] && date -u -d "$stamp" +%s > /barrier/$CHAR.slain.tmp &&
      mv /barrier/$CHAR.slain.tmp /barrier/$CHAR.slain || fail solo_kill
  fi
  T fight_end_${r}_kill_$kill; shot fight-end-$r
  if [ "$r" = shared ]; then S "kill_shared=$kill taps_shared=$taps"; else S "kill$r=$kill taps$r=$taps"; fi
  if [ $kill != seen ] && [ $kill != peer_slain ]; then T attack_off_$r; cmd "/attack off"; sleep 2; fi
  sleep 3
}
# approach MIN_Y PASS_Y TAP_S: tap forward until /loc reads y >= MIN_Y, at most 8 taps; fail unless y >= PASS_Y.
# Players do not walk through each other: the second client stops 3.1-3.5 units behind where it was last told the
# first is (native runs 2-6; Rust 7d72cf2 did not relay the first's moves, so it was held behind a stale position).
# With BLOCKED_STOP=1 a tap after the first that moves under 0.5 units means the
# client is held behind the other, and it stops there. With WALK_CHECK=1 a first tap of 0.5-4 units means the client
# is still walking (the run toggle after the walk went unregistered in Rust run 20261204T091227Z: 0.3 s taps moved
# 1.3-4.7 units), so it toggles run once, held for more than a frame. Only the first tap: later ones can be partly
# blocked (0.6 units in Rust run 20261204T093000Z, which wrongly toggled walk under the earlier rule).
approach(){
  taps=0; last=; toggled=0
  while :; do
    cmd "/loc"; sleep 1.5
    y=$(chat | grep "Your Location is" | tail -1 | sed 's/.*Your Location is \([-0-9.]*\),.*/\1/')
    [ "$(awk "BEGIN{print ($y >= $1)}")" = 1 ] || [ $taps = 8 ] && break
    if [ -n "$last" ] && [ $taps -gt 1 ] && [ "${BLOCKED_STOP:-0}" = 1 ] \
       && [ "$(awk "BEGIN{print ($y - $last < 0.5)}")" = 1 ]; then break; fi
    if [ "${WALK_CHECK:-0}" = 1 ] && [ $taps = 1 ] \
       && [ "$(awk "BEGIN{d = $y - $last; print (d > 0.5 && d < 4)}")" = 1 ]; then
      toggled=1; T approach_run_toggle; xdotool keydown ctrl keydown r; sleep 0.3; xdotool keyup r keyup ctrl; sleep 1
    fi
    last=$y; taps=$((taps + 1))
    T approach_${taps}_down; xdotool keydown Up; sleep $3; xdotool keyup Up; T approach_${taps}_up; sleep 1
  done
  S "approach_y=$y approach_taps=$taps approach_run_toggle=$toggled"
  [ "$(awk "BEGIN{print ($y >= $2)}")" = 1 ] || fail approach
}
# Both close in before the shared attack, so both swing from the start (in native run 1, 20261204T083151Z, Clientcd
# was still approaching when Clientab killed). The rat is at (-928, 1279), the players on x -925. Melee reach is 14.0
# units (bf50825 zone/aggro.cpp:1113 CombatRange: the larger size, the rat's 7, squared times 4), y 1265.4; but from
# y 1276 the rat is too far to the side ("You cannot see your target", native run 6, 20261204T093637Z), while 1272.8
# hit (native run 1). Clientab's solo kill leaves it at y 1266.6-1272.8; it takes 0.05 s taps (one frame at most,
# 3.2 units; some move nothing) while below 1269.5, so it ends in 1269.5-1272.7. Clientcd, about 30 away after its
# walk, takes 0.2 s taps to y >= 1268 or until Clientab holds it 3.1-3.5 units behind (native runs 2-6), so at
# 1266.0 or more, and fails below 1265.8 (13.6 units).
# Kick (stock-run --kick, central-k2i1): hotbar button 3 is Kick (Clientab_nativeq2.ini Page1Button3=J30, skill 30).
# The client itself refuses a Kick out of range ("Your target is too far away, get closer!") or inside its own reuse
# time, and sends nothing (native exploration run 20261204T115418Z), so the flow kicks only in range. After the walk
# it closes in by /loc without auto attack, so the kicks are the player's only damage until /attack on.
kick(){ T kick_$1; xdotool key --delay 80 3; }
kick_round(){
  # Kick reaches 14.0 units, y 1265.4 on x -925, and from y 1274.1 the client cannot see the rat and refuses every
  # Kick itself (Rust run 20261204T151904Z: a fourth 0.2 s tap moved 6.75 units, from 1267.4). So 0.2 s taps to
  # y 1262, then 0.05 s taps (at most 3.2 units each, as the shared fight's) to 1266: the player ends in 1266-1269.2.
  approach 1262 1262 0.2
  approach 1266 1266 0.05
  kick 1
  # The client sends the next Kick once its reuse time is over (8.5 s after the first in the exploration run), and
  # the chat log lags by seconds, so press once a second for 11 s: exactly one more Kick goes out.
  for i in $(seq 11); do sleep 1; kick press_$i; done
  sleep 2; shot kicks
  [ "$(chat | grep -c "You have slain")" -ge 1 ] || fight 1
}
# Target change (stock-run --target-change, central-k2i1): after the first hit on spawn 10865, target spawn 10863
# (a_large_rat001) without a new /attack on, clear the target, then target 10865 again with F8 (the nearest NPC).
# The chat log lags by seconds (1.7 s in native exploration run 20261204T124934Z) and the next swing comes 3 s after
# the first, so the first hit is read from the target bar: its right end turns dark once the rat is below full health.
first_hit(){
  T attack_on_swing; cmd "/attack on"
  taps=0; seen=$(chat | grep -c "too far away"); next=0; start=$(date +%s)
  while [ $(( $(date +%s) - start )) -lt $CAP ]; do
    xwd -root -silent | convert xwd:- /tmp/h.png
    [ "$(convert /tmp/h.png -crop 6x4+556+510 -format "%[fx:(mean.r-mean.b)<0.05?1:0]" info:)" = 1 ] && break
    far=$(chat | grep -c "too far away")
    if [ $far -gt $seen ] && [ $taps -lt 12 ] && [ "$(date +%s)" -ge $next ]; then
      taps=$((taps + 1)); T tap_swing_${taps}_down; xdotool keydown Up; sleep 0.3; xdotool keyup Up
      seen=$far; next=$(( $(date +%s) + 3 ))
    fi
    sleep 0.3
  done
  T first_hit_seen; shot first-hit
  S "first_hit_taps=$taps"
  [ $(( $(date +%s) - start )) -lt $CAP ] || fail first_hit
}
fastcmd(){ xdotool key --delay 40 Return; sleep 0.2; xdotool type --delay 40 "$1"; sleep 0.1; xdotool key --delay 40 Return; }
# full_bar: the target bar's right end is red, so the target is at full health (spawn 10863, not the hit 10865).
full_bar(){ xwd -root -silent | convert xwd:- /tmp/f.png
  [ "$(convert /tmp/f.png -crop 6x4+556+510 -format "%[fx:(mean.r-mean.b)>0.25?1:0]" info:)" = 1 ]; }
change_round(){
  first_hit
  # Typed at 25 ms a key, the name lost a character once ("I don't see anyone by that name", native run
  # 20261204T141156Z): retry once while the bar still shows the hit rat.
  for try in 1 2; do
    T target_other_$try; fastcmd "/tar a_large_rat001"; sleep 1; xdotool mousemove 700 250; sleep 0.3
    full_bar && break
  done
  # A server that ignores /tar (no OP_TargetCommand echo) leaves the client on 10865: carry on, so the comparison
  # lists the switch's differences.
  full_bar && switched=1 || switched=0
  shot 10-other; S "target_other_tries=$try target_other_switched=$switched"
  sleep 7
  T target_clear; xdotool key --delay 80 Escape; sleep 1; shot 11-cleared; sleep 5
  T target_again; xdotool key --delay 80 F8; sleep 1; xdotool mousemove 700 250; sleep 0.3; shot 12-again
  fight 1 noattack
}

# The Inventory tab has yellow lettering at this pixel in the saved 1024x768 layout.
inventory_open(){ xwd -root -silent | convert xwd:- -format '%[fx:p{149,112}.r>.9&&p{149,112}.g>.9&&p{149,112}.b<.1]' info: | grep -qx 1; }
loot_round(){
  stamp=$(chat | sed -n 's/^\[\([^]]*\)\] You have slain .*/\1/p' | tail -1)
  [ -n "$stamp" ] || return 0
  wait_after_slain "$(date -u -d "$stamp" +%s)" 2.5 loot  # chat rounds down to whole seconds
  empty=$(chat | grep -c 'You must first target a corpse to loot!')
  loot_attempted=1
  taken=$(chat | grep -c 'You have looted')
  T target_corpse_$1; xdotool keydown 94; sleep 0.3; xdotool keyup 94
  sleep 0.3; T loot_open_$1; cmd "/loot"
  deadline=$(( $(date +%s) + 12 ))
  while :; do
    if chat | grep -qi 'Mouse control .*activated'; then fail loot_key_side_effect; fi
    if [ "$(chat | grep -c 'You must first target a corpse to loot!')" -gt "$empty" ]; then
      S "loot$1=empty"; T loot_empty_$1; return
    fi
    inventory_open && break
    [ "$(date +%s)" -lt "$deadline" ] || fail loot_window_$1
    sleep 0.3
  done
  # Loot All closes both windows after the final item. A NO DROP item stays on the corpse
  # (native run 20261205T054123Z), so stop retrying after three clicks and use Done.
  for try in 1 2 3; do
    T loot_all_${1}_$try; click 63 432
    for i in $(seq 8); do sleep 0.5; inventory_open || break; done
    inventory_open || break
  done
  S "loot_all_tries$1=$try"
  if inventory_open; then T loot_done_$1; click 63 458; sleep 0.4; fi
  if inventory_open; then T loot_close_inventory_$1; click 502 91; sleep 0.4; fi
  inventory_open && fail loot_inventory_open
  loot_summary_round=$1  # camp reads the count after the client flushes its log
  T loot_finished_$1
}

if [ "${KICK:-0}" = 1 ]; then
  kick_round
elif [ "${TARGET_CHANGE:-0}" = 1 ]; then
  change_round
elif [ "$shared" = 1 ]; then
  if [ "$AFTER_PEER" = 0 ]; then
    peerwait charselect 600 || fail peer_charselect
    fight solo
    loot_round solo
    wait_after_slain "$(cat /barrier/$CHAR.slain)" 12 respawn
    target_rat target_respawn
    approach 1269.5 1269.5 0.05
  else
    peerwait target 300 || fail peer_target  # Clientab has closed in: its .target follows its approach
    WALK_CHECK=1 BLOCKED_STOP=1 approach 1268 1265.8 0.2
  fi
  touch /barrier/$CHAR.target
  peerwait target 300 || fail peer_target
  fight shared
else
  fight 1
fi
if [ "$shared" != 1 ] && [ "$hunt" = 0 ]; then loot_round 1; fi
# Two zones (central-4ahh, for central-lhyc): Clientab, level 2 after its Hills kill, backs up over the Hills line
# into Qeynos2 once Clientcd is back at character select, so the return meets no other player, and camps there.
if [ "${TWO_ZONES:-0}" = 1 ] && [ "${ZONING:-0}" = 1 ]; then
  T wait_peer_camped; peerwait camped 600 || fail peer_camped
  T cross_back; CROSS_CAP=${BACK_CAP:-40} cross Down cross_back
  waitfor chat "You have entered" 3 150 || fail zonein_back
  T zonein_back_logged; sleep 10; shot 09-back
fi
# Shared fight (central-4ahh, for central-vvlo): Clientcd camps first; Clientab camps CAMP_STAGGER s later, so Clientab
# is still in the zone when Clientcd's camp completes, and Clientcd when Clientab sits to camp.
if [ "$shared" = 1 ]; then
  if [ "$AFTER_PEER" = 1 ]; then touch /barrier/$CHAR.camp
  else T wait_peer_camp; peerwait camp 120 || fail peer_camp; sleep "${CAMP_STAGGER:-5}"; fi
fi
camp 1
if [ "${RESTART:-0}" = 1 ]; then
  leave restart
  cp "$E/dbg.txt" "$E/dbg-round1.txt"
  touch "$E/restart-request"
  for i in $(seq 200); do
    [ -e "$E/restart-failed" ] && fail restart
    [ -e "$E/restart-done" ] && break
    sleep 1
  done
  [ -e "$E/restart-done" ] || fail restart
  login
elif [ "${RELOG:-0}" != 1 ]; then
  leave
fi

# Round 2: enter at the camp position. Zoning clients record /loc and camp. The solo Qeynos2 client
# kills the respawned spawn 10865, loots and camps. Both leave character select for server select.
entry=2
connect="Zone Connect"
if [ "${TWO_ZONES:-0}" = 1 ]; then entry=4; connect="Zone Connect -- 0"; fi
if [ "$hunt" = 1 ]; then entry=3; connect="Zone Connect -- 0"; fi
chat_entry=$entry
[ "${RESTART:-0}" = 1 ] && entry=1
click 112 147; sleep 1.5
for try in 1 2 3; do T enter_world_2_click_$try; click 126 630; waitfor dbg "$connect" "$entry" 15 && break; done
[ "$(dbg | grep -c "$connect")" -ge "$entry" ] || fail enter_world_2
waitfor chat "You have entered" "$chat_entry" 150 || fail zonein_2
T zonein_2_logged; sleep 10; xdotool mousemove 700 250; shot 11-inzone-2
cmd "/loc"; sleep 1.5
S "relog_loc=$(chat | grep "Your Location is" | tail -1 | sed 's/.*Your Location is //' | tr -d ' ')"
if [ "${TWO_ZONES:-0}" = 1 ] || [ "$hunt" = 1 ]; then
  camp 2
  leave
fi
# The respawned rat stands at its spawn point, beside the camp: F8 targets the nearest NPC.
T target_2; xdotool key --delay 80 F8; sleep 1.5; xdotool mousemove 700 250; sleep 0.3; shot 12-targeted-2
RED=$(convert $E/12-targeted-2.png -crop 150x4+412+510 -format "%[fx:mean.r-mean.b]" info:)
S "target_bar_redness_2=$RED"
[ "$(awk "BEGIN{print ($RED>0.25)}")" = 1 ] || fail target_2
fight 2
[ "$kill" != seen ] || loot_round 2
camp 2
leave
