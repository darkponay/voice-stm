#!/usr/bin/env bash
# Start a real Asterisk on configuration files Cisco STM generated, and check that it loads all of them.
#
#   bash deploy/check-asterisk.sh PREFIX FOLDER
#
# PREFIX: the build (deploy/build-asterisk.sh). FOLDER: what tests/make_check_config.py wrote, for these same
# paths. No call and no registration leaves this host: the providers are addresses of its loopback.
set -euo pipefail
PREFIX=$1; DIR=$2
export LD_LIBRARY_PATH=$PREFIX/lib
CONF=$DIR/etc/asterisk.conf
FAILED=0
cli() { "$PREFIX/sbin/asterisk" -C "$CONF" -rx "$1"; }
ok() { echo "ok      $*"; }
bad() { echo "FAILED  $*"; FAILED=1; }

mkdir -p "$DIR"/{cache,agi,spool,log,run}
"$PREFIX/sbin/asterisk" -f -C "$CONF" > "$DIR/out" 2>&1 &
PID=$!
trap 'kill $PID 2>/dev/null || true' EXIT
for _ in $(seq 1 40); do cli "core waitfullybooted" >/dev/null 2>&1 && break; sleep 0.5; done
cli "core show version" || { bad "it does not start"; tail -n 30 "$DIR/out" "$DIR"/log/* 2>/dev/null; exit 1; }

# What the files declare, against what Asterisk has.
declared() { awk -v t="$1" '/^\[/{n=substr($1,2,length($1)-2)} $1=="type"&&$3==t{print n}' "$DIR"/etc/t*.conf | sort -u; }
for kind in endpoint:endpoints transport:transports auth:auths registration:registrations; do
    shown=$(cli "pjsip show ${kind#*:}")
    for name in $(declared "${kind%:*}"); do
        grep -qE "[: ]$name([/ ]|$)" <<< "$shown" && ok "${kind%:*} $name" || bad "${kind%:*} $name"
    done
done
shown=$(cli "pjsip show identifies")
for name in $(declared identify); do grep -q "$name/" <<< "$shown" && ok "identify $name" || bad "identify $name"; done
for context in $(sed -n 's/^\[\(stm[^]]*\)\]$/\1/p' "$DIR/etc/extensions.conf"); do
    grep -q "Context '$context'" <<< "$(cli "dialplan show $context")" && ok "context $context" || echo "empty   context $context"
done
for app in $(grep -oE '(,|\?)[A-Z][A-Za-z]+\(' "$DIR/etc/extensions.conf" | tr -d ',?(' | sort -u); do
    grep -q "application(s) is (are) not registered" <<< "$(cli "core show application $app")" && bad "application $app" || ok "application $app"
done
for fn in $(grep -oE '\b[A-Z_]{3,}\(' "$DIR/etc/extensions.conf" | tr -d '(' | sort -u); do
    grep -q "No function" <<< "$(cli "core show function $fn")" && bad "function $fn" || ok "function $fn"
done
awk '/VmRSS|VmSize/{print "memory ", $1, $2, $3}' "/proc/$PID/status"
echo "--- its warnings and errors"
grep -hE "WARNING|ERROR" "$DIR/out" "$DIR"/log/* 2>/dev/null | sed 's/^\(.\{220\}\).*/\1/' | sort -u | head -n 40 || true
[ "$FAILED" = 0 ] && echo "Everything is loaded" || { echo "Something is missing"; exit 1; }
