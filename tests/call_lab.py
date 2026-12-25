"""Calls through a real Asterisk running Cisco STM's files: this plays the provider and two CUCM nodes.
Run by tests/call_lab.sh, in a network of its own. Addresses: Cisco STM .1, CUCM .11 and .12, the provider .21,
a stranger .99 (10.9.0.0/24). Python's standard library only."""

import hashlib
import re
import socket
import sys
import threading
import time

STM, NODES, PROVIDER, STRANGER = "10.9.0.1", ("10.9.0.11", "10.9.0.12"), "10.9.0.21", "10.9.0.99"
USER, PASSWORD, REALM = "33100000000", "p;ss", "lab"
failed = []


def result(name, good, detail=""):
    print(("ok      " if good else "FAILED  ") + name + (f"   [{detail}]" if detail else ""), flush=True)
    if not good:
        failed.append(name)


def head(msg, name):
    found = re.search(rf"^{name}\s*:\s*(.*?)\r?$", msg, re.I | re.M)
    return found.group(1) if found else ""


def md5(text):
    return hashlib.md5(text.encode()).hexdigest()


def sdp(ip):
    return (f"v=0\r\no=- 1 1 IN IP4 {ip}\r\ns=-\r\nc=IN IP4 {ip}\r\nt=0 0\r\nm=audio 40000 RTP/AVP 8 101\r\n"
            "a=rtpmap:8 PCMA/8000\r\na=rtpmap:101 telephone-event/8000\r\na=sendrecv\r\n")


def reply(msg, code, ip, port, extra="", body=""):
    vias = re.findall(r"^(Via:.*?)\r?$", msg, re.I | re.M)
    to = head(msg, "To") + ("" if ";tag=" in head(msg, "To") or code == 100 else ";tag=lab")
    return ("\r\n".join([f"SIP/2.0 {code} X", *vias, f"From: {head(msg, 'From')}", f"To: {to}", f"Call-ID: {head(msg, 'Call-ID')}",
                         f"CSeq: {head(msg, 'CSeq')}", f"Contact: <sip:lab@{ip}:{port}>"]) + "\r\n" + extra
            + ("Content-Type: application/sdp\r\n" if body else "") + f"Content-Length: {len(body)}\r\n\r\n{body}")


class Side:
    """A SIP peer: it answers every call, and keeps what it received."""

    def __init__(self, ip, port, tcp):
        self.ip, self.port, self.tcp = ip, port, tcp
        self.invites, self.registered, self.contact, self.wrong = [], False, "", 0
        self.answers = {}  # call-id -> the answers to our own INVITE
        self.up = True

    def answer(self, msg, send):
        method = msg.split(" ", 1)[0]
        if method == "SIP/2.0":
            self.answers.setdefault(head(msg, "Call-ID"), []).append(msg)
        elif method in ("REGISTER", "INVITE") and self.ip == PROVIDER and not self.allowed(msg, method):
            name = "WWW" if method == "REGISTER" else "Proxy"
            send(reply(msg, 401 if name == "WWW" else 407, self.ip, self.port,
                       f'{name}-Authenticate: Digest realm="{REALM}", nonce="n1", algorithm=MD5\r\n'))
        elif method == "REGISTER":
            self.registered, self.contact = True, head(msg, "Contact")
            send(reply(msg, 200, self.ip, self.port, "Expires: 1800\r\n").replace(
                f"Contact: <sip:lab@{self.ip}:{self.port}>", f"Contact: {self.contact};expires=1800"))
        elif method == "INVITE":
            self.invites.append(msg)
            send(reply(msg, 200, self.ip, self.port, body=sdp(self.ip)))
        elif method != "ACK":
            send(reply(msg, 200, self.ip, self.port))

    def allowed(self, msg, method):
        auth = head(msg, "Authorization") or head(msg, "Proxy-Authorization")
        if not auth:
            return False
        parts = dict(re.findall(r'(\w+)="?([^",]+)"?', auth))
        good = md5(f"{md5(f'{USER}:{REALM}:{PASSWORD}')}:n1:{md5(method + ':' + parts['uri'])}") == parts["response"]
        self.wrong += not good
        return good

    # ----- the network -----

    def start(self):
        if self.tcp:
            self.server = socket.create_server((self.ip, self.port), reuse_port=False)
            threading.Thread(target=self.accept, daemon=True).start()
        else:
            self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.sock.bind((self.ip, self.port))
            threading.Thread(target=self.datagrams, daemon=True).start()
        return self

    def datagrams(self):
        while True:
            data, peer = self.sock.recvfrom(65535)
            self.answer(data.decode(errors="replace"), lambda m, p=peer: self.sock.sendto(m.encode(), p))

    def accept(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            if self.up:
                threading.Thread(target=self.stream, args=(conn,), daemon=True).start()
            else:
                conn.close()

    def stream(self, conn):
        self.conns = [*getattr(self, "conns", []), conn]
        data = b""
        while True:
            try:
                more = conn.recv(65535)
            except OSError:
                return
            if not more:
                return
            data = (data + more).lstrip(b"\r\n")
            while b"\r\n\r\n" in data:
                top, rest = data.split(b"\r\n\r\n", 1)
                size = int(head(top.decode() + "\r\n", "Content-Length") or 0)
                if len(rest) < size:
                    break
                data = rest[size:].lstrip(b"\r\n")
                try:
                    self.answer((top + b"\r\n\r\n" + rest[:size]).decode(), lambda m: conn.sendall(m.encode()))
                except OSError:  # down() closed it
                    return

    def down(self):
        self.up = False
        self.server.shutdown(socket.SHUT_RDWR)
        self.server.close()
        for conn in getattr(self, "conns", []):
            conn.close()

    # ----- our own calls -----

    def call(self, number, caller, port, hang=True):
        """Call Cisco STM: (the final code, its SDP answer)."""
        id = f"{number}-{time.monotonic_ns()}"
        if self.tcp:
            conn = socket.create_connection((STM, port), source_address=(self.ip, 0))
            threading.Thread(target=self.stream, args=(conn,), daemon=True).start()
            send, proto = (lambda m: conn.sendall(m.encode())), "TCP"
        else:
            send, proto = (lambda m: self.sock.sendto(m.encode(), (STM, port))), "UDP"

        def request(method, cseq, to_tag="", body=""):
            return (f"{method} sip:{number}@{STM}:{port} SIP/2.0\r\nVia: SIP/2.0/{proto} {self.ip}:{self.port};branch=z9hG4bK{id}{method}"
                    f";rport\r\nMax-Forwards: 70\r\nFrom: <sip:{caller}@{self.ip}>;tag=a\r\nTo: <sip:{number}@{STM}>{to_tag}\r\n"
                    f"Call-ID: {id}\r\nCSeq: {cseq} {method}\r\nContact: <sip:lab@{self.ip}:{self.port};transport={proto.lower()}>\r\n"
                    + ("Content-Type: application/sdp\r\n" if body else "") + f"Content-Length: {len(body)}\r\n\r\n{body}")

        send(request("INVITE", 1, body=sdp(self.ip)))
        code, final = 0, ""
        for _ in range(80):
            final = next((a for a in self.answers.get(id, []) if int(a.split(" ")[1]) >= 200), "")
            if final:
                break
            time.sleep(0.1)
        if final:
            code = int(final.split(" ")[1])
            tag = re.search(r";tag=[^;\s]+", head(final, "To"))
            tag = tag.group(0) if tag else ""
            send(request("ACK", 1, tag))
            if code == 200 and hang:
                time.sleep(0.2)
                send(request("BYE", 2, tag))
                time.sleep(0.3)
        return code


def last(side):
    msg = side.invites[-1] if side.invites else ""
    called = re.match(r"INVITE sip:([^@;>]+)", msg)
    caller = re.search(r"sip:([^@;>]+)@", head(msg, "From"))
    return called.group(1) if called else None, caller.group(1) if caller else None


provider = Side(PROVIDER, 5060, tcp=False).start()
first, second = (Side(ip, 5071, tcp=True).start() for ip in NODES)
stranger = Side(STRANGER, 5060, tcp=False).start()

for _ in range(200):
    if provider.registered:
        break
    time.sleep(0.1)
result("the provider accepts the registration (digest)", provider.registered and not provider.wrong, provider.contact)
time.sleep(1)

# Incoming
code = provider.call("0033123456789", "0612345678", 5060)
result("incoming: CUCM's first node gets +33 numbers", code == 200 and last(first) == ("+33123456789", "+33612345678"),
       f"{code} {last(first)}")
code = provider.call("33123456700", "0044207000000", 5060)
result("incoming: from abroad", code == 200 and last(first) == ("+33123456700", "+44207000000"), f"{code} {last(first)}")

# Outgoing (the provider asks for the password again on each call)
code = first.call("0612345678", "+33123456700", 5071)
result("outgoing: the number and the caller's", code == 200 and last(provider) == ("+33612345678", "+33123456700"),
       f"{code} {last(provider)}")
code = second.call("+33612345679", "1234", 5071)
result("outgoing: a caller not on the trunk shows the main number", code == 200 and last(provider) == ("+33612345679", "+33123456789"),
       f"{code} {last(provider)}")
seen = len(provider.invites)
for name, number in (("abroad", "0044207000000"), ("a blocked prefix", "0899123456")):
    code = first.call(number, "+33123456700", 5071)
    result(f"outgoing: {name} is refused", code >= 400 and len(provider.invites) == seen, str(code))
code = first.call("0612345678", "+33123456700", 5072)
result("outgoing: a port without a trunk is refused", code >= 400 and len(provider.invites) == seen, str(code))
code = stranger.call("0033123456789", "0612345678", 5060)
result("a stranger's call is refused", code != 200, str(code))

# The first node down: the call goes to the second one
first.down()
seen = len(second.invites)
code = provider.call("0033123456789", "0612345678", 5060)
result("incoming: the second node when the first is down", code == 200 and len(second.invites) == seen + 1, f"{code} {last(second)}")

# Two calls at most, and the emergency number all the same
codes = [second.call("0612345678", "+33123456700", 5071, hang=False) for _ in range(3)]
result("the third call at once is refused", codes[:2] == [200, 200] and codes[2] >= 400, str(codes))
code = second.call("15", "+33123456700", 5071)
result("the emergency number goes through", code == 200 and last(provider)[0] == "15", f"{code} {last(provider)}")

print("wrong passwords seen:", provider.wrong)
sys.exit(bool(failed))
