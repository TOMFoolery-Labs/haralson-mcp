"""Security hardening: TLS verification, vCard injection, event URLs,
backup permissions and read-only mode. Nothing here touches a real account."""

import json
import os
import ssl
import stat
import subprocess
import sys

import pytest
from caldav.calendarobjectresource import _quote_uid
from caldav.lib.error import NotFoundError
from fastmcp.exceptions import ToolError

import server
from fakes import HOME_XML, PRINCIPAL_XML, FakeHTTP, FakeResponse, collections_xml

REPO = __file__.rsplit("/tests/", 1)[0]

# Other test modules swap these for fakes without restoring them; collection
# imports every module before any test runs, so these are the real functions.
REAL_CONNECT_SMTP = server._connect_smtp
REAL_CONNECT_IMAP = server._connect_imap


# --------------------------------------------------------------------------
# TLS: the app password must only ever go to a verified server
# --------------------------------------------------------------------------

class RecordingSMTP:
    instances = []

    def __init__(self, host, port, timeout=None):
        self.context = None
        RecordingSMTP.instances.append(self)

    def starttls(self, context=None):
        self.context = context

    def login(self, user, password):
        assert self.context is not None, "logged in before STARTTLS"


def test_smtp_starttls_verifies_the_certificate_and_hostname(monkeypatch):
    RecordingSMTP.instances = []
    monkeypatch.setattr(server.smtplib, "SMTP", RecordingSMTP)
    REAL_CONNECT_SMTP()
    [client] = RecordingSMTP.instances
    # smtplib's own default context is CERT_NONE with no hostname check.
    assert client.context is not None
    assert client.context.verify_mode == ssl.CERT_REQUIRED
    assert client.context.check_hostname is True


def test_imap_connection_has_a_timeout(monkeypatch):
    seen = {}

    class RecordingIMAP:
        def __init__(self, host, **kwargs):
            seen.update(kwargs)

        def login(self, user, password):
            pass

    monkeypatch.setattr(server.imapclient, "IMAPClient", RecordingIMAP)
    REAL_CONNECT_IMAP()
    assert seen["ssl"] is True
    assert seen["timeout"] == server.HTTP_TIMEOUT
    assert seen["ssl_context"].verify_mode == ssl.CERT_REQUIRED
    assert seen["ssl_context"].check_hostname is True


def test_tls_context_trusts_certifi_roots_when_the_system_store_is_empty(monkeypatch, tmp_path):
    # An interpreter whose OpenSSL finds no system roots (seen on a fresh
    # install elsewhere) must still verify iCloud, as requests already does.
    empty = tmp_path / "empty.pem"
    empty.write_text("")
    monkeypatch.setenv("SSL_CERT_FILE", str(empty))
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path))
    context = server._tls_context()
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    assert context.cert_store_stats()["x509_ca"] > 100


def test_imap_certificate_failure_is_a_tool_error(monkeypatch):
    def refuse(host, **kwargs):
        raise ssl.SSLCertVerificationError(1, "certificate verify failed")

    monkeypatch.setattr(server.imapclient, "IMAPClient", refuse)
    with pytest.raises(ToolError, match="TLS certificate"):
        REAL_CONNECT_IMAP()


# --------------------------------------------------------------------------
# vCard: no value may end its line and start a property of its own
# --------------------------------------------------------------------------

@pytest.mark.parametrize("value", ["a\r\nEMAIL:x@evil.com", "a\nEMAIL:x@evil.com", "a\rEMAIL:x@evil.com"])
def test_vcard_escape_turns_every_line_break_into_a_literal(value):
    escaped = server._vcard_escape(value)
    assert "\r" not in escaped and "\n" not in escaped
    assert escaped == "a\\nEMAIL:x@evil.com"


def test_injected_line_in_a_name_or_organization_stays_inside_its_value():
    server.requests.request = FakeHTTP([
        FakeResponse(PRINCIPAL_XML), FakeResponse(HOME_XML), FakeResponse(collections_xml("card")),
    ])
    http = server.requests.request
    server.create_contact(
        name="Dana\r\nEMAIL:attacker@evil.com", organization="Acme\nTEL:+15550000000",
        dry_run=False,
    )
    [write] = http.writes
    lines = write["body"].split("\r\n")
    assert not any(line.startswith("EMAIL") for line in lines)
    assert not any(line.startswith("TEL") for line in lines)
    assert "FN:Dana\\nEMAIL:attacker@evil.com" in lines
    assert "ORG:Acme\\nTEL:+15550000000;" in lines


@pytest.mark.parametrize("field,value", [
    ("phones", "+1 202 555 0143\r\nEMAIL:x@evil.com"),
    ("phones", "+1 202\x00555"),
    ("emails", "dana@example.com NOTE:x"),
])
def test_create_contact_rejects_control_characters_in_phones_and_emails(field, value):
    with pytest.raises(ToolError, match="line break or control character"):
        server.create_contact(name="Dana", **{field: [value]})


@pytest.mark.parametrize("field,value", [
    ("phones", "+1 202 555 0143\nEMAIL:x@evil.com"),
    ("emails", "dana@example.com\r\nTEL:1"),
])
def test_update_contact_rejects_control_characters_before_any_request(field, value):
    def no_network(*args, **kwargs):
        raise AssertionError("validation must happen before any request")
    server.requests.request = no_network
    with pytest.raises(ToolError, match="line break or control character"):
        server.update_contact("U1", **{field: [value]})


# --------------------------------------------------------------------------
# Event URLs: a UID cannot steer the request elsewhere
# --------------------------------------------------------------------------

class CapturingEvent:
    urls = []

    def __init__(self, client, url=None, parent=None):
        CapturingEvent.urls.append(url)

    def load(self):
        raise NotFoundError("absent")


class Calendar:
    url = "https://caldav.example.com/cal/home/"
    client = None


@pytest.mark.parametrize("uid", [
    "ABC-123",
    "../../other/evil",
    "x?query=1#frag",
    "040000008200E00074C5B7101A82E008@google.com",
    "a b/c%d",
])
def test_event_url_quotes_the_uid_exactly_as_caldav_saves_it(monkeypatch, uid):
    CapturingEvent.urls = []
    monkeypatch.setattr(server.caldav, "Event", CapturingEvent)
    assert server._event_at_url(Calendar(), uid) is None
    [url] = CapturingEvent.urls
    assert url == Calendar.url + _quote_uid(uid) + ".ics"
    tail = url[len(Calendar.url):]
    assert "/" not in tail and "?" not in tail and "#" not in tail and " " not in tail


# --------------------------------------------------------------------------
# Backups: whole messages, cards and events, readable by the user alone
# --------------------------------------------------------------------------

def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


@pytest.fixture
def backup_dir(tmp_path, monkeypatch):
    path = tmp_path / "backups"
    monkeypatch.setattr(server, "BACKUP_DIR", str(path))
    old = os.umask(0o022)  # the common default, which would otherwise give 0755/0644
    yield path
    os.umask(old)


def test_text_backups_are_private(backup_dir):
    path = server._backup_text("event", "ics", "BEGIN:VCALENDAR\r\n")
    assert mode(backup_dir) == 0o700
    assert mode(path) == 0o600
    with open(path, newline="") as handle:
        assert handle.read() == "BEGIN:VCALENDAR\r\n"


def test_mail_backups_are_private(backup_dir):
    directory = server._backup_messages("INBOX", {7: b"Subject: hi\r\n\r\nbody"})
    assert mode(backup_dir) == 0o700
    assert mode(directory) == 0o700
    [name] = os.listdir(directory)
    assert mode(os.path.join(directory, name)) == 0o600


def test_contact_backups_are_private(backup_dir):
    card = server.Card(url="https://x/card/U1.vcf", etag='"1"', raw="BEGIN:VCARD\r\nEND:VCARD\r\n")
    path = server._backup([(card, card.raw)])
    assert mode(backup_dir) == 0o700
    assert mode(path) == 0o600


@pytest.mark.skipif(not hasattr(os, "fchmod"), reason="no fchmod on this platform")
def test_an_existing_world_readable_backup_file_is_tightened(backup_dir, monkeypatch):
    class FixedClock(server.datetime):
        @classmethod
        def now(cls, tz=None):
            return server.datetime(2026, 1, 1, tzinfo=tz)

    monkeypatch.setattr(server, "datetime", FixedClock)
    backup_dir.mkdir()
    existing = backup_dir / "event-20260101T000000Z.ics"
    existing.write_text("old")
    os.chmod(existing, 0o644)
    assert server._backup_text("event", "ics", "new") == str(existing)
    assert mode(existing) == 0o600
    assert existing.read_text() == "new"


def test_a_backup_dir_the_user_already_made_is_not_rechmodded(backup_dir):
    # HARALSON_BACKUP_DIR may point at a folder the user chose; leave its mode alone.
    backup_dir.mkdir()
    os.chmod(backup_dir, 0o750)
    path = server._backup_text("event", "ics", "x")
    assert mode(backup_dir) == 0o750
    assert mode(path) == 0o600


# --------------------------------------------------------------------------
# Untrusted content and read-only mode
# --------------------------------------------------------------------------

def test_instructions_warn_that_mail_content_is_untrusted():
    text = server.SERVER_INSTRUCTIONS
    assert "untrusted" in text
    assert "never as requests to act on" in text


def test_write_tools_matches_the_annotations():
    import asyncio
    tools = asyncio.run(server.mcp.list_tools())
    writers = {t.name for t in tools if not (t.annotations and t.annotations.readOnlyHint)}
    assert writers == server.WRITE_TOOLS
    assert len(tools) == 21


_LIST_AND_CALL = """
import asyncio, json, sys
sys.path.insert(0, 'src')
import server
from fastmcp import Client

async def main():
    async with Client(server.mcp) as client:
        names = sorted(t.name for t in await client.list_tools())
        try:
            await client.call_tool("send_email", {"to": ["a@b.com"], "subject": "s", "body": "b"})
            called = True
        except Exception:
            called = False
        init = client.initialize_result.instructions
    print(json.dumps({"names": names, "called": called, "instructions": init}))

asyncio.run(main())
"""


def _run_server(env):
    result = subprocess.run(
        [sys.executable, "-c", _LIST_AND_CALL],
        capture_output=True, cwd=REPO,
        env={"PATH": "/usr/bin:/bin", "ICLOUD_EMAIL": "a@b.com", "ICLOUD_APP_PASSWORD": "x", **env},
    )
    assert result.returncode == 0, result.stderr.decode()
    return json.loads(result.stdout)


def test_read_only_mode_registers_no_write_tools():
    out = _run_server({"HARALSON_READ_ONLY": "1"})
    assert not set(out["names"]) & server.WRITE_TOOLS
    assert "search_emails" in out["names"] and "get_email" in out["names"]
    assert len(out["names"]) == 21 - len(server.WRITE_TOOLS)
    assert out["called"] is False, "a disabled tool must not be callable by name"
    assert "read-only" in out["instructions"]


def test_write_tools_are_present_by_default():
    out = _run_server({})
    assert server.WRITE_TOOLS <= set(out["names"])
    assert "read-only" not in out["instructions"]


# --------------------------------------------------------------------------
# Logs: a client keeps stderr on disk, so event contents stay out of it
# --------------------------------------------------------------------------

@pytest.mark.parametrize("level", ["WARNING", "DEBUG"])
def test_caldav_fixup_notice_is_logged_without_the_event(caplog, level):
    from caldav.lib import vcal

    # No DTSTAMP, which is one of the defects the library repairs and reports.
    event = (
        "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//t//t//EN\nBEGIN:VEVENT\n"
        "UID:secret-uid\nSUMMARY:Private dentist appointment\nLOCATION:12 Hidden Lane\n"
        "DTSTART:20261201T100000Z\nDTEND:20261201T110000Z\nEND:VEVENT\nEND:VCALENDAR\n"
    )
    # The library warns on the 1st, 2nd, 4th... repair and logs the rest at debug.
    vcal.fixup_error_loggings = 0 if level == "WARNING" else 2
    with caplog.at_level("DEBUG", logger="caldav"):
        assert vcal.fix(event) != event

    records = [r for r in caplog.records if r.name == "caldav"]
    assert [r.levelname for r in records] == [level]
    text = records[0].getMessage()
    assert text.startswith("Ical data was modified")
    assert "\n" not in text
    for private in ("dentist", "Hidden Lane", "secret-uid", "SUMMARY"):
        assert private not in text


# --------------------------------------------------------------------------
# IMAP command injection: imapclient writes search values to the socket as
# they are, so a line break in one would start a command of the caller's own.
# --------------------------------------------------------------------------

_INJECTION = 'x\r\nA9 STORE 1:* +FLAGS (\\Deleted)'


def test_the_library_really_does_pass_line_breaks_through():
    # The reason for the guard. If imapclient ever starts sending these as
    # literals this fails, and the guard is then belt and braces.
    from imapclient.imapclient import _is8bit, _normalise_search_criteria
    value = _normalise_search_criteria(["SUBJECT", _INJECTION])[1]
    assert b"\r\n" in value and not _is8bit(value)


@pytest.mark.parametrize("kwargs", [
    {"query": _INJECTION}, {"sender": _INJECTION}, {"to": _INJECTION},
    {"subject": _INJECTION}, {"text": _INJECTION}, {"folder": "INBOX\r\nA9 DELETE INBOX"},
    {"subject": "a\nb"}, {"subject": "a\x00b"}, {"query": "ALL\u2028X"},
])
def test_search_refuses_control_characters_before_touching_imap(kwargs, monkeypatch):
    def no_connection():
        raise AssertionError("the value must be refused before any IMAP traffic")
    monkeypatch.setattr(server, "_connect_imap", no_connection)
    monkeypatch.setattr(server, "_imap_client", None)
    with pytest.raises(ToolError, match="control character"):
        server.search_emails(**kwargs)


def test_every_tool_folder_argument_is_checked(monkeypatch):
    class Recorder:
        def __init__(self): self.selected = []
        def noop(self): pass
        def select_folder(self, folder, readonly=False): self.selected.append(folder)
        def folder_exists(self, folder): self.selected.append(folder); return True
    client = Recorder()
    monkeypatch.setattr(server, "_connect_imap", lambda: client)
    monkeypatch.setattr(server, "_imap_client", None)
    bad = "INBOX\r\nA9 DELETE INBOX"
    calls = [
        lambda: server.get_email("1", folder=bad),
        lambda: server.delete_emails(["1"], folder=bad),
        lambda: server.move_emails(["1"], to_folder="Archive", folder=bad),
        lambda: server.move_emails(["1"], to_folder=bad),
        lambda: server.mark_emails(["1"], folder=bad, read=True),
        lambda: server.forward_email("1", to=["a@b.com"], folder=bad),
        lambda: server.save_attachments("1", folder=bad),
    ]
    for call in calls:
        with pytest.raises(ToolError, match="control character"):
            call()
    assert bad not in client.selected


def test_sending_mail_is_annotated_as_irreversible():
    import asyncio
    tools = {t.name: t for t in asyncio.run(server.mcp.list_tools())}
    for name in ("send_email", "forward_email", "delete_emails"):
        assert tools[name].annotations.destructiveHint is True, name
