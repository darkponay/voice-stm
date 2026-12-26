# Troubleshoot Cisco STM

Search this page for the words you see. "..." stands for a name, a number or a reason. Look first at the trunk's status,
on **Device > Trunk**: it says which side does not work, the provider's or CUCM's.

## First checks

On the server, as root. The first line that fails says where to look.

```bash
systemctl status cisco-stm --no-pager            # does the service run?
systemctl status cisco-stm-asterisk --no-pager   # does Asterisk run? The calls go through it
sudo -u cisco-stm cisco-stm check                # what it needs, one line each
sudo -u cisco-stm cisco-stm trunks               # the status of each trunk
curl --unix-socket /run/cisco-stm/http.sock http://localhost/health   # its state: "ready": true when all is well
journalctl -u cisco-stm -n 50 --no-pager         # its log, the last lines
journalctl -u cisco-stm-asterisk -n 50 --no-pager   # Asterisk's log: registrations and calls refused
systemctl status cisco-apps --no-pager           # the login page of every application
```

When all is well, `check` ends with these three lines (in short):

```
Login          cisco-apps answers on ...: CUCM publisher ..., time zone ...
Database       /var/lib/cisco-stm/cisco-stm.db: OK
Asterisk       Asterisk ...: OK ("cisco-stm trunks" for the trunks)
```

`"ready": true` means that the login and Asterisk answer. It says nothing about the trunks: `cisco-stm trunks` does.

Without the command line: **System > Installed Applications**, on Cisco Apps Administration, says whether Cisco STM
runs.

## The pages do not open

| What you see | Why | What to do |
|---|---|---|
| The browser finds nothing at `https://svc.example.net/` | Apache or the server is stopped | `apache2ctl configtest`, then `systemctl restart apache2` |
| "The common login of this server does not answer", or `cisco-apps does not answer on ...` from `cisco-stm check` | Cisco Apps' service is stopped: nobody can open the pages. The calls go on, and `/health` says `"ready": false` | `systemctl restart cisco-apps`; its log: `journalctl -u cisco-apps` |
| Apache's "Service Unavailable" at `/stm/` | Cisco STM's service is stopped. The calls go on | `systemctl restart cisco-stm`, then the first checks above |
| The login page comes back again and again | Cisco STM's Apache file is not the one of its installer | [Install it again](setup.md#install), with the same link |
| "cisco-stm is not among the applications of this server now" | Cisco STM was installed or upgraded a moment ago, or its product file, `/etc/cisco-apps.d/cisco-stm.toml`, is missing or wrong | Wait a minute. If it stays, install it again, with the same link |
| "HTTPS only." | The request did not come through Cisco STM's Apache file for HTTPS, or that file was changed. Or Cisco STM listens on a TCP address, and Apache's address is not in [`web.trusted_proxies`](reference.md#configuration-file) | Open `https://svc.example.net/stm/`. If it stays, install it again, with the same link |
| "Form refused (wrong origin)." | The address in the browser is not the one of `web.admin_base_url`: another name, or the IP address | Open the pages with the server's exact name: `cisco-apps-update --host` prints it |
| "The attempted action was a violation of security protocols and will not be allowed. ..." | The page was opened before your last login | Open the page again from the menu, then do it again |
| "This form was already sent, or its page is too old: nothing was done again." | A double click, or a page left open for long | Look at the page as it is now, then do it again if needed |
| "The rights cannot be checked: the list of administrators could not be read from CUCM for 15 minutes" | CUCM does not answer Cisco Apps. Your session is still there | [Cisco Apps' table on CUCM](https://github.com/darkponay/cisco-apps/blob/main/docs/troubleshoot.md#cucm) |
| "Not Found" at `/stm/` | `web.admin_base_url` is empty in `/etc/cisco-stm/config.toml`: there are no pages then | [Set it](reference.md#configuration-file), then `systemctl restart cisco-stm` |
| Your password is refused, nobody can log in | The login page is Cisco Apps' | [Its own table](https://github.com/darkponay/cisco-apps/blob/main/docs/troubleshoot.md#nobody-can-log-in) |
| CUCM's images are missing | They are Cisco Apps' | [Its own table](https://github.com/darkponay/cisco-apps/blob/main/docs/troubleshoot.md#images-of-cucm) |

To see whether Apache knows Cisco STM's address, on the server:

```bash
curl -s -o /dev/null -w '%{http_code} %{redirect_url}\n' -H 'Host: svc.example.net' http://127.0.0.1/stm/
# 301 https://svc.example.net/stm/
```

## The service does not start

`journalctl -u cisco-stm -n 50 --no-pager` shows a line that begins with `error:`. When the mistake is in the
configuration file, `sudo -u cisco-stm cisco-stm check` shows it too.

| What you see | Why | What to do |
|---|---|---|
| `configuration file not found: ...` | `/etc/cisco-stm/config.toml` is missing | Install it again, with the same link: the installer writes it |
| `...: invalid TOML: ...` | The file is not well written: a quote is missing, for example | Correct the line that the message names |
| `unknown setting(s) in [web]: ...`, or `unknown section or setting at top level: ...` | A name is misspelled: an unknown name is refused | Correct it: [the settings](reference.md#configuration-file) |
| `web.admin_base_url must be an https:// address such as ...` | This address begins with `http://`, or is not complete | Write it as `https://svc.example.net/stm` |
| `cannot open the database ...`, or `cannot create the database folder ...` | The service cannot write in the folder of `database.path`. It may write in `/var/lib/cisco-stm` only. (`cisco-stm check` does not have this limit: it may say "OK") | Put `/var/lib/cisco-stm/cisco-stm.db` back in `database.path`: Asterisk's files must stay there too |
| `... was created by a newer version of Cisco STM` | An older version was installed over a newer one, and the newer one changed the database | Install the newer version again |
| `run cisco-stm as the owner of ...`, from a command | The command was run as root. The files it leaves could stop the service | `sudo -u cisco-stm cisco-stm check` |
| `cannot read /etc/cisco-stm/config.toml: Permission denied`, from a command | The command was run by another user | The same |

After a correction: `systemctl restart cisco-stm`.

A warning `config.toml still sets ...`, or `config.toml still has a [cucm] section`, stops nothing. The setting is
ignored: it is on the pages, or on Cisco Apps Administration for what every application shares. Remove it from the file.

## The status of a trunk

On **Device > Trunk**, on the trunk's page and in `cisco-stm trunks`:

| What you see | Why | What to do |
|---|---|---|
| "Registered", "In service" | The provider's side works, and at least one CUCM node answers on the trunk's port | Nothing |
| "Refused by the provider: check the user name and the password" | The provider refused the registration: the user name, the authentication name, the password or the SIP domain is wrong, or the account is not open yet. Or the provider did not answer at all: Asterisk says the same in both cases | Look in the log which one it is: [After a refusal](#after-a-refusal) |
| "Not registered: the provider does not answer" | Nothing came back from the provider's server yet | Open the page again in a minute; if it stays, see [The provider does not answer](#the-provider-does-not-answer) |
| "The provider does not answer" | The same, on a trunk recognized by its IP address: the provider does not answer the SIP OPTIONS request ("are you there?") that Asterisk sends every minute | The same; ask the provider too whether it has your public address, and whether it answers OPTIONS |
| "CUCM does not answer on this trunk's port" | The provider's side works; the SIP trunk is not in CUCM yet, or is not set as the trunk's page says | See [CUCM does not answer](#cucm-does-not-answer) |
| "No CUCM node is set" | **CUCM Nodes** is empty: calls cannot reach CUCM | Fill it in on **System > SIP Settings**, **Save**, **Apply Config** |
| "Not applied yet" | The trunk is saved, and is not in service | **Apply Config** |
| "Disabled" | **Enabled** is not checked on its page | Nothing, or check it, **Save**, **Apply Config** |
| "Asterisk is not running", "Asterisk does not answer", "Asterisk is not installed" | No call passes, on any trunk | See [Asterisk does not run](#asterisk-does-not-run) |
| "Asterisk is starting", "Not read yet" | Asterisk or Cisco STM has just started | Open the page again in a minute |

### After a refusal

Look first at what the provider answered, on the server:

```bash
journalctl -u cisco-stm-asterisk --since "-1 hour" --no-pager
```

- "No response received from ...": the provider refused nothing, it did not answer. See
  [the next part](#the-provider-does-not-answer).
- Any other answer: compare the user name, the authentication name and the SIP domain with the provider's data. Type
  the password again, **Save**, then **Apply Config**.

Asterisk does not try again at once, so that the provider does not ban this server for its wrong passwords: it waits 5
minutes, or 10 when the provider answers "forbidden". The new password may be used only then. To try at once
(**the calls in progress on every trunk are cut**):

```bash
systemctl restart cisco-stm-asterisk
```

### The provider does not answer

Asterisk tries again every minute. Meanwhile, check on the trunk's page the **Server**, the **Port** and the
**Transport**, then on the server:

```bash
getent ahostsv4 sip.example.net                                       # does the name have an IPv4 address?
timeout 5 bash -c '</dev/tcp/sip.example.net/5061' && echo open       # TCP and TLS only: does the port answer?
```

- No address: the server's name is wrong, or this server's DNS does not know it.
- No "open": the firewall does not let this server out to the provider, or the port is wrong.
- UDP cannot be tested in this way: look in the firewall whether the packets leave, and whether the answers come back.
- With TLS, the provider's certificate must come from an authority that Debian trusts, and bear the name in **Server**.

### CUCM does not answer

Asterisk asks each node every 30 seconds, on the trunk's CUCM port. To see whether a node listens there, on the server,
with its address and the trunk's port (this tests TCP; UDP cannot be tested in this way):

```bash
timeout 5 bash -c '</dev/tcp/192.0.2.11/5071' && echo open
```

Compare CUCM with "To Set in Cisco Unified CM Administration", at the bottom of the trunk's page:

- the **Incoming Port** of the SIP Trunk Security Profile is the trunk's CUCM port;
- the SIP trunk uses this profile, and its **Destination Address** and **Destination Port** are this server's address
  and the same port;
- the profile's **Outgoing Transport Type** is the same as **Transport to CUCM** on **System > SIP Settings**;
- the SIP trunk was reset in CUCM after its last change;
- the SIP trunk runs on the nodes in **CUCM Nodes** (its device pool, or **Run On All Active Unified CM Nodes**);
- no firewall blocks this port between this server and the nodes, both ways.

If **First CUCM Port** or **Number of CUCM Ports** was changed on **System > SIP Settings**, look also at the trunk's
**CUCM Port**: it must be one of these ports. Else empty the field, **Save**, **Apply Config**, and type the new port in
CUCM.

## Incoming calls fail

| What you see | Why | What to do |
|---|---|---|
| No call comes in, and the trunk is "Registered" | The calls come from an address that is not the one of the provider's server: they are refused. Asterisk's log then says "No matching endpoint found", with this address | Ask the provider for its addresses, and type them in **Provider Addresses**. Never type an address that the provider does not confirm |
| No call comes in, and the log has no line about it | The call does not reach this server: the firewall does not send the provider's port to it, or **Public Address** is wrong | Open UDP and TCP 5060 (TLS: TCP 5061) from the provider's addresses, to this server |
| The caller hears that the number does not exist | CUCM received the call, and has nothing at this number | Compare **Numbers Sent to CUCM** with your directory numbers and translation patterns, and check the calling search space of CUCM's SIP trunk. If CUCM received another number: [The numbers are wrong](#the-numbers-are-wrong) |
| The caller hears a busy tone, and the log says "trunk3: call limit of 2 reached" | The trunk has its **Maximum Calls** | Raise it, if your contract allows more |
| The calls of one trunk arrive on another one. The pages say that both "take calls from the same address" | Two trunks have the same provider address, and the provider does not send back what tells them apart | Type in **Provider Addresses** of each trunk its own addresses, or ask the provider for another server |
| The phone stops ringing after 3 minutes | Cisco STM ends a call that nobody answers | Nothing: forward the calls earlier in CUCM |

The log is Asterisk's: `journalctl -u cisco-stm-asterisk -n 50 --no-pager`. In it, trunk3 is the trunk whose page has an
address that ends with `/trunks/3`.

## Outgoing calls fail

Call, then look at the last lines of `journalctl -u cisco-stm-asterisk -n 20 --no-pager`:

| What you see | Why | What to do |
|---|---|---|
| 911, 999 or another emergency number is refused | It is not in **Emergency Numbers**: it is then refused when the trunk already has its Maximum Calls, or when it begins with a blocked prefix. Or CUCM has no route pattern for it | Add it on **System > SIP Settings**, **Save**, **Apply Config**; check CUCM's route pattern |
| "trunk3: blocked call to 442079460123" | The number is of another country, or begins with a blocked prefix | **Allow International Calls**, or change **Blocked Prefixes** |
| "trunk3: blocked call to 639980012", for a number of your own country | The number came without a prefix: Cisco STM takes it for a full international number | Make CUCM send the number with its national prefix, or as +33639980012; check the trunk's **Country Code** and prefixes |
| "trunk3: call limit of 2 reached" | The trunk has its **Maximum Calls** | Raise it, if your contract allows more |
| "Call from CUCM on port 5075 matches no active trunk" | CUCM's SIP trunk uses a port that no trunk in service has | Compare the ports; click **Apply Config** if the trunk is "Not applied yet" |
| Some phones can call out, others cannot; or "No matching endpoint found", with a CUCM node's address | The calls of these phones leave from a CUCM node that is not in **CUCM Nodes**: they are refused | Type the addresses of all the nodes that run the Cisco CallManager service |
| No line in the log, and no sign of the call | The call did not reach this server | Look in CUCM: the route pattern, its partition, the SIP trunk's status |
| No line in the log, and the call reached the provider, which refuses it | The number called, or the caller's number, is not written as it expects. [Its answer](#see-the-sip-messages-of-a-call) says why | [The numbers are wrong](#the-numbers-are-wrong) |

## The numbers are wrong

After each change: **Save**, **Apply Config**, then call again.

| What you see | Why | What to do |
|---|---|---|
| The person called sees the trunk's main number, not the caller's | CUCM sent a number that is not one of the trunk's, an extension for example. Providers refuse the numbers that are not yours | Add the number to **Other Numbers**; make CUCM send the full external number (**External Phone Number Mask**, used by the route pattern) |
| The person called sees another number, or none | The provider reads the caller's number in another place | Try another choice of **Caller's Number Sent In** |
| The provider does not know the number called | It wants the number in another form | Change **Numbers Sent to the Provider** |
| The phones show the callers' numbers in a form that cannot be dialed | The form sent to CUCM is not the one of your dial plan | Change **Numbers Sent to CUCM**, on **System > SIP Settings** |
| A national number gets a wrong country code | The trunk's country or prefixes are not the ones of the place where it is | Correct **Country Code**, **International Prefix** and **National Prefix** |
| Incoming calls have the trunk's user name as the number called, or are all refused without a line in the log | The provider writes the number called in the To header | Set **Called Number Read From** to "The To header" |

## The sound is missing or bad

The sound of every call passes through this server, on the media ports (UDP 10000 to 10999 at first).

| What you see | Why | What to do |
|---|---|---|
| The phone hears nothing; the other person hears well | The provider's sound does not reach this server | Behind NAT, check **Public Address**; in the firewall, send the media ports to this server, from the provider's addresses (its sound may come from other addresses than its server) |
| The other person hears nothing; the phone hears well | The phone's sound does not reach this server, or does not leave for the provider | Open the media ports between the phones' networks and this server, and from this server to the provider |
| Nobody hears anything | Both; or the firewall rewrites the SIP messages | The two lines above; turn off the firewall's SIP inspection ("SIP ALG") for this traffic |
| No sound with a provider reached over a private line | This server gives its public address to it | Add the provider's network to **Local Networks** |
| The call ends as soon as it is answered, or never rings, and the numbers are right | The provider, the trunk and CUCM have no codec in common. G.729 and Opus are never converted | Check G.711 A-law or mu-law in **Codecs**, and allow it in CUCM's region |
| The voice menus do not take the keys | The two sides do not send the keys in the same way | Try another choice of **DTMF** |
| New calls fail, or have no sound, when there are many | No media port is free: a call uses 4 | Raise **Last Media Port**, and open the ports in the firewall |
| Every call fails, or has no sound, with TLS | The provider asks for encrypted sound, or does not take it | Change **Encrypted Media (SRTP)** |

A change of the public address, of the local networks or of a port makes Asterisk start again, and cuts the calls: the
page asks first.

## Apply Config is refused

The Status box says why. What was in service before stays in service, or comes back. What you saved stays saved.

| What you see | Why | What to do |
|---|---|---|
| "Asterisk did not load cucm-3-n1, trunk-3. The previous configuration is back in service." | Asterisk refused a value of the trunk whose page ends with `/trunks/3` | Read its log, `journalctl -u cisco-stm-asterisk -n 50`; correct the trunk, or uncheck its **Enabled**; then **Apply Config** |
| "Asterisk did not start again. The previous configuration is back in service." | Asterisk did not come back within 40 seconds after a change of a port, of an address or of the transport to CUCM | Its log; see also whether another program has the port: `ss -lntup` |
| "... The previous configuration is back, but Asterisk does not answer: see journalctl -u cisco-stm-asterisk." | No call passes now | [Asterisk does not run](#asterisk-does-not-run) |
| "Asterisk is not running." | Nothing was changed | [Asterisk does not run](#asterisk-does-not-run), then **Apply Config** again |
| "Another administrator is applying the configuration: try again in a moment." | One at a time | Wait a minute |
| "Asterisk is still loading the configuration. The result will show on the next page you open." | It takes more than 20 seconds, for a restart of Asterisk above all | Open the trunks' list again in a minute |

## A page does not save

The reason is under the field, or in the Status box. Nothing is saved until everything is right.

| What you see | What to do |
|---|---|
| "... - is Required. Please specify a value and try again." | Fill in the field that the message names |
| "Password and Confirm Password fields do not match." | Type the same password in both fields |
| "CUCM Port - must be unique. Please specify a unique value and try again." | Another trunk has this port: type another one, or empty the field to get a free one |
| "The item with key "3" was not found in the database. Please select another item to view." | The trunk was deleted meanwhile: go back to the list |
| "Every CUCM port is taken: raise “Number of CUCM Ports” on System > SIP Settings." | Raise it there (200 at most), or delete a trunk |
| "The provider ports, the CUCM ports and the media ports must all be different." | The ranges overlap: move one of them |
| "For another server or another user name, or to register again, type the password again: a saved password is never sent elsewhere." | Type the provider's password again |
| "Update failed. This trunk was changed by ... while this page was open. ...", or "... This configuration was changed by another administrator ..." | Another administrator saved the same page: make your changes again on the values shown |
| "The settings saved in the database cannot be used (...): the page shows those in service." | The database was changed by hand. **Saved Settings That Cannot Be Used** lists the saved values: correct the fields, then **Save** |

## Asterisk does not run

Its systemd unit is `cisco-stm-asterisk`. It starts Asterisk again by itself 2 seconds after it stops.

```bash
systemctl status cisco-stm-asterisk --no-pager
journalctl -u cisco-stm-asterisk -n 50 --no-pager
systemctl restart cisco-stm-asterisk        # cuts the calls in progress, if there are any
```

- A line that begins with "error:" is Cisco STM's, before Asterisk starts: the configuration file or the database
  cannot be used. See [The service does not start](#the-service-does-not-start).
- **Another program has a port**: `ss -lntup` shows the ports and the programs. Stop that program, or change the port
  on **System > SIP Settings**.
- **"Asterisk is not installed"**: `/opt/cisco-stm/asterisk` is missing. Install Cisco STM again, with the same link.
- **Asterisk's files were changed by hand or damaged**: delete them. They are written again from what is saved on the
  pages when Asterisk starts:

  ```bash
  systemctl stop cisco-stm-asterisk
  rm -r /var/lib/cisco-stm/asterisk/etc
  systemctl start cisco-stm-asterisk
  ```

## Installation and upgrade

These messages are in the "Installation Log" of the page "Installation Status". `error:` says what stopped the
installation, `WARNING:` what is still to be done.

| What you see | Why | What to do |
|---|---|---|
| "... needs cisco-apps level 8: upgrade Cisco Apps first.", "install or upgrade cisco-apps (level 8) first" | Cisco Apps is missing, or too old. Nothing was changed | [Upgrade Cisco Apps](https://github.com/darkponay/cisco-apps/blob/main/docs/setup.md#upgrade), then install Cisco STM again |
| "Cisco STM is installed for ... (web.admin_base_url in ...), not ...: to move it, edit web.admin_base_url there first" | The installer was run by hand with another `--host` | Leave `--host` out. To change the name: [Configuration file](reference.md#configuration-file) |
| An error of `pip` | The server cannot download the Python libraries from PyPI | Let it reach `pypi.org` and `files.pythonhosted.org`, port 443, then install again |
| It lasts, at "Compiling (this takes a while)..." | Asterisk is compiled: up to an hour on a small server. The version in service goes on meanwhile | Wait; you may leave the page |
| "the source downloaded is not the one expected" | The file fetched from `downloads.asterisk.org` is not the right one: a proxy or a filter may have changed it | Look at what stands between this server and the Internet, then try again |
| "the installer stopped (exit status ...)", and in the log "curl: ..." after "Asterisk: /opt/cisco-stm/asterisk" | The server cannot reach `downloads.asterisk.org`, or the download stalled | Open HTTPS to it in the firewall, then try again |
| "configure failed", "the build failed" | The lines above it say why: often no more disk space or memory | Make room, then try again |
| "Asterisk did not start" | Its last log lines are above this message | [Asterisk does not run](#asterisk-does-not-run) |
| "Cisco STM did not start (above: its last log lines; systemctl status cisco-stm)" | The service stops by itself. The lines above this message say why | [The service does not start](#the-service-does-not-start) |
| "Apache refused Cisco STM's snippets (above): they were taken back, apache2 was not restarted" | Apache does not accept its configuration with Cisco STM's two files. The other applications go on | The lines above this message name the file and the line. A file of your own in the same folder, such as `local.conf`, may be the cause: correct it, then install again |
| "Apache refuses its configuration (above; not Cisco STM's snippets: unchanged): apache2 was not restarted" | Another file of Apache is wrong | `apache2ctl configtest` names it. Correct it, then install again |
| "... a ServerAlias of theirs must name ..." | The server's name in Cisco Apps is not the one of `web.admin_base_url` | If the server changed its name, correct `web.admin_base_url` in `/etc/cisco-stm/config.toml`, then install again |
| "cisco-apps-update failed (above)" | Cisco Apps could not add Cisco STM to the login and the menu | Correct what the lines above it say, then run `cisco-apps-update` |
| `"cisco-stm check" found a problem (above)` | It is installed, but the login or Asterisk does not answer yet | `systemctl status cisco-apps cisco-stm-asterisk`, then the first checks above |

Refusals of a link, "Interrupted", the way back to the previous version:
[Cisco Apps](https://github.com/darkponay/cisco-apps/blob/main/docs/troubleshoot.md#installation-and-upgrade).

## Logs

```bash
journalctl -u cisco-stm -f              # as it comes: who changed what on the pages, what was refused
journalctl -u cisco-stm --since today   # today's
journalctl -u cisco-stm-asterisk -f     # Asterisk: registrations and calls refused
journalctl -t cisco-apps-install        # the installations and upgrades: who asked, how each one ended
```

Passwords are never logged. Asterisk's log holds the numbers of the calls that are refused.

Lines of `cisco-stm` worth knowing:

| Line | Meaning |
|---|---|
| `bjones changed the trunk Provider A (sip.example.net), with a new password` | the same with "added" and "deleted" |
| `bjones saved “SIP Settings”: sip.provider_port = 5160` | each setting changed, with its new value |
| `bjones applied the configuration`, then `(Asterisk started again)` if it did | an **Apply Config** that worked |
| `bjones applied the configuration: Asterisk did not load ...` | an **Apply Config** that was refused, and why |
| `trunks: Asterisk is not running`, then `trunks: Asterisk answers again` | said once when it stops, once when it is back |
| `cisco-apps does not answer on ...`, then `cisco-apps answers again on ...` | the same for the login |

### See the SIP messages of a call

When the provider asks for them, or to see how a number is written. This opens Asterisk's own command line:

```bash
sudo -u cisco-stm env LD_LIBRARY_PATH=/opt/cisco-stm/asterisk/lib \
    /opt/cisco-stm/asterisk/sbin/asterisk -C /var/lib/cisco-stm/asterisk/etc/asterisk.conf -r
```

1. Type `pjsip set logger on`.
2. Make the call. The messages of every trunk scroll by, with the numbers in clear.
3. Type `pjsip set logger off`, then `exit`. Never `core stop`: it cuts every call.
