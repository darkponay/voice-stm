# Cisco STM

**Cisco SIP Trunk Manager** registers SIP trunks to telephone providers, and hands each one to
Cisco Unified Communications Manager (CUCM) as a SIP trunk of its own. CUCM cannot register a SIP
trunk with a user name and a password, as many providers ask. It is set on its config page, which
looks and works like CUCM's own administration pages, as Cisco PDM's, Cisco UMB's and Cisco CLM's.

Not a Cisco product.

```
admin's browser ── HTTPS ── Apache ── Cisco STM ── cisco-apps (login, time zone) ── CUCM publisher
                                          │ writes its files, reads its status
                                          ▼
 provider A ── SIP, registration ──┐             ┌── SIP, port 5071 ── CUCM nodes
                                   ├─ Asterisk ──┤
 provider B ── SIP, registration ──┘             └── SIP, port 5072 ── CUCM nodes
```

Asterisk is Cisco STM's own: its installer compiles it, with only the modules a trunk needs, in a
folder of its own. Nothing is set in Asterisk by hand. Cisco STM's configuration is in a database,
set on its pages. It is installed on the foundation of cisco-apps, next to the other applications, and
shares their login: one login page for all of them, one menu to go from one to another.

> Status: "Not tested" below lists what needs checking first.

## What it does, and what it never does

- **Device > Trunk**: one trunk per provider account: its server, user name and password (or
  recognition by IP address), numbers, codecs, number of calls. The list shows each trunk's status:
  registered or not, CUCM reachable or not, calls in progress. A saved password never follows a
  change of server or user name.
- **Apply Config** puts what is saved in service. If Asterisk does not load it, the previous
  configuration comes back. Calls in progress go on, unless a port or an address changed: Asterisk
  then starts again, and the page asks first.
- **System > SIP Settings**: this server's addresses and ports, the CUCM nodes, the emergency
  numbers.
- Each trunk's page lists what to set in CUCM. Cisco STM never writes to CUCM.

Also:

- Each trunk has a port of its own on CUCM's side: CUCM chooses the provider with a route pattern,
  as with any SIP trunk.
- Only the CUCM nodes' addresses may call out, and only the providers' addresses may call in.
- Calls to another country code are refused unless the trunk allows them. A number that is not the
  trunk's is replaced by its main number.
- Emergency numbers go through whatever a trunk's limits.
- If the first CUCM node does not answer, incoming calls go to the next.

Not included: voicemail, recording, conferences, phones; SIP over IPv6; creating the SIP trunk in
CUCM; users and roles of its own (CUCM decides who is an admin, and every admin has every right).

## Install

1. cisco-apps, installed and set up, once for all the applications of the server:
   https://github.com/darkponay/cisco-apps, version 1.2.0 or later (its README.md, "Install
   on Debian 13").
2. In Cisco Apps Administration, **Software Upgrades > Install/Upgrade**: paste this link,
   **Next**, **Install**.

   `https://github.com/darkponay/cisco-stm`

Cisco STM is then in the Navigation menu. There is nothing else to do on the server, and
nothing is asked: the host's name, the login, the administrators, the connection to CUCM and
the time zone are cisco-apps'.

The same on the server's command line, as root: `cisco-apps-install https://github.com/darkponay/cisco-stm`

By hand, for development, as root, from a copy of the repository: `bash deploy/install.sh`
(`--dry-run`: what it would do; nothing is changed).

What the installer (`deploy/install.sh`) does, in this order:

1. stops before any change if cisco-apps is missing or older than level 7
   (`cisco-apps-update --require 7`);
2. creates the system user `cisco-stm`;
3. copies the code to `/opt/cisco-stm/src` (owned by root), installs cisco-apps' library
   (`/opt/cisco-apps/src/client`) and Cisco STM in `/opt/cisco-stm/venv` (their Python
   libraries come from PyPI), and links `/usr/local/bin/cisco-stm`;
4. creates `/var/lib/cisco-stm` (mode 700, owned by `cisco-stm`), the database's folder;
5. compiles Asterisk in `/opt/cisco-stm/asterisk` (`deploy/build-asterisk.sh`: one version,
   checked by its SHA-256). It takes up to an hour on a small host, and is done again only
   when Cisco STM needs another version;
6. writes `/etc/cisco-stm/config.toml`, the bootstrap file (see "Configuration and
   secrets"), for cisco-apps' host name (`cisco-apps-update --host`). One already there is
   never overwritten, and its host name stays;
7. installs the systemd units `cisco-stm-asterisk.service` and `cisco-stm.service`, enables
   and (re)starts them; Asterisk only if it or its unit changed. The units they replace are
   kept as `.service.old`: local changes go in a drop-in (`systemctl edit cisco-stm`);
8. adds `www-data` to the `cisco-stm` group and Cisco STM's two Apache snippets,
   `/etc/apache2/<site>.d/cisco-stm.conf` and `/etc/apache2/<site>-ssl.d/cisco-stm-ssl.conf`
   (`<site>`: cisco-apps' site, `cisco-apps-update --site`), and restarts Apache only when
   they or the group changed, after `apache2ctl configtest`. If Apache refuses them, they
   are taken back;
9. writes the product file, `/etc/cisco-apps.d/cisco-stm.toml` (`shared_login = true`), and
   runs `cisco-apps-update`, which opens the login to Cisco STM and lists it in the
   "Navigation" menu;
10. checks that the login and Asterisk answer (`cisco-stm check`).

A snippet or a product file that differs from Cisco STM's is replaced, and kept as `.bak`:
the login needs this version's. The Debian packages, Apache's modules, the host's two sites,
their certificate and CUCM's images are cisco-apps': Cisco STM's installer never changes
them, nor the other applications' files. No secret file at any point: Cisco STM's own
settings are set on its pages.

### First setup

Open `https://svc.example.net/` and choose "Cisco SIP Trunk Manager" in Navigation. Then set
the CUCM nodes on **System > SIP Settings**, add a trunk on **Device > Trunk**, click **Apply
Config**, and add the SIP trunk in CUCM as the trunk's page says. The help (**Help >
Contents**, "To begin") takes you through it.

### Upgrade

The same as the install, with the same link: **Software Upgrades > Install/Upgrade** (or,
on the server's command line,
`cisco-apps-install https://github.com/darkponay/cisco-stm`). The page shows the version
installed and the one it found. When Cisco STM needs a newer cisco-apps, it says so:
upgrade cisco-apps first, in the same way (https://github.com/darkponay/cisco-apps). A
cisco-apps older than 1.2.0 has neither this page nor this command: upgrade it by hand,
once, as its README.md says ("Upgrade").

The settings and the data stay; cisco-stm restarts, and Asterisk only when it changed (its
restart cuts the calls in progress). `/etc/cisco-stm/config.toml` is left as it is: a
setting still in it that is no longer read there is ignored, and `cisco-stm check` and
`cisco-stm settings` name it.

From version 0.1 (it had a login page and CUCM settings of its own), the database is
upgraded when the new version starts: the trunks, their passwords and the SIP settings
stay, and Asterisk's files do not change; the CUCM settings, the CUCM account's password,
the administrators and the time zone are deleted, as cisco-apps has its own. That cannot
be undone: to be able to go back, copy `/var/lib/cisco-stm` first
(`systemctl stop cisco-stm`, `cp -a`, then `systemctl start cisco-stm`: the installation
keeps a copy of the installed version only when it runs). In CUCM, the account
`cisco-stm-api` and the `Cisco STM API` access control group are no longer used, unless
cisco-apps uses that account.

### Uninstall

As root, Cisco STM's own pieces only, in this order: the service; its snippets
and its product file, then Apache and the menu without them; then its
files and its user:

```bash
systemctl disable --now cisco-stm cisco-stm-asterisk   # stopped, and no longer started at boot
site=$(cisco-apps-update --site)                 # the sites' folders: <site>.d/ and <site>-ssl.d/
rm -f /etc/apache2/$site.d/cisco-stm.conf /etc/apache2/$site.d/cisco-stm.conf.bak
rm -f /etc/apache2/$site-ssl.d/cisco-stm-ssl.conf /etc/apache2/$site-ssl.d/cisco-stm-ssl.conf.bak
rm -f /etc/cisco-apps.d/cisco-stm.toml /etc/cisco-apps.d/cisco-stm.toml.bak
gpasswd -d www-data cisco-stm                    # Apache no longer opens Cisco STM's socket
apache2ctl configtest && systemctl restart apache2
cisco-apps-update                                # "Navigation" no longer lists Cisco STM
cp -a /var/lib/cisco-stm /root/cisco-stm.saved   # only if the database may be needed again
chown -R root:root /root/cisco-stm.saved          # (its user's number may be given to another user)
rm -f /etc/systemd/system/cisco-stm{,-asterisk}.service{,.old}
rm -rf /etc/systemd/system/cisco-stm{,-asterisk}.service.d   # a drop-in (systemctl edit cisco-stm), if any
systemctl daemon-reload
rm -f /usr/local/bin/cisco-stm
rm -rf /opt/cisco-stm /etc/cisco-stm /var/lib/cisco-stm
rm -rf /var/backups/cisco-apps/cisco-stm         # cisco-apps-install's copy of the previous version and its database
userdel cisco-stm                                # and its group, cisco-stm (www-data left it above)
```

The database goes with `/var/lib/cisco-stm`: copy it first, as above, if it may
be needed again. It holds the passwords set on the config page, so keep the copy
as private (`/root` is readable by root only). If `database.path` (in
`/etc/cisco-stm/config.toml`) names another folder, copy or delete that database
by hand.

Nothing shared is touched: cisco-apps' sites and their folders, the other
applications' snippets, `/var/www/cisco-apps` and the
Debian packages stay (cisco-apps installed them, for every application). The SIP
trunks set in CUCM stay, and their calls fail.

### Service, Apache and checks

```bash
journalctl -u cisco-stm-asterisk -f   # Asterisk: registrations refused, calls blocked
journalctl -u cisco-stm -f
curl --unix-socket /run/cisco-stm/http.sock http://localhost/health   # ready: the login and Asterisk answer
curl -s -o /dev/null -w '%{http_code} %{redirect_url}\n' -H 'Host: svc.example.net' http://127.0.0.1/stm/
                                  # 301 to https://svc.example.net/stm/
```

The service listens on the Unix socket `/run/cisco-stm/http.sock`
(`web.listen_socket`). Only members of the `cisco-stm` group (`www-data` joins it)
can reach it. Nothing of Cisco STM is served on port 80, so `/stm/` on port 80 is only redirected to HTTPS. No
other web application of this host should run as `www-data`, since `www-data`
can open the socket.

While cisco-apps does not answer, the pages say so (nobody can log in), and `/health` says
`"ready": false`. The calls go on: Asterisk needs neither cisco-apps nor Cisco STM's own service.

Run the command line as the `cisco-stm` user, so that the database files keep the
right owner:

```bash
alias cisco-stm='sudo -u cisco-stm /opt/cisco-stm/venv/bin/cisco-stm -c /etc/cisco-stm/config.toml'
cisco-stm check
cisco-stm trunks                            # each trunk's status; exit status 1 if one needs attention
```

(`sudo -u cisco-stm cisco-stm check` works too: the installer links
`/usr/local/bin/cisco-stm`, and `/etc/cisco-stm/config.toml` is the default.)

Network (the ports are those of "SIP Settings" and of each trunk):

| From | To | Ports |
|---|---|---|
| this host | the providers | what they ask (often UDP 5060), and their media (UDP) |
| the providers' addresses only | this host | UDP and TCP 5060, TCP 5061 (TLS), UDP 10000-10999 (media) |
| the CUCM nodes, both ways | this host | TCP and UDP 5071-5090 |
| phones and gateways, both ways | this host | UDP 10000-10999 (media) |

Behind NAT, set "Public Address" on "SIP Settings". Never open these ports to the whole Internet.

### Config page (HTTPS)

The config page's address, `web.admin_base_url` (`https://svc.example.net/stm/`), opens
Cisco STM's About page, through the host's login page (`https://svc.example.net/`,
cisco-apps') when nobody is logged in. That login is the one of every application of
the host: "Navigation" goes from one to another, and Logout ends it everywhere. Who may log
in, how CUCM checks the passwords and how long a session lasts: cisco-apps' README.md.
Cisco STM asks cisco-apps at each page, on a socket only its system user can reach, and never
sees a password. Every admin manages every trunk.

The pages look and work like CUCM's own administration pages, in English only.
Cisco STM shares the origin `https://svc.example.net` with the other applications: a form's token is worth nothing in another
one, and each has its own HTTPS marker and path.

## Configuration and secrets

Cisco STM is configured on its config page, with no secret file to fill. Two places:

- **The bootstrap file**, `/etc/cisco-stm/config.toml` (see `config.example.toml`):
  what Cisco STM needs before its database and pages exist. The installer writes
  it; edit it by hand only to change the config page's address or where Cisco STM
  listens (then `systemctl restart cisco-stm`): `database.path`, where the service
  listens (`web.listen_socket`, or `web.listen_host`, `web.listen_port` (8088) and
  `web.trusted_proxies`), and `web.admin_base_url`, the config page's own address
  (every form's origin is checked against it).
- **The config page**, for everything else, kept in the database:

  | Page | Settings |
  |---|---|
  | "System > SIP Settings" | `sip.*`: `sip.gateway_ip`, `sip.cucm_nodes`, `sip.external_address`, `sip.provider_port`... |

  The page shows where each value comes from ("database" or "default") and checks
  the values before saving. They go in service with “Apply Config”. The trunks are a table of
  the same database, with pages of their own.

The connection to CUCM, the administrators and the time zone are cisco-apps', set once for
every application (Navigation > Cisco Apps Administration). Cisco STM keeps the last ones it
was given (no password among them), to start without cisco-apps.

`cisco-stm settings` lists every setting with its value and where it comes from.

Passwords are kept in the database as they are, not encrypted: Cisco STM makes the database and its
`-wal` and `-shm` files readable by the `cisco-stm` user only (mode 600). The trunks' passwords are
also in Asterisk's files, `/var/lib/cisco-stm/asterisk/etc`, with the same rights. Backups must stay
as private: whoever reads one can make calls on your accounts. Passwords are never shown again on a
page, logged or printed by a command.

Unknown or misspelled settings in the file are refused, so a typo never falls
back to a default silently.

## Commands

```bash
cisco-stm settings                      # every setting the config page sets: its value, where it comes
                                        # from (database, default)
cisco-stm check                         # the shared login (cisco-apps), the database and Asterisk: 1 if the
                                        # login or Asterisk does not answer
cisco-stm trunks                        # each trunk's status: 1 if one needs attention (for a monitoring system)
cisco-stm asterisk-config               # Asterisk's first files (systemd runs it)
cisco-stm serve                         # the service (systemd runs it)
```

## Not tested

`tests/call_lab.sh` makes calls through the real Asterisk with a provider and two CUCM nodes it plays itself:
registration, numbers, refusals, call limit, emergency number, second node. Still to check:

- A registration and calls with a real provider, each way. How each provider writes the number called
  and takes the caller's number: the trunk's "Called Number Read From" and "Caller's Number Sent In".
- Calls with a real CUCM: the sound, transfers and hold.
- Two trunks to the same provider address, T.38 fax, TLS with SRTP.
- Emergency calls: test them with your provider's own procedure, never by calling the services.

## Development

```bash
python3 -m venv .venv
.venv/bin/pip install -e ../cisco-apps/client   # cisco-apps' library, from its clone
.venv/bin/pip install -e '.[test]'
.venv/bin/pytest
```

The login and the pages' common parts are cisco-apps' (`ciscoapps_client`). The settings
page and the installer are copied from Cisco CLM, itself from Cisco PRC, Cisco PDM and Cisco UMB; keep
fixes in step with them. The trunks
are in `trunks.py`, Asterisk's files in `generator.py`, Asterisk's control in `asterisk.py`.
`deploy/check-asterisk.sh` checks the generated files with a real Asterisk.
