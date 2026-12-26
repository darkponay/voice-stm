# Work on Cisco STM

Cisco STM is a Python application (3.11 or later): Starlette and Jinja2 for the pages, SQLite for the data, Asterisk for
the calls. To create an application of your own:
[Create an application](https://github.com/darkponay/cisco-apps/blob/main/docs/developers/README.md).

## Run the tests

From the repository's folder, with a clone of Cisco Apps next to it:

```bash
python3 -m venv .venv
.venv/bin/pip install -e ../cisco-apps/client   # Cisco Apps' library, from its clone
.venv/bin/pip install -e '.[test]'
.venv/bin/pytest
```

On Windows, the same with `.venv\Scripts\` in place of `.venv/bin/`.

- No test needs a network, an Asterisk or a CUCM.
- The tests of the installer run its steps in bash, without changing the computer. Without bash (Git Bash on Windows),
  they are skipped.
- `tests/test_docs_layout.py` checks the sections and the links of these documents. It is the same file in every
  application.
- `tests/test_docs.py` checks that what these documents say of the settings, the statuses and the commands is what the
  code does.
- With a real Asterisk: [Check with a real Asterisk](#check-with-a-real-asterisk).

## The code

The pages follow
[Cisco Apps' rules for pages](https://github.com/darkponay/cisco-apps/blob/main/docs/developers/pages.md), and the
installation [its contract](https://github.com/darkponay/cisco-apps/blob/main/docs/developers/contract.md).

What every application has in common is Cisco Apps' library, `ciscoapps_client`: the login, the look of the pages, their
templates, the lists, the forms and the words of CUCM. Cisco STM only describes its own fields, columns, buttons and
messages. A change of the look belongs in the library.

The installer is nearly the same code in Cisco PDM, Cisco UMB, Cisco PRC, Cisco CLM and Cisco STM: a correction made in
one belongs in the others too.

| File in `src/ciscostm/` | What it does |
|---|---|
| `config.py` | the configuration file, the settings of the pages with their defaults and limits |
| `store.py` | the database: settings, passwords, trunks |
| `trunks.py` | the trunks: their fields, their checks, the providers offered |
| `generator.py` | Asterisk's files, written from the settings and the trunks; what to set in CUCM |
| `asterisk.py` | Asterisk's control: loads the files, puts the previous ones back, reads the status |
| `server.py` | the service: its jobs, `/health` |
| `cli.py` | the commands |
| `web/views.py` | the application's name, menus and online help, the About page |
| `web/trunks.py` | **Device > Trunk**: the list, a trunk's page, **Apply Config** |
| `web/settings.py` | **System > SIP Settings** |
| `web/templates/help/` | the topics of the online help |

Rules to keep:

- A setting of the pages is one entry in `PAGE_SETTINGS` (`config.py`), one `Field` in `web/settings.py`, and one row in
  [Settings](reference.md#settings).
- What a field is for is written once, in the `help` of its `Field`. The online help shows it, not the page.
- The database's tables are created and upgraded by `MIGRATIONS` in `store.py`. Entries are only added, never changed.
- `VERSION` and `SHA256` in `deploy/build-asterisk.sh` choose Asterisk's version. The script also names the modules to
  compile: `generator.py` may use no other.

## Install by hand

To try a version that is not published, on a server with Cisco Apps, as root, from a copy of the repository:

- `cisco-apps-install --folder /root/cisco-stm`: the same as from a link, with the copy of the previous version and the
  way back.
- `bash deploy/install.sh`: the installer alone, without them.

| Option of `deploy/install.sh` | What it does |
|---|---|
| `--dry-run` | says what each step would do, and changes nothing. Any user may run it |
| `--host NAME` | another name for the server than Cisco Apps', at the first installation only |
| `--repo URL` | where to take the code when the script runs alone, outside a copy of the repository |

In a terminal, it asks before it replaces an Apache file or a product file that differs, and before it cuts calls. Cisco
Apps runs it without one: it then takes the default answers.

## Check with a real Asterisk

On a Debian 13 with the build packages that Cisco Apps installs. The first step fetches Asterisk's source; the calls of
the tests never leave the computer.

1. Compile Asterisk in a folder of your own: `bash deploy/build-asterisk.sh PREFIX`. PREFIX, and FOLDER below, are full
   paths.
2. Write test files: `.venv/bin/python tests/make_check_config.py PREFIX FOLDER FOLDER/etc`.
3. Check that Asterisk loads everything in them: `bash deploy/check-asterisk.sh PREFIX FOLDER`. The last line says
   "Everything is loaded".

Two more scripts go further. Their first lines say what they need:

- `tests/apply_lab.py`: **Apply Config** on a real Asterisk, with a restart and a configuration that is refused;
- `tests/call_lab.sh`: calls through a real Asterisk, with a provider and two CUCM nodes that the script plays itself.
  It checks the registration, the numbers, the refusals, the limit of calls, an emergency number and the second node.

## Not tested

- A registration and calls with a real provider, in both directions. How each provider writes the number called and
  takes the caller's number: the trunk's **Called Number Read From** and **Caller's Number Sent In**.
- Calls with a real CUCM: the sound, transfers and hold.
- Two trunks to the same provider address, T.38 fax, TLS with SRTP.
- With TLS, a provider that opens the connection itself, to port 5061. Asterisk has no certificate of its own to show,
  so the provider may refuse the connection.
- Emergency calls. Test them with your provider's own procedure, never by calling the emergency services.
