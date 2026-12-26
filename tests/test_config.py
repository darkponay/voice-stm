from pathlib import Path

import pytest

from voicestm import config

EXAMPLE = Path(__file__).resolve().parents[1] / "config.example.toml"


def test_example_config_loads():
    """The example is the bootstrap file only: every other setting has its default until it is
    set on the config page."""
    cfg = config.load(EXAMPLE)
    assert cfg.notes == ()
    assert set(cfg.origins.values()) == {"default"}
    assert cfg.web.admin_base_url == "https://svc.example.net/stm"
    assert cfg.web.listen_socket == "/run/voice-stm/http.sock" and cfg.web.listen_port == 8088
    assert str(cfg.database.path).replace("\\", "/") == "/var/lib/voice-stm/voice-stm.db"


def _load(tmp_path, text="", settings=None):
    """The bootstrap file `text`, with the config page's `settings` (the database's)."""
    path = tmp_path / "c.toml"
    path.write_text(text, encoding="utf-8")
    return config.load(path, settings or {})


def test_bad_values(tmp_path):
    def load(settings=None, text=""):
        return _load(tmp_path, text, settings)

    with pytest.raises(config.ConfigError, match="unknown setting.*listen_prt"):
        load(text='[web]\nlisten_prt = 1\n')  # typo must not fall back to the default
    with pytest.raises(config.ConfigError, match="unknown section.*stalwart"):
        load(text='[stalwart]\nurl = "x"\n')
    with pytest.raises(config.ConfigError, match=r"unknown setting\(s\) in \[sip\]: gateway"):
        load(text='[sip]\ngateway = "3"\n')
    with pytest.raises(config.ConfigError, match="the config page may not set: database.path"):
        load({"database.path": "/tmp/x.db"})
    with pytest.raises(config.ConfigError, match="not found"):
        config.load(tmp_path / "missing.toml")
    bad = tmp_path / "latin1.toml"
    bad.write_bytes(b'[database]\npath = "/tmp/x.db"\n' + "# caf\xe9\n".encode("latin-1"))
    with pytest.raises(config.ConfigError, match="not UTF-8"):
        config.load(bad)


def test_trusted_proxies_are_normalized(tmp_path):
    cfg = _load(tmp_path, '[web]\ntrusted_proxies = ["::ffff:127.0.0.1", "fe80::1%eth0"]\n')
    assert {str(ip) for ip in cfg.web.trusted_proxies} == {"127.0.0.1", "fe80::1"}
    with pytest.raises(config.ConfigError, match="not an IP address"):
        _load(tmp_path, '[web]\ntrusted_proxies = ["apache"]\n')


def test_the_public_address_is_an_address_or_a_name(tmp_path):
    def load(host):
        return _load(tmp_path, settings={"sip.external_address": host})

    assert load("stm.example.net").sip.external_address == "stm.example.net"
    assert load("192.0.2.1").sip.external_address == "192.0.2.1"
    for bad in ("stm.example.net:5060", "https://stm.example.net", "stm/x"):
        with pytest.raises(config.ConfigError, match="sip.external_address"):
            load(bad)


def test_web_checks(tmp_path):
    cfg = _load(tmp_path, '[web]\nlisten_socket = "/run/voice-stm/http.sock"\n')
    assert cfg.web.listen_socket == "/run/voice-stm/http.sock"
    with pytest.raises(config.ConfigError, match="absolute path"):
        _load(tmp_path, '[web]\nlisten_socket = "http.sock"\n')


def test_what_voice_apps_sets_now_is_ignored_in_the_file_and_said(tmp_path):
    """The settings of version 0.1 that every application shares now: the file does not stop the service."""
    cfg = _load(tmp_path, """[cucm]
publisher = "bad:8443"
anything = 1

[web]
admin_base_url = "https://svc.example.net/stm"
timezone = "Mars/Olympus"
admin_users = ["bjones"]
""")
    assert cfg.web.admin_base_url == "https://svc.example.net/stm"
    where = "set on Voice Apps Administration, for every application of this server"
    assert len(cfg.notes) == 3 and all(where in note and "Remove it from config.toml." in note for note in cfg.notes)
    assert any("[cucm] section: ignored" in note for note in cfg.notes)
    assert any("web.timezone = " in note for note in cfg.notes) and any("web.admin_users = " in note for note in cfg.notes)
    for text in ("[ad]\n", "[general]\n", "[[stalwart]]\n", "[adx]\n"):
        with pytest.raises(config.ConfigError, match="unknown section"):
            _load(tmp_path, text)
    with pytest.raises(config.ConfigError, match="may not set: cucm.publisher"):  # nor from the database
        _load(tmp_path, settings={"cucm.publisher": "x"})


# A bootstrap file as the installer writes it on a real host (every page setting is in its database).
INSTALLED = """[database]
path = "/var/lib/voice-stm/voice-stm.db"

[web]
listen_socket = "/run/voice-stm/http.sock"
listen_host = "127.0.0.1"
listen_port = 8088
trusted_proxies = ["127.0.0.1", "::1"]
admin_base_url = "https://svc.example.net/stm"
"""

# A file that also sets page settings (written by hand).
PAGES = """[sip]
provider_port = 5260
rtp_last = 10499

[web]
admin_base_url = "https://svc.example.net/stm"
"""


def test_the_installers_bootstrap_file_loads_with_no_note(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(INSTALLED, encoding="utf-8")
    cfg = config.load(path)
    assert cfg.notes == () and set(cfg.origins.values()) == {"default"}
    assert cfg.web.listen_socket == "/run/voice-stm/http.sock"
    assert cfg.web.admin_base_url == "https://svc.example.net/stm"
    assert str(cfg.database.path).replace("\\", "/") == "/var/lib/voice-stm/voice-stm.db"
    settings = {"sip.provider_port": 5160, "sip.gateway_ip": "192.0.2.10"}
    cfg = config.load(path, settings)
    assert cfg.notes == () and cfg.sip.gateway_ip == "192.0.2.10"
    assert {k for k, v in cfg.origins.items() if v == "database"} == set(settings)


def test_page_settings_in_the_file_are_ignored_and_reported(tmp_path):
    """A page setting written in the file does not stop the service: it is ignored (the
    database's value, else the default, is used) and named in a note. A misspelled key is
    still refused."""
    path = tmp_path / "config.toml"
    path.write_text(PAGES, encoding="utf-8")
    cfg = config.load(path)
    assert (cfg.sip.provider_port, cfg.sip.rtp_last) == (5060, 10999)
    assert set(cfg.origins.values()) == {"default"}
    assert cfg.web.admin_base_url == "https://svc.example.net/stm"  # a bootstrap setting: read
    assert cfg.notes == (
        "config.toml still sets sip.provider_port, sip.rtp_last: ignored, they are set on the config page only "
        "(System > SIP Settings). Remove them from config.toml (set them there first if they are not set yet).",)

    # The database's values are used, the file's never.
    cfg = config.load(path, {"sip.provider_port": 5160})
    assert cfg.sip.provider_port == 5160 and cfg.sip.rtp_last == 10999 and len(cfg.notes) == 1
    assert cfg.origins["sip.provider_port"] == "database" and cfg.origins["sip.rtp_last"] == "default"

    # Ignored values are not checked either; one page setting alone gets its own wording.
    path.write_text('[sip]\nprovider_port = 80\n', encoding="utf-8")
    assert config.load(path).notes == (
        "config.toml still sets sip.provider_port: ignored, it is set on the config page only (System > SIP Settings). "
        "Remove it from config.toml (set it there first if it is not set yet).",)

    # A misspelled or unknown key is still refused.
    for typo in (PAGES.replace("provider_port =", "provider_prt ="), PAGES.replace("rtp_last =", "rtp_lats =")):
        path.write_text(typo, encoding="utf-8")
        with pytest.raises(config.ConfigError, match="unknown setting"):
            config.load(path)


def test_the_sip_settings(tmp_path):
    plain = _load(tmp_path).sip
    assert plain == config.SipConfig() and plain.pool() == range(5071, 5091)
    other = _load(tmp_path, settings={"sip.cucm_nodes": ["192.0.2.11", "192.0.2.12"], "sip.provider_port": 5160})
    assert other.sip.cucm_nodes == ("192.0.2.11", "192.0.2.12") and other.origins["sip.provider_port"] == "database"
    assert config.setting_menu("sip.provider_port") == "System > SIP Settings"
    for bad, text in (({"sip.cucm_nodes": ["cucm.example.net"]}, "sip.cucm_nodes"),
                      ({"sip.gateway_ip": "2001:db8::1"}, "sip.gateway_ip"),
                      ({"sip.local_networks": ["10.0.0.0/33"]}, "sip.local_networks"),
                      ({"sip.emergency_numbers": ["112;x"]}, "sip.emergency_numbers"),
                      ({"sip.cucm_port_count": 201}, "sip.cucm_port_count"),
                      ({"sip.provider_port": 80}, "sip.provider_port"),
                      ({"sip.external_address": "x;y"}, "sip.external_address"),
                      ({"sip.provider_port": 5075}, "overlap"),  # one of CUCM's ports
                      ({"sip.provider_tls_port": 5060}, "overlap"), ({"sip.rtp_first": 5000}, "overlap"),
                      ({"sip.rtp_last": 10001}, "sip.rtp_last must be after"),
                      ({"sip.cucm_port_first": 65530}, "past 65535")):
        with pytest.raises(config.ConfigError, match=text):
            _load(tmp_path, settings=bad)
