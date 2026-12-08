#!/bin/sh
# The client core in a sealed hold (core-run, central-00d6.2.6). Mounts: /core/client (the binary, ro), /hold.json
# (ro), /out (rw), and for L1 /eq and /inputs.jsonl (ro). $1 is the login address; the rest go to the binary (L1's
# --install, --script, --inputs). Refuses anything but a loopback-only namespace (exit 3: the binary never
# starts), then runs the binary with its stdout and stderr in /out/client.log, every password in /hold.json
# scrubbed, and exits with the binary's code, also written to /out/exit.txt.
E=/out
netstate(){ echo "--- interfaces"; cat /proc/net/dev; echo "--- ipv4 routes"; cat /proc/net/route; echo "--- ipv6 routes"; cat /proc/net/ipv6_route; }

# Fail closed, as stock/session.sh: loopback alone and no IPv4 route.
netstate > $E/network-before.txt
ifs=$(tail -n +3 /proc/net/dev | cut -d: -f1 | tr -d ' ' | tr '\n' ' ')
routes=$(tail -n +2 /proc/net/route | grep -c .)
if [ "$ifs" != "lo " ] || [ "$routes" != 0 ]; then
  echo "refused: ifs=[$ifs] ipv4_routes=$routes" > $E/client.log; echo 3 > $E/exit.txt; exit 3
fi

LOGIN=$1; shift
SCRUB=$(grep -o '"password": *"[^"]*"' /hold.json | sed 's/.*"\([^"]*\)"$/s|\1|[REDACTED]|g;/' | tr -d '\n')
{ /core/client --hold /hold.json --login "$LOGIN" --events $E/events.jsonl --stream $E/stream.jsonl "$@"; echo $? > /tmp/exit; } 2>&1 |
  sed "$SCRUB" > $E/client.log
code=$(cat /tmp/exit)
echo "$code" > $E/exit.txt
exit "$code"
