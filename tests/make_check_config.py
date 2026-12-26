"""Write Asterisk files for deploy/check-asterisk.sh: python tests/make_check_config.py PREFIX FOLDER OUT, or
for tests/call_lab.sh: the same with --calls at the end.
(PREFIX and FOLDER as on the host where they are checked; OUT: where they are written now)."""

import sys
from pathlib import Path

from voicestm import generator
from voicestm.config import SipConfig
from voicestm.trunks import BY_IP, Trunk, check

prefix, folder, out = sys.argv[1:4]
sip = SipConfig(gateway_ip="127.0.0.1", cucm_nodes=("127.0.0.11", "127.0.0.12"), provider_port=15060, provider_tls_port=15061,
                cucm_port_first=15071, cucm_port_count=4, rtp_first=20000, rtp_last=20099, external_address="127.0.0.1")
common = {"main_number": "33123456789", "numbers": ("33123456700-33123456702",), "blocked_prefixes": ("33899",)}
trunks = [
    Trunk(name="Registered", username="33100000000", server="127.0.0.21", port=15090, cucm_port=15071, **common),
    Trunk(name="TLS", username="user", server="127.0.0.22", port=15091, transport="tls", srtp=True, did_source="to",
          caller_id_method="pai", codecs=("alaw", "g722", "opus", "g729"), cucm_port=15072, **common),
    Trunk(name="By address", auth_mode=BY_IP, server="127.0.0.23", transport="tcp", t38=True, caller_id_method="rpid",
          match_addresses=("127.0.0.23", "127.0.1.0/24"), cucm_port=15073, **common),
]
if "--calls" in sys.argv:
    sip = SipConfig(gateway_ip="10.9.0.1", cucm_nodes=("10.9.0.11", "10.9.0.12"), local_networks=("10.9.0.0/24",),
                    cucm_port_count=4)
    trunks = [Trunk(name="Lab", username="33100000000", server="10.9.0.21", cucm_port=5071, max_calls=2, **common)]
assert not [e for t in trunks for e in [check(t, sip)] if e]
files = generator.render(sip, [(n, t, "p;ss") for n, t in enumerate(trunks, 1)], prefix=prefix, state=folder,
                         run=f"{folder}/run", etc=f"{folder}/etc")
Path(out).mkdir(parents=True, exist_ok=True)
for name, text in files.items():
    if name == "logger.conf":  # a file the check can read
        text = "[general]\n[logfiles]\nmessages => notice,warning,error\n"
    Path(out, name).write_text(text, encoding="utf-8", newline="\n")
