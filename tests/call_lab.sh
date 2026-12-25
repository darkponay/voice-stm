#!/usr/bin/env bash
# Calls through a real Asterisk with Cisco STM's files, on a private network (no root, nothing leaves the host).
#   bash tests/call_lab.sh ROOT      ROOT: a Debian root folder with the build in /opt/cisco-stm/asterisk and the files
#                                    of "tests/make_check_config.py --calls" in /tmp/lab/etc
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
if [ "${2:-}" != inside ]; then
    echo 1000 > /proc/self/oom_score_adj
    exec unshare -Urmn --pid --fork --kill-child bash "$0" "$1" inside
fi
ROOT=$1
mount -t proc proc /proc
unshare -n sleep 110 &
sleep 0.3; PEER=$!
ip link add name stm0 type veth peer name lab0
ip link set lab0 netns $PEER
ip addr add 10.9.0.1/24 dev stm0; ip link set stm0 up; ip link set lo up
in_lab() { nsenter -t $PEER -n "$@"; }
for n in 11 12 21 99; do in_lab ip addr add 10.9.0.$n/24 dev lab0; done
in_lab ip link set lab0 up; in_lab ip link set lo up
for d in proc dev; do mount --rbind /$d "$ROOT/$d"; done
run() { env -i PATH=/usr/sbin:/usr/bin LANG=C.UTF-8 LD_LIBRARY_PATH=/opt/cisco-stm/asterisk/lib chroot "$ROOT" \
        /opt/cisco-stm/asterisk/sbin/asterisk -C /tmp/lab/etc/asterisk.conf "$@"; }
mkdir -p "$ROOT"/tmp/lab/{cache,agi,spool,log,run}; rm -f "$ROOT"/tmp/lab/log/*
STATUS=0
in_lab python3 "$HERE/call_lab.py" & LAB=$!
sleep 1
run -f > "$ROOT/tmp/lab/out" 2>&1 &
wait $LAB || STATUS=$?
for c in "pjsip show registrations" "pjsip show contacts" "group show channels"; do run -rx "$c" | grep -E "trunk|cucm" || true; done
grep -hE "WARNING|ERROR" "$ROOT"/tmp/lab/log/* | grep -v "Unable to load config\|key directory\|opening directory\|ccss\|indications\|musiconhold" | cut -c1-200 | sort | uniq -c | head -20 || true
exit $STATUS
