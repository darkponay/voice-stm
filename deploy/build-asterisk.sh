#!/usr/bin/env bash
# Build the Asterisk that Cisco STM runs, in a folder of its own (default: /opt/cisco-stm/asterisk).
#
#   bash deploy/build-asterisk.sh [PREFIX]
#
# Debian 13 has no asterisk package: this fetches one version's source from downloads.asterisk.org, checks
# its SHA-256 against the one written here, and compiles only the modules a SIP trunk needs. It installs no
# Debian package (cisco-apps installs the compiler and the libraries) and writes nothing outside PREFIX
# and a temporary folder. One job at a time: it must work on a small host (about 512 MB of memory).

set -euo pipefail

VERSION=22.12.0
SHA256=f8b2ba98aac6c4ff3376bc0a2868bea6ed577ca684efb7ec739ae6e8ce6e35e2
PREFIX=${1:-/opt/cisco-stm/asterisk}
URL=https://downloads.asterisk.org/pub/telephony/asterisk/releases/asterisk-$VERSION.tar.gz

die() { printf 'error: %s\n' "$*" >&2; exit 1; }

if [ -f "$PREFIX/VERSION" ] && [ "$(cat "$PREFIX/VERSION")" = "$VERSION" ]; then
    echo "Asterisk $VERSION is already in $PREFIX"
    exit 0
fi
for tool in gcc g++ make patch bzip2 pkg-config curl; do
    command -v "$tool" >/dev/null || die "$tool is missing (install or upgrade cisco-apps to level 5)"
done

BUILD=$(mktemp -d "${TMPDIR:-/var/tmp}/cisco-stm-asterisk.XXXXXX")
trap 'rm -rf "$BUILD"' EXIT
cd "$BUILD"
# The limits: a download that stalls ends here, with an error, instead of holding the installation for ever.
curl -fsS --retry 3 --connect-timeout 20 --speed-limit 1000 --speed-time 60 -o asterisk.tar.gz "$URL"
echo "$SHA256  asterisk.tar.gz" | sha256sum -c --quiet || die "the source downloaded is not the one expected"
tar -xzf asterisk.tar.gz --no-same-owner
cd "asterisk-$VERSION"

echo "Configuring..."
./configure --prefix="$PREFIX" --with-pjproject-bundled --with-jansson --with-srtp --without-x11 \
    > "$BUILD/log" 2>&1 || { tail -n 30 "$BUILD/log"; die "configure failed"; }
make menuselect.makeopts >> "$BUILD/log" 2>&1 || { tail -n 30 "$BUILD/log"; die "menuselect failed"; }

options=(--disable BUILD_NATIVE)
for category in ADDONS APPS CDR CEL CHANNELS CODECS FORMATS FUNCS PBX RES TESTS AGIS CORE_SOUNDS MOH EXTRA_SOUNDS UTILS; do
    options+=(--disable-category "MENUSELECT_$category")
done
for module in app_dial app_exec app_stack app_verbose chan_pjsip pbx_config \
    codec_alaw codec_ulaw codec_g722 codec_resample codec_a_mu format_pcm \
    func_callerid func_channel func_cut func_dialplan func_groupcount func_logic func_strings \
    func_pjsip_endpoint func_pjsip_aor func_pjsip_contact \
    res_crypto res_rtp_asterisk res_srtp res_timing_timerfd res_format_attr_opus res_format_attr_g729 \
    res_sorcery_astdb res_sorcery_config res_sorcery_memory res_sorcery_memory_cache res_statsd \
    res_http_websocket res_musiconhold res_pjproject res_pjsip res_pjsip_acl \
    res_pjsip_authenticator_digest res_pjsip_caller_id res_pjsip_dialog_info_body_generator \
    res_pjsip_diversion res_pjsip_dtmf_info res_pjsip_endpoint_identifier_ip res_pjsip_endpoint_identifier_user \
    res_pjsip_header_funcs res_pjsip_history res_pjsip_logger res_pjsip_nat res_pjsip_outbound_authenticator_digest \
    res_pjsip_outbound_registration res_pjsip_path res_pjsip_pubsub res_pjsip_refer res_pjsip_registrar \
    res_pjsip_rfc3326 res_pjsip_sdp_rtp res_pjsip_session res_pjsip_t38; do
    options+=(--enable "$module")
done
menuselect/menuselect "${options[@]}" menuselect.makeopts >> "$BUILD/log" 2>&1 ||
    { tail -n 5 "$BUILD/log"; die "menuselect refused a module (one unknown name, and it keeps every module)"; }

echo "Compiling (this takes a while)..."
nice -n 19 make -j1 >> "$BUILD/log" 2>&1 || { tail -n 40 "$BUILD/log"; die "the build failed"; }
rm -rf "$PREFIX.new"
nice -n 19 make install DESTDIR="$BUILD/root" >> "$BUILD/log" 2>&1 || { tail -n 30 "$BUILD/log"; die "make install failed"; }
mkdir -p "$(dirname "$PREFIX")"
mv "$BUILD/root$PREFIX" "$PREFIX.new"
rm -rf "$PREFIX.new/include"
echo "$VERSION" > "$PREFIX.new/VERSION"
chmod -R u=rwX,go=rX "$PREFIX.new"
rm -rf "$PREFIX.old"
[ ! -e "$PREFIX" ] || mv "$PREFIX" "$PREFIX.old"
mv "$PREFIX.new" "$PREFIX"
rm -rf "$PREFIX.old"
echo "Asterisk $VERSION is in $PREFIX"
