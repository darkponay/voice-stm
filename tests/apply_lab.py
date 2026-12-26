"""“Apply Config” on a real Asterisk: python apply_lab.py PREFIX FOLDER (tests/call_lab.sh's needs, no network).
A loop here starts Asterisk again when it stops, as systemd does (Restart=always)."""

import dataclasses
import subprocess
import sys
import threading
import time
from pathlib import Path

from voicestm.asterisk import Asterisk, AsteriskError
from voicestm.config import SipConfig
from voicestm.store import Store
from voicestm.trunks import Trunk, Trunks

prefix, folder = Path(sys.argv[1]), Path(sys.argv[2])
(folder / "run").mkdir(parents=True)
store = Store(folder / "voice-stm.db")
trunks = Trunks(store)
asterisk = Asterisk(folder / "voice-stm.db", trunks, prefix=prefix, run=folder / "run")
sip = SipConfig(cucm_nodes=("127.0.0.11",), provider_port=15060, provider_tls_port=15061, cucm_port_first=15071,
                cucm_port_count=3, rtp_first=20000, rtp_last=20099)
cfg = type("Cfg", (), {"sip": sip})()
starts, going, failed, proc = 0, True, False, None


def systemd():
    global starts, proc
    while going:
        starts += 1
        proc = subprocess.Popen([*asterisk.cli.command[:3], "-f"], env=asterisk.cli.env, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        proc.wait()
        time.sleep(2)


def result(name, good, detail=""):
    global failed
    failed |= not good
    print(("ok      " if good else "FAILED  ") + name + f"   [{detail}]", flush=True)


print("before it starts:", asterisk.refresh().problem)
asterisk.prepare(cfg)
threading.Thread(target=systemd, daemon=True).start()
for _ in range(40):
    if not asterisk.refresh().problem:
        break
    time.sleep(0.5)
result("it starts on the first files", not asterisk.live.problem, asterisk.live.problem or asterisk.version())
trunk = Trunk(name="Lab", username="u", server="127.0.0.21", port=15090, main_number="33123456789")
id = trunks.save(trunk, sip, "lab", "p;ss")
t = time.monotonic()
restarted = asterisk.apply(cfg)
result("a trunk is loaded without a restart", not restarted and starts == 1 and not asterisk.changed(cfg),
       f"{time.monotonic() - t:.1f} s")
asterisk.settle(2)
result("its status is read", asterisk.live.registrations.get(id) == "Unregistered", f"{dict(asterisk.live.registrations)} {asterisk.status(trunks.get(id))}")
t = time.monotonic()
cfg.sip = dataclasses.replace(sip, provider_port=15160)
restarted = asterisk.apply(cfg)
result("a port changes: Asterisk starts again", restarted and starts == 2 and "15160" in asterisk.cli.run("pjsip show transports"),
       f"{time.monotonic() - t:.1f} s")
# What Asterisk refuses: a codec it does not know, past the checks of the page
good = asterisk._written("trunks.conf")
bad = trunks.save(dataclasses.replace(trunk, name="Bad", codecs=("nonsense",)), sip, "lab", "x")
try:
    asterisk.apply(cfg)
    result("a refused configuration is taken back", False, "accepted")
except AsteriskError as exc:
    shown = asterisk.cli.run("pjsip show endpoints")
    result("a refused configuration is taken back", asterisk._written("trunks.conf") == good and f"trunk-{id} " in shown
           and f"trunk-{bad} " not in shown, str(exc))
trunks.delete(bad)
trunks.delete(id)
asterisk.apply(cfg)
shown = asterisk.cli.run("pjsip show endpoints") + asterisk.cli.run("pjsip show registrations")
result("a deleted trunk is gone", f"trunk-{id}" not in shown)
going = False
proc.terminate()
sys.exit(failed)
