# Set up STM

In this order: install it, set what every trunk shares, add a trunk, put it in service, add it in CUCM, then call.

The examples use `svc.example.net` for the server. Put your own name in its place.

## Before you begin

- Voice Apps is installed on the server and set up:
  https://github.com/darkponay/voice-apps, version 1.3.0 or later (its
  [Set up](https://github.com/darkponay/voice-apps/blob/main/docs/setup.md)).
- The server reaches the Internet over HTTPS: GitHub (this repository), `pypi.org` and `files.pythonhosted.org`
  (Python's libraries), `downloads.asterisk.org` (Asterisk's source). Asterisk is compiled on the server, which takes
  up to an hour on a small one.
- No other program of the server uses the ports of the calls: 5060, 5061, 5071 to 5090, and UDP 10000 to 10999. (You
  can choose others on the pages.)
- From the provider: its SIP server, your numbers, the number of calls at the same time that your contract allows, and
  either a user name and a password, or its agreement to recognize your public IP address. Ask also which addresses its
  calls and its sound come from, and how it writes the numbers.
- In the firewall, the ports of the [Network](reference.md#network) table, from the provider's addresses only. Never
  open them to the whole Internet.
- In CUCM, an account that may add a SIP trunk and a route pattern. STM itself changes nothing in CUCM.

## Install

1. Open Voice Apps Administration, `https://svc.example.net/voice-apps/`, then **Software Upgrades > Install/Upgrade**.
2. Paste this link, then **Next**:

   `https://github.com/darkponay/voice-stm`

3. The page says what it found. Click **Install**, and wait for "Installation Status" to say "Installation successful:
   SIP Trunk Manager 0.3.0 is installed and running." (with the version you install). You may leave the page meanwhile:
   the installation goes on.

The first installation takes up to an hour on a small server, as Asterisk is compiled there. Apache restarts at the end:
every application of the server is unreachable for a few seconds.

STM is then in the **Navigation** menu, as "SIP Trunk Manager". Nothing else is to be done on the server, and nothing is
asked: the host's name, the login, the administrators, the connection to CUCM and the time zone are Voice Apps'.

The same on the server's command line, as root: `voice-apps-install https://github.com/darkponay/voice-stm`

(What the installer does: [reference](reference.md#what-the-installer-does). By hand, for development:
[develop](develop.md#install-by-hand).)

## First setup

1. Open `https://svc.example.net/`, choose "SIP Trunk Manager" in **Navigation**, and log in with your CUCM account. The
   About page opens, with "Trunks: none yet".
2. Open **System > SIP Settings**. Type **This Server's Address** (the IPv4 address CUCM reaches it at) and **CUCM
   Nodes** (the IPv4 addresses of the nodes that run the Cisco CallManager service, one per line).

   ![SIP Settings: this server's address, two CUCM nodes, the public address, the ports and the emergency numbers](images/sip-settings.png)

3. If this server is behind NAT, type also the **Public Address** of your site, and in **Local Networks** the networks
   that this server reaches without NAT, CUCM's among them (every private network is there at first).
4. **Outside France, replace the Emergency Numbers** with those of your country, such as 911 or 999. The list holds
   France's at first (112, 15, 17, 18, 114, 115, 119).
5. Click **Save**. The Status box says "Update successful", and that what is saved is not in service yet.
6. Open **Device > Trunk**, click **Add New**, and fill in the trunk's page: [Add a trunk](use.md#add-a-trunk). After
   **Save**, the Status box says "Add successful".
7. Click **Apply Config**. The Status box says "The configuration is in service." If the page says first that
   Asterisk must start again, click **Apply Config** once more: there are no calls to cut yet.
8. The trunk's status is now "CUCM does not answer on this trunk's port": the provider's side works, and CUCM's is not
   set yet. Any other status: [The status of a trunk](troubleshoot.md#the-status-of-a-trunk).
9. In Cisco Unified CM Administration, add the SIP trunk with the values at the bottom of the trunk's page:
   [Add the trunk in CUCM](use.md#add-the-trunk-in-cucm).

The pages have the same steps in their help: **Help > Contents**, then "STM Administration Overview", "To begin".

## Check that it works

1. Open **Device > Trunk** again, a minute after CUCM is set. The status is "Registered", or "In service" for a trunk
   without registration, and has no warning icon.
2. On the server, as root:

   ```bash
   sudo -u voice-stm voice-stm check    # the login, the database and Asterisk
   sudo -u voice-stm voice-stm trunks   # the status of each trunk
   ```

   In the first one, "Login" says that voice-apps answers, and "Database" and "Asterisk" say OK. The second one
   says the same as the page.
3. Call from a phone of CUCM to a mobile phone, then the other way. Each time, check that both sides hear each other,
   and that the number shown is right. Try a hold and a transfer too.
4. Check the emergency numbers with your provider's own procedure. Never test them by calling the emergency services.

If something is wrong: [Troubleshoot](troubleshoot.md).

## Upgrade

The same as the installation, with the same link: **Software Upgrades > Install/Upgrade**, or, as root on the server,
`voice-apps-install https://github.com/darkponay/voice-stm`. The page shows the version installed and the one it found.

- **What stays**: the settings, the trunks and their passwords, and `/etc/voice-stm/config.toml`.
- **What restarts**: STM. Its pages do not answer for a few seconds, and nobody is logged out. The calls go on. Apache
  restarts only when STM's Apache files changed: every application of the server is then unreachable for a few seconds.
- **What is cut**: the calls in progress, only when the new version brings another version of Asterisk or changes its
  systemd unit. Another version is compiled first (up to an hour on a small server), and put in service once it is
  ready. Choose a quiet moment.
- **If the trunks' list then says "What is saved is not in service yet"**, the new version writes Asterisk's files in
  another way. Click **Apply Config**.
- **If the new version needs a newer Voice Apps**, the page says so, and nothing is changed:
  [upgrade Voice Apps](https://github.com/darkponay/voice-apps/blob/main/docs/setup.md#upgrade) first.
- **If the new version does not run**, the one before comes back by itself:
  [Backups and the way back](https://github.com/darkponay/voice-apps/blob/main/docs/reference.md#backups-and-the-way-back).

## Uninstall

On the server, as root. These commands remove only what is STM's: first its services, then its Apache files and its
place in the menu, then its files and its user.

```bash
systemctl disable --now voice-stm voice-stm-asterisk   # stopped, and no longer started at boot: calls are cut
site=$(voice-apps-update --site)                 # the sites' folders: <site>.d/ and <site>-ssl.d/
rm -f /etc/apache2/$site.d/voice-stm.conf /etc/apache2/$site.d/voice-stm.conf.bak
rm -f /etc/apache2/$site-ssl.d/voice-stm-ssl.conf /etc/apache2/$site-ssl.d/voice-stm-ssl.conf.bak
rm -f /etc/voice-apps.d/voice-stm.toml /etc/voice-apps.d/voice-stm.toml.bak
gpasswd -d www-data voice-stm                    # Apache no longer opens STM's socket
apache2ctl configtest && systemctl restart apache2
voice-apps-update                                # "Navigation" no longer lists STM
cp -a /var/lib/voice-stm /root/voice-stm.saved   # only if the database may be needed again
chown -R root:root /root/voice-stm.saved         # (its user's number may be given to another user)
rm -f /etc/systemd/system/voice-stm{,-asterisk}.service{,.old}
rm -rf /etc/systemd/system/voice-stm{,-asterisk}.service.d   # your changes made with "systemctl edit", if any
systemctl daemon-reload
rm -f /usr/local/bin/voice-stm
rm -rf /opt/voice-stm /etc/voice-stm /var/lib/voice-stm
rm -rf /var/backups/voice-apps/voice-stm         # Voice Apps' copy of the previous version and of its database
userdel voice-stm                                # and its group, voice-stm (www-data left it above)
```

- **The database** goes with `/var/lib/voice-stm`. It holds the providers' passwords: keep a copy as private as the
  original. Only root can read `/root`.
- If `database.path`, in `/etc/voice-stm/config.toml`, names another folder, copy or delete that database by hand.
- To use the copy after a new installation, run these commands, then click **Apply Config** on the pages:

  ```bash
  systemctl stop voice-stm
  rm -f /var/lib/voice-stm/voice-stm.db*           # the new, empty one
  cp /root/voice-stm.saved/voice-stm.db* /var/lib/voice-stm/
  chown voice-stm:voice-stm /var/lib/voice-stm/voice-stm.db*
  systemctl start voice-stm
  ```

- **What is shared stays**: Voice Apps, its Apache sites, CUCM's images, the other applications and the Debian packages.
- **In CUCM**, the SIP trunks stay, and their calls fail: remove them there.
