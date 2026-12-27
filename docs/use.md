# Use STM

The pages, what you do with them, then the commands of the server. The first settings are in [Set up](setup.md#first-setup).

## The pages

Open `https://svc.example.net/stm/`, or choose "SIP Trunk Manager" in **Navigation**, then **Go**. The login is
[the one of every application of the server](https://github.com/darkponay/voice-apps/blob/main/docs/use.md#the-login).
The pages look and work like CUCM's own administration pages, in English. Each page has its help: **Help > This Page**.

| Menu | What it is for |
|---|---|
| **System > SIP Settings** | what every trunk shares: this server's address and ports, CUCM's nodes, the emergency numbers |
| **Device > Trunk** | the trunks, one per provider's account: their list with their status, and a page for each |
| **Help > Contents**, **Help > This Page** | the online help, in a window of its own |
| **Help > About** | the page that opens first: the version, the server, how many trunks are in service, your previous login |

The **Status** box, at the top of each page, says what the last action did and what is wrong.

**Save** and **Apply Config** are two steps. **Save** checks what you typed and keeps it: the calls do not change yet.
**Apply Config** puts everything that is saved in service at once, the trunks and the SIP settings.

Every administrator manages every trunk. Each change is logged with the administrator's user ID.

The pictures in these documents show made-up data, with simple icons in place of CUCM's.

## Add a trunk

1. Open **Device > Trunk** and click **Add New**.
2. Choose the provider: “OVHcloud”, or “Other SIP Provider” for any other one. Then **Next**. The first choice fills in
   the server and the form of the numbers: check them with a call each way.
3. Fill in the page. The provider's documentation or its control panel gives the values. These fields matter most:

   | Field | What to type |
   |---|---|
   | **Name** | the name you give to this trunk |
   | **Provider Recognizes This Server By** | "Registration (user name and password)", or "IP address (no registration)" |
   | **User Name**, **Password** | the provider's; the user name is the part before the @. The password is typed twice |
   | **Server** | the provider's SIP server, a name or an IPv4 address, without `sip:` or a port |
   | **Main Number** | in full international form, like +33123456789 |
   | **Other Numbers** | the other numbers of the trunk, one number or range per line |
   | **Country Code**, **International Prefix**, **National Prefix** | how numbers are dialed where the trunk is; for France 33, 00 and 0 |
   | **Maximum Calls** | both ways together, as your contract allows |
   | **CUCM Port** | leave it empty: a free port is chosen |

   ![Trunk Configuration: the top of a new trunk's page, filled in with the provider's account, its server and the numbers](images/trunk.png)

   The other fields have a value that suits most providers:
   [The fields of a trunk](reference.md#the-fields-of-a-trunk).
4. Click **Save**. The Status box says "Add successful". The trunk's status is "Not applied yet".
5. Click **Apply Config**: [Put the changes in service](#put-the-changes-in-service).
6. Set the trunk in CUCM: [Add the trunk in CUCM](#add-the-trunk-in-cucm).

## Put the changes in service

While something is saved and not in service, the pages say "What is saved is not in service yet: click “Apply Config”
when your changes are done."

1. Click **Apply Config**, on the trunks' list, on a trunk's page or on **System > SIP Settings**. It takes everything
   that is saved, whichever page you are on.
2. Most changes are loaded without touching the calls in progress. After a change of a port, of the transport to CUCM,
   of the public address or of the local networks on **System > SIP Settings**, Asterisk must start again. The page
   then asks first, and shows how many calls are in progress: they are cut. Click **Apply Config** once more to go
   on, or **Cancel** and come back at a quiet moment.

   ![Apply Config: the page that asks before Asterisk starts again, with five calls in progress](images/apply-config.png)

3. The Status box says "Apply Config request was sent successfully.", then "The configuration is in service." If it
   says something else, nothing is lost:
   [Apply Config is refused](troubleshoot.md#apply-config-is-refused).

## Add the trunk in CUCM

STM changes nothing in CUCM. Once a trunk is saved, the bottom of its page, "To Set in Cisco Unified CM Administration",
gives the values to type there.

![To Set in Cisco Unified CM Administration: the CUCM pages, their fields and the values for the trunk Provider A](images/trunk-in-cucm.png)

In this order:

1. **System > Security > SIP Trunk Security Profile**: a profile for this trunk, "Non Secure". Its **Incoming Port** is
   the trunk's CUCM port. This is how the provider's calls reach this trunk of CUCM and no other.
2. **Device > Device Settings > SIP Profile**: a copy of "Standard SIP Profile" with **Enable OPTIONS Ping** checked.
   One is enough for all the trunks.
3. **Device > Trunk**: a SIP trunk to this server's address, on the trunk's CUCM port, with these two profiles.
4. **Call Routing > Route/Hunt > Route Pattern**: a route pattern that leads to this SIP trunk, or to a route list that
   has it.

Two things depend on your own CUCM:

- Incoming calls arrive with the number called in full, as **Numbers Sent to CUCM** (on **System > SIP Settings**)
  writes it: "+33123456789" at first. The SIP trunk's inbound calling search space must reach this number, or a
  translation pattern that makes your extension of it.
- Outgoing calls keep the caller's number when it is one of the trunk's numbers. Send the full external number, not the
  extension: otherwise the person called sees the trunk's main number.

A minute later, the trunk's status is "Registered" (or "In service").

## Change or delete a trunk

Open **Device > Trunk** and click the trunk's name.

- To change a value: type it, **Save**, then **Apply Config**.
- To change the password: type the new one in **Password** and in **Confirm Password**. Two empty fields keep the saved
  one, which is never shown again.
- To change the server, the port, the SIP domain, the outbound proxy, the user name or the authentication name: type
  the password again too. A saved password is never sent elsewhere.
- To take a trunk out of service and keep its page: uncheck **Enabled**, **Save**, then **Apply Config**.
- To add a trunk like this one: **Copy**. The new trunk has the same values, except the name, the password and the CUCM
  port.
- To delete a trunk and its password: **Delete**, confirm, then **Apply Config**. For several trunks, check their boxes
  in the list and click **Delete Selected**. Remove their SIP trunks in CUCM too.

If another administrator saved the same page meanwhile, nothing is saved: the page shows the current values, and you
make your changes again.

## Choose how numbers are written

A number has four forms. Those of +33 1 23 45 67 89, for a trunk in France:

| Form | It suits |
|---|---|
| +33123456789 | CUCM with +E.164 numbers, and many providers |
| 33123456789 | providers that ask for the number without the + |
| 0033123456789 | providers that ask for the international prefix |
| 0123456789 | the national form; the numbers of other countries are then written with the international prefix |

- **Numbers Sent to CUCM**, on **System > SIP Settings**, is the form of incoming calls, for every trunk.
- **Numbers Sent to the Provider**, on a trunk's page, is the form of its outgoing calls.
- CUCM and the provider may send any of the four forms: STM recognizes them with the trunk's country code and its two
  prefixes. Numbers of 6 digits or less are never rewritten.

If the wrong number is called or shown, change **Called Number Read From** or **Caller's Number Sent In**:
[The numbers are wrong](troubleshoot.md#the-numbers-are-wrong).

## Limit the calls

On a trunk's page:

- **Maximum Calls**: the calls at the same time, both ways together. One more is refused.
- **Allow International Calls**: not checked at first. Calls to another country code are then refused, which limits what
  toll fraud can cost.
- **Blocked Prefixes**: the numbers that begin with one of them are refused, always. Type one prefix per line, in
  international form without the +: 33899 blocks the French numbers in 0899.

Emergency numbers are never limited.

## Set the emergency numbers

1. Open **System > SIP Settings** and go to **Emergency Numbers**.
2. Type the numbers of the country, one per line, of 2 to 6 digits. The list holds France's at first (112, 15, 17, 18,
   114, 115, 119).
3. **Save**, then **Apply Config**.

They go through even when the trunk has its Maximum Calls, and whatever its blocked prefixes. A number that is not in
the list, such as 911 or 999 when you did not add it, is refused when the trunk already has its Maximum Calls.

CUCM needs a route pattern for them too. Test them with your provider's own procedure, never by calling the emergency
services.

## Follow the trunks

**Device > Trunk** shows the status of each trunk and its calls in progress. STM reads them from Asterisk every 15
seconds; open the page again to see the new ones. What each status means, and what to do:
[The status of a trunk](troubleshoot.md#the-status-of-a-trunk).

For a monitoring system, on the server: `sudo -u voice-stm voice-stm trunks` ends with 1 when a trunk needs attention,
and with 0 when all is well.

## Commands

Run them on the server as the user `voice-stm`. As root, they refuse: a file of the database that belongs to root could
stop the service.

```bash
sudo -u voice-stm voice-stm check
```

An alias makes it shorter: `alias voice-stm='sudo -u voice-stm voice-stm'`

| Command | What it does |
|---|---|
| `voice-stm check` | tests the login (Voice Apps), the database and Asterisk; ends with 1 when the login or Asterisk does not answer |
| `voice-stm trunks` | lists the trunks: their name, their CUCM port and their status; ends with 1 when one needs a look |
| `voice-stm settings` | lists every setting, its value and where it comes from. It never prints a password |
| `voice-stm asterisk-config` | writes Asterisk's first files: Asterisk's systemd unit runs it |
| `voice-stm serve` | the service itself: systemd runs it |

- `-c FILE`, before the command, names another configuration file, and `-v` shows more messages.
- A command ends with 2 when the configuration file or the database cannot be used. It says why.
- No command changes a setting: the pages do.
