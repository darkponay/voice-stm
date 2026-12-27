# STM

**SIP Trunk Manager**: STM registers SIP trunks to telephone providers and connects them to CUCM.

Not a Cisco product.

## What it is for

Many telephone providers ask a SIP trunk to register: it logs in to their server with a user name and a password. Cisco
Unified Communications Manager (CUCM) cannot do that for a SIP trunk.

STM does it in the place of CUCM. It registers with each provider, and hands each one to CUCM as a SIP trunk of its own.
It also works with the providers that recognize your server by its IP address, without a password.

It is for the administrator of a CUCM who has an account with one or more SIP providers.

![Find and List Trunks: eight trunks with their status, one refused by its provider, one that CUCM does not answer](docs/images/trunks.png)

## What it does

- **One page per trunk**: the provider's server and account, the numbers, the codecs, the number of calls.
- **The status of each trunk in one list**: registered or not, CUCM reachable or not, the calls in progress.
- **CUCM chooses the provider with a route pattern**, as with any SIP trunk: each trunk has its own port on CUCM's
  side.
- **What to set in CUCM is written on the trunk's page**, value by value.
- **Numbers are rewritten in both directions**, in the form that CUCM and each provider expect.
- **Limits against toll fraud** (strangers who call at your cost): only CUCM's nodes may call out, and only the
  provider's addresses may call in. Calls to another country are refused unless the trunk allows them.
- **Emergency numbers always go through**, whatever the limits of a trunk. The list holds France's at first.
- **The next CUCM node takes the incoming calls** when the first one does not answer.
- **Changes are prepared, then put in service together** with **Apply Config**. If Asterisk does not load them, the
  previous configuration comes back.

## What it does not do

- It never writes to CUCM: you add the SIP trunk there yourself, with the values its page gives.
- It has no voicemail, no recording, no conferences and no phones.
- It does not do SIP over IPv6.
- It does not encrypt the calls between this server and CUCM.
- It has no users or roles of its own: CUCM decides who is an administrator, and every administrator has every right.

## How it works

```
administrator's browser ── HTTPS ── Apache ── STM ── Voice Apps (login, time zone) ── CUCM publisher
                                               │ writes its files, reads its status
                                               ▼
      provider A ── SIP, registration ──┐             ┌── SIP, port 5071 ── CUCM nodes
                                        ├─ Asterisk ──┤
      provider B ── SIP, registration ──┘             └── SIP, port 5072 ── CUCM nodes
```

The calls go through Asterisk, a SIP server. It is STM's own: the installer compiles it, with only the parts that a
trunk needs, in a folder of its own. Nothing is set in Asterisk by hand.

STM keeps its settings in a database, and writes Asterisk's files from it. The calls go on when STM's pages or the login
are stopped: Asterisk needs neither.

It is installed by [Voice Apps](https://github.com/darkponay/voice-apps), next to the other applications of the same
server, and shares their login page and their menu.

## Documentation

| You want to | Read |
|---|---|
| install it, make its first settings, upgrade it, remove it | [Set up](docs/setup.md) |
| work with its pages and its commands | [Use](docs/use.md) |
| find what is wrong, and correct it | [Troubleshoot](docs/troubleshoot.md) |
| look up a setting, a file, a port, what the installer does | [Reference](docs/reference.md) |
| work on its code | [Develop](docs/develop.md) |

The pages have their own help: **Help > Contents**, and **Help > This Page**.

## Status

> STM 0.3.0. Its calls were tested through a real Asterisk, with a simulated provider and simulated CUCM nodes. Read
> [what was not tested](docs/develop.md#not-tested) before you count on it.
