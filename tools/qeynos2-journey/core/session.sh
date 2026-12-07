#!/bin/sh
# The client core in a sealed hold (core-run, central-00d6.2.6). Mounts: /core/client (the binary, ro), /hold.json
# (ro), /out (rw). $1 is the login address. Refuses anything but a loopback-only namespace (exit 3: the binary never
# starts), then runs the binary with its stdout and stderr in /out/client.log, the hold's password scrubbed, and
# exits with the binary's code, also written to /out/exit.txt.
E=/out
netstate(){ echo "--- interfaces"; cat /proc/net/dev; echo "--- ipv4 routes"; cat /proc/net/route; echo "--- ipv6 routes"; cat /proc/net/ipv6_route; }

# Fail closed, as stock/session.sh: loopback alone and no IPv4 route.
netstate > $E/network-before.txt
ifs=$(tail -n +3 /proc/net/dev | cut -d: -f1 | tr -d ' ' | tr '\n' ' ')
routes=$(tail -n +2 /proc/net/route | grep -c .)
if [ "$ifs" != "lo " ] || [ "$routes" != 0 ]; then
  echo "refused: ifs=[$ifs] ipv4_routes=$routes" > $E/client.log; echo 3 > $E/exit.txt; exit 3
fi

PW=$(sed -n 's/.*"password": *"\([^"]*\)".*/\1/p' /hold.json)
{ /core/client --hold /hold.json --login "$1" --events $E/events.jsonl --stream $E/stream.jsonl; echo $? > /tmp/exit; } 2>&1 |
  sed "s/$PW/[REDACTED]/g" > $E/client.log
code=$(cat /tmp/exit)
echo "$code" > $E/exit.txt
exit "$code"
