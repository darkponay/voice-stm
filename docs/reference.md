# Reference of Cisco STM

Where everything is, and how Cisco STM behaves exactly. To do something: [Use](use.md). When something is wrong:
[Troubleshoot](troubleshoot.md).

## Settings

They are set on **System > SIP Settings**, and kept in the database. The page shows each default beside its field, as
the **Suggested Value**. `cisco-stm settings` lists them all, and says where each value comes from: "database" (set on
this page) or "default".

| Field | Setting | Default | Values |
|---|---|---|---|
| This Server's Address | `sip.gateway_ip` | empty | an IPv4 address. It is only shown on the trunks' pages, in what to set in CUCM |
| CUCM Nodes | `sip.cucm_nodes` | empty | IPv4 addresses, 8 at most, tried in this order |
| Transport to CUCM | `sip.cucm_transport` | TCP | TCP or UDP |
| Numbers Sent to CUCM | `sip.cucm_format` | +33123456789 | one of the four [forms](use.md#choose-how-numbers-are-written) |
| First CUCM Port | `sip.cucm_port_first` | 5071 | 1024 to 65535 |
| Number of CUCM Ports | `sip.cucm_port_count` | 20 | 1 to 200: as many trunks at most |
| Public Address | `sip.external_address` | empty | an address or a name; empty when there is no NAT |
| Local Networks | `sip.local_networks` | 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16 | IPv4 networks reached without NAT |
| Provider Port (UDP and TCP) | `sip.provider_port` | 5060 | 1024 to 65535 |
| Provider Port (TLS) | `sip.provider_tls_port` | 5061 | 1024 to 65535 |
| First Media Port | `sip.rtp_first` | 10000 | 1024 to 65535 |
| Last Media Port | `sip.rtp_last` | 10999 | 1024 to 65535, after the first one; 4 ports per call |
| Emergency Numbers | `sip.emergency_numbers` | 112, 15, 17, 18, 114, 115, 119 | numbers of 2 to 6 digits |

- The page checks the values together before it saves them: the provider ports, the CUCM ports and the media ports must
  all be different.
- They go in service with **Apply Config**. A change of a port or of the number of ports, of **Transport to CUCM**, or
  of **Public Address** (and of **Local Networks**, when there is a public address) makes Asterisk start again.
- The trunks keep their CUCM port when **First CUCM Port** or **Number of CUCM Ports** changes. A trunk whose port is
  outside the new ones does not work with CUCM, and no page warns of it: give it another port on its page, then in
  CUCM.
- **Set to Default** puts every suggested value on the page. This Server's Address, CUCM Nodes and Public Address have
  none: they stay as they are. Nothing is saved before **Save**.
- A value equal to its default is not kept in the database: if a later version has a better default, you get it.
- The connection to CUCM, the administrators and the time zone are Cisco Apps', the same for every application
  (**Navigation > Cisco Apps Administration**). Cisco STM keeps the last ones it was given, without any password, to
  start when Cisco Apps does not answer.

## Configuration file

`/etc/cisco-stm/config.toml` holds only what Cisco STM needs before its database and its pages exist. The installer
writes it once, from `config.example.toml`, and never changes it afterwards. No password is in it. After a change by
hand: `systemctl restart cisco-stm`.

| Setting | As installed | What it is |
|---|---|---|
| `database.path` | `/var/lib/cisco-stm/cisco-stm.db` | the database, an absolute path. Asterisk's files are next to it, in `asterisk/` |
| `web.listen_socket` | `/run/cisco-stm/http.sock` | the Unix socket where Apache reaches the service |
| `web.listen_host` | `127.0.0.1` | the TCP address, used only when `web.listen_socket` is empty |
| `web.listen_port` | `8088` | the TCP port, in the same case |
| `web.trusted_proxies` | `127.0.0.1`, `::1` | over TCP only: the addresses Apache connects from. The pages refuse any other address |
| `web.admin_base_url` | `https://svc.example.net/stm` | the address of the pages, with the name of your server. The origin of every form is checked against it. Empty: no pages |

- An unknown or misspelled setting is an error, never ignored: the service does not start, and `cisco-stm check` says
  why.
- A setting of the pages, or of Cisco Apps, written in this file is ignored: `cisco-stm check` and `cisco-stm settings`
  name it.
- **Another name for the server**: only when Cisco Apps was installed again under this name (`cisco-apps-update --host`
  prints it). Change it in `web.admin_base_url`, then install Cisco STM again, with the same link: its Apache files are
  written for this name. Only the name may change: Apache serves the pages at `/stm/`.
- **Leave the database in `/var/lib/cisco-stm`**: the two systemd units can write nowhere else, and Asterisk's reads its
  files there.
- **Leave `web.listen_socket` as it is**: Cisco STM's two Apache files name this socket, and each upgrade writes these
  files again.
- `CISCO_STM_CONFIG` in the environment, or `-c FILE`, names another file for a command.

## The fields of a trunk

On the trunk's page. An asterisk (*) on the page marks the ones that must be filled in.

| Field | Default | Values |
|---|---|---|
| Name | | letters, digits, spaces and `. _ - ( )`, 50 characters at most, the first one a letter or a digit |
| Enabled | checked | without the check mark, the trunk is out of service |
| Provider Recognizes This Server By | Registration (user name and password) | or "IP address (no registration)" |
| User Name | | the part before the @; needed to register |
| Password | | needed to register; typed twice. Kept apart, never shown again |
| Authentication Name | empty | only if the provider gives one besides the user name |
| Registration Expires | 1800 | 60 to 86400 seconds |
| Server | | a host name or an IPv4 address |
| Port | empty | empty: 5060 (5061 with TLS), or the one the provider publishes in DNS |
| SIP Domain | empty | empty: the server |
| Outbound Proxy | empty | only if the provider asks for one |
| Transport | UDP | UDP, TCP or TLS |
| Encrypted Media (SRTP) | not checked | with TLS only |
| Provider Addresses | empty | names, addresses or networks (/8 at the largest) the provider's calls come from; empty: the server's own addresses |
| Main Number | | the full international number |
| Other Numbers | empty | international numbers, or ranges of 1000 numbers at most, like 33123456700-33123456799 |
| Country Code | 33 | 1 to 3 digits |
| International Prefix | 00 | 4 digits at most |
| National Prefix | 0 | 2 digits at most; empty where there is none |
| Called Number Read From | The request (Request-URI) | or "The To header" |
| Numbers Sent to the Provider | +33123456789 | one of the four forms |
| Caller's Number Sent In | From header | or the P-Asserted-Identity or Remote-Party-ID header |
| Maximum Calls | 2 | 1 to 1000, both ways together |
| Codecs | G.711 A-law, G.711 mu-law | also G.722, G.729 and Opus |
| DTMF | RFC 2833 / 4733 | also SIP INFO, In band, Automatic |
| T.38 Fax | not checked | |
| Allow International Calls | not checked | without the check mark, calls to another country code are refused |
| Blocked Prefixes | empty | prefixes in international form, digits only |
| CUCM Port | empty | empty: a free one of the CUCM ports is chosen |

A list takes 100 values at most. With "OVHcloud", **Server** is `siptrunk.ovh.net` at first, and **Numbers Sent to the
Provider** is 0033123456789.

## How a call is handled

**Incoming.** Asterisk recognizes the trunk by the address the call comes from. The call is refused when the trunk has
its Maximum Calls. The two numbers are rewritten for CUCM. The call goes to the first CUCM node, on the trunk's port,
and to the next one when this node does not answer or cannot take the call.

**Outgoing.** Only the addresses in **CUCM Nodes** may call. The port on which CUCM sends the call chooses the trunk.
Then, in this order: an emergency number goes through; the call is refused when the trunk has its Maximum Calls; it is
refused when the number begins with a blocked prefix; it is refused when the number is of another country and the trunk
does not allow it (numbers of 6 digits or less are allowed). The caller's number is kept when it is one of the trunk's
numbers, else it is replaced by the main number.

**How a number is read**, with the trunk's own country code and prefixes:

| The number | is taken as |
|---|---|
| begins with + | the full international number |
| has 6 digits or less | a short number: never changed |
| begins with the international prefix | the full international number, after the prefix |
| begins with the national prefix | a number of the trunk's country |
| anything else | the full international number, without the + |

**How a refused call ends** (the cause is a number of the standard Q.850):

| Cause | Why |
|---|---|
| 17, user busy | an incoming call, when the trunk has its Maximum Calls |
| 34, no circuit available | an outgoing call, when the trunk has its Maximum Calls |
| 21, call rejected | another country, or a blocked prefix |
| 28, invalid number | no digit in the number called |
| 3, no route | no trunk in service on this CUCM port |

A call that nobody answers ends after 3 minutes. The sound always passes through this server. It is converted only
between G.711 and G.722: G.729 and Opus pass as they are, so both sides must have them. A provider cannot transfer a
call through this server.

**Registrations.** They are asked again after 1 minute when the provider does not answer, after 5 minutes when it
refuses, and after 10 minutes when it answers "forbidden". The provider's server is tested every minute, and each CUCM
node every 30 seconds (SIP OPTIONS). Cisco STM reads all this from Asterisk every 15 seconds.

## Files and folders

| Path | What it is |
|---|---|
| `/opt/cisco-stm/src` | the code, owned by root |
| `/opt/cisco-stm/venv` | its Python environment |
| `/usr/local/bin/cisco-stm` | the command, a link into this environment |
| `/etc/cisco-stm/config.toml` | the [configuration file](#configuration-file): root writes it, the group `cisco-stm` reads it (mode 640) |
| `/var/lib/cisco-stm/` | the folder of the database, for the user `cisco-stm` only (mode 700) |
| `/var/lib/cisco-stm/cisco-stm.db`, `-wal`, `-shm` | the database: the settings, the trunks and their passwords (mode 600) |
| `/var/lib/cisco-stm/asterisk/etc` | Asterisk's configuration files, written by **Apply Config**. They hold the passwords too. Changes made by hand are lost |
| `/opt/cisco-stm/asterisk` | Asterisk, compiled by the installer; its version is in the file `VERSION` |
| `/run/cisco-stm-asterisk/` | Asterisk's control socket |
| `/run/cisco-stm/http.sock` | the socket where Apache reaches the service |
| `/run/cisco-apps.d/cisco-stm/apps.sock` | the socket where Cisco STM asks Cisco Apps who is logged in |
| `/etc/systemd/system/cisco-stm.service`, `cisco-stm-asterisk.service` | the two services. `.service.old`: the ones they replaced |
| `/etc/cisco-apps.d/cisco-stm.toml` | the product file: Cisco Apps reads it for the login and the **Navigation** menu |
| `/etc/apache2/svc.d/cisco-stm.conf` | Apache, port 80: sends `/stm/` to HTTPS |
| `/etc/apache2/svc-ssl.d/cisco-stm-ssl.conf` | Apache, port 443: the pages |
| `/var/backups/cisco-apps/cisco-stm/` | Cisco Apps' copy of the previous version and of its database |

`svc` is the first part of the server's name: `cisco-apps-update --site` prints it. A file of Apache or a product file
that the installer replaced is kept next to it, as `.bak`.

**To copy the database yourself**, as root: `systemctl stop cisco-stm` (the calls go on),
`cp -a /var/lib/cisco-stm /root/cisco-stm.saved`, then `systemctl start cisco-stm`. Keep the copy as private as the
original.

## Network

The ports are the defaults; those of **System > SIP Settings** and of each trunk count.

| From | To | Port | For |
|---|---|---|---|
| the administrators' browsers | this server | TCP 443 | the pages (TCP 80 only sends to 443) |
| this server | the providers | the port of each trunk (often UDP 5060), and the ports of their sound (UDP) | the registrations and the calls |
| the providers' addresses only | this server | UDP and TCP 5060, TCP 5061 (TLS), UDP 10000 to 10999 | the calls, and their sound |
| the CUCM nodes, both ways | this server | TCP 5071 to 5090 (UDP when **Transport to CUCM** is UDP) | the calls |
| the phones and gateways of CUCM, both ways | this server | UDP 10000 to 10999 | the sound |
| this server | GitHub, PyPI and `downloads.asterisk.org` | TCP 443 | the installation and the upgrades only |

Behind NAT, set **Public Address**, and send the providers' ports to this server in the firewall. **Never open these
ports to the whole Internet**: strangers try every open SIP port to make calls on your account. IPv4 only.

## The service and Apache

| Unit | What it does | When it stops |
|---|---|---|
| `cisco-stm` | the pages, and the reading of the trunks' status | the pages do not answer; the calls go on |
| `cisco-stm-asterisk` | Asterisk: the registrations and the calls | the calls are cut, and no call passes |

- Both run as the system user `cisco-stm`. systemd starts them with the server, and again when they fail: `cisco-stm`
  after 5 seconds, Asterisk after 2. Asterisk needs neither the other unit nor Cisco Apps.
- Put local changes of a unit in a drop-in (`systemctl edit cisco-stm`): the installer replaces the unit itself, and
  keeps the old one as `.service.old`.
- `cisco-stm` listens on the Unix socket `/run/cisco-stm/http.sock`. Only the members of the group `cisco-stm` can open
  it, and `www-data` (Apache) is one of them. No other web application of this server should run as `www-data`.
- Apache sends `https://svc.example.net/stm/` to this socket, and marks the request with the header
  `X-Cisco-Stm-Https`. A request without this mark is refused ("HTTPS only."). Nothing of Cisco STM is served on port
  80, except the redirection.
- Apache waits 30 seconds for an answer. An **Apply Config** that takes longer than 20 seconds goes on in the service,
  and the next page opened says how it ended.
- Cisco STM asks Cisco Apps at each page who is logged in, on a private socket, and never sees a password of CUCM.
- CUCM's images are Cisco Apps' too: Apache serves them from `/var/www/cisco-apps/cucm`. The pages work without them.

`http://localhost/health`, on the socket, gives the state of the service in JSON. It is not published by Apache.

| Key | What it says |
|---|---|
| `ready` | `true` when the login and Asterisk answer. Else `false`, and the HTTP status is 503 |
| `login (cisco-apps)` | "answers", "does not answer" or "not asked yet" |
| `asterisk` | "running", "not read yet", or what is wrong ("Asterisk is not running") |
| `jobs (seconds ago)` | when the trunks' status was last read, or why it was not |

## Passwords and security

- The providers' passwords are in the database and in Asterisk's files as they are, **not encrypted**. Only the system
  user `cisco-stm` can read these files (mode 600), and root. Keep your backups as private: whoever reads one can make
  calls on your accounts.
- A password is never shown again on a page, never logged, and never printed by a command. A saved password never
  follows a change of the server, the port, the SIP domain, the outbound proxy or the names: it must be typed again.
- No secret file is to be made: the passwords are typed on the pages.
- Who may log in, and how long a session lasts:
  [Cisco Apps](https://github.com/darkponay/cisco-apps/blob/main/docs/use.md#the-login). Every administrator manages
  every trunk.
- Each application of the server checks its own forms: a form of one is worth nothing in another.
- Calls are recognized by their address, never by the name the caller gives. Only CUCM's nodes may call out, and only
  the provider's addresses may call in.
- With TLS, the provider's certificate is checked against the authorities that Debian trusts (TLS 1.2).
- Between this server and CUCM, neither the SIP messages nor the sound are encrypted.

## What the installer does

Cisco Apps runs `deploy/install.sh`, as root. In this order:

1. It stops before any change if the server does not run Debian 13, or if Cisco Apps is missing or older than level 8
   (`cisco-apps-update --require 8`).
2. It creates the system user `cisco-stm`.
3. It copies the code to `/opt/cisco-stm/src`. It installs Cisco Apps' library and Cisco STM in `/opt/cisco-stm/venv`:
   their Python libraries come from PyPI. It links `/usr/local/bin/cisco-stm`.
4. It creates `/var/lib/cisco-stm`, the folder of the database.
5. It compiles Asterisk in `/opt/cisco-stm/asterisk`: one version, whose source is checked by its SHA-256. This takes up
   to an hour on a small server. It is done again only when Cisco STM needs another version.
6. It writes `/etc/cisco-stm/config.toml` for the server's name, which Cisco Apps gives (`cisco-apps-update --host`). A
   file already there is kept, and its name too.
7. It installs the two services, enables them and starts them. `cisco-stm` always restarts; Asterisk only if it or its
   unit changed. The files it replaces are kept as `.service.old`.
8. It adds `www-data` to the group `cisco-stm`, and writes the two Apache files. It restarts Apache only when these
   files or the group changed, after `apache2ctl configtest`. If Apache refuses the files, they are taken back.
9. It writes the product file, `/etc/cisco-apps.d/cisco-stm.toml`, and runs `cisco-apps-update`: the login then knows
   Cisco STM, and **Navigation** lists it.
10. It checks that the login and Asterisk answer (`cisco-stm check`).

An Apache file or a product file that differs from Cisco STM's is replaced, and kept as `.bak`: the login needs the ones
of this version.

It asks nothing. The Debian packages, Apache's modules, the two sites, their certificate and CUCM's images are Cisco
Apps': this installer never changes them, nor the files of the other applications.
