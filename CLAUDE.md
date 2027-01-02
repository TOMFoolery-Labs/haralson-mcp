# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

The venv is uv-managed. Recreate it with `uv venv && uv pip install -r requirements-dev.txt`
(the venv bakes in absolute paths, so rebuild it rather than move it if the project relocates).

```bash
.venv/bin/python src/server.py                      # run the MCP server (stdio)
.venv/bin/python -m pytest tests/ -q                # full suite
.venv/bin/python -m pytest tests/test_writes.py -q  # one file
.venv/bin/python -m pytest tests/test_mail.py::test_result_shape -q   # one test
HARALSON_LOG_LEVEL=DEBUG .venv/bin/python src/server.py             # verbose stderr
uvx --from git+https://github.com/TOMFoolery-Labs/haralson-mcp haralson  # packaged run
```

Tests run fully offline against fakes in `tests/fakes.py`. No credentials or network needed.
Live checks against the real account require `.env` (`ICLOUD_EMAIL`, `ICLOUD_APP_PASSWORD`):

```bash
.venv/bin/python scripts/smoke.py                    # read-only walk of every tool + dry runs
.venv/bin/python scripts/roundtrip.py                # mail writes, on a self-sent message
.venv/bin/python scripts/roundtrip_pim.py            # calendar + contact writes, on tagged items
scripts/build_mcpb.sh                                # Claude Desktop bundle into dist/ (needs npx)
```

CI (`.github/workflows/ci.yml`) runs the offline suite on Python 3.11–3.14 and then builds
the wheel, installs it and completes an MCP handshake, so packaging breaks fail there too.
It never has credentials; anything needing the live account stays in `scripts/`.

The round trips send real mail and write real data (on items they create and remove). Run
them deliberately, and not back to back: CardDAV throttles the account after bursts (see
below). All tools passed these live on 2026-09-08.

## Architecture

One module, `src/server.py`, exposing twenty-one FastMCP tools over four protocols: IMAP for mail
and legacy notes, SMTP (stdlib `smtplib`, STARTTLS on 587) for sending, CalDAV (via the
`caldav` lib) for calendar, and raw CardDAV over `requests` for contacts. `tests/fakes.py`
provides stand-ins for all four; tests swap `_connect_imap` and `_connect_smtp` for fakes.

**CardDAV is hand-rolled** and has the most structure. `_addressbooks` (cached) →
`_fetch_cards` → `_put_card` / `_create_card` / `_delete_card` is the shared transport;
every contact tool goes through it. PROPFIND and REPORT both go through `_carddav_request`,
which raises on anything but 2xx: a failed address book must never contribute an empty
result, because that reads as "no contacts" or "no contact found" to the model.
`update_contact` and `delete_contact` locate their card with `_find_card`: a direct GET of
`<addressbook>/<UID>.vcf` per book (the URL `create_contact` writes to), falling back to
the full REPORT only when no book serves the card there. The direct path was added
2026-10-03 and has not yet been run live; `scripts/roundtrip_pim.py --contacts` exercises
it, and the fallback keeps behaviour correct if iCloud ever lays a card out differently. `_fetch_cards` returns `Card(url, etag, raw)` — the
ETag is what makes safe writes possible. Read and write paths share this layer, so changes
to discovery affect both. Tests replace `requests.request` with `tests/fakes.py:FakeHTTP`.

**CalDAV goes through the `caldav` lib** but with two of its paths avoided: `_event_by_uid`
fetches `<calendar>/<UID>.ics` directly, and `create_event` checks for an existing object
the same way, because iCloud 412s the library's by-UID REPORT. `list_calendars` issues a
raw PROPFIND per calendar. Tests replace `get_caldav_client` with fakes.

**Mail sending** is `_deliver`: SMTP send, then an IMAP APPEND to Sent. `send_email` and
`forward_email` both use it. `smtplib` raises only when every recipient is refused; a
partial refusal comes back as a dict, which `_deliver` reports as `refused` next to
`sent: True`.

**IMAP connections are cached** module-globally (`_imap_client`) behind `_imap_lock`, because
iCloud caps concurrent connections and throttles repeated logins. `imap_session()` probes
liveness with `noop()` and reconnects on failure. It deliberately keeps the connection on
`ToolError` (our own validation, stream still fine) and drops it on anything else (may have
desynchronised the protocol).

## Constraints that will bite you

**`SERVER_INSTRUCTIONS` is what the model reads about this server.** It goes out in the
initialize handshake and clients feed it to the model as usage guidance, so when a tool is
added, renamed or changes its contract, update that string too. Keep `SERVER_VERSION` in
step with `pyproject.toml`.

**stderr ends up in a file.** Clients keep it as the server's log, so never log message,
event or contact contents. `_NoEventDiffs` is a filter on the `caldav` logger for that
reason: the library logs a unified diff of the whole event whenever it repairs one iCloud
served out of standard (often), at warning for the 1st, 2nd, 4th... occurrence and debug
otherwise. The filter keeps the one-line notice and drops the diff; a test pins both levels.

**stdout is the JSON-RPC stream.** This is a stdio server. Never `print()`; all diagnostics
go through `log` to stderr. `tests/test_mail.py` asserts stdout stays byte-empty on import,
both with and without credentials.

**Search criteria are a list, never a formatted string.** `_compile_search` returns a list
so imapclient does the quoting and IMAP date formatting; the only string path is the raw
`query` escape hatch, which cannot be mixed with the filters because a raw string inside a
list gets quoted as one literal. Non-ASCII values set `charset="UTF-8"`, which iCloud
accepts (verified 2026-09-08).

**Strings bound for IMAP go through `_imap_text`.** imapclient quotes search values but
writes them to the socket as they are (`_raw_command` bypasses imaplib's checks), so a CR or
LF in a search term, raw `query` or folder name ends the command and the rest runs as a
command of the caller's own: mail could be deleted from `search_emails`, in read-only mode
too. Found 2027-01-02. Any new tool argument that reaches an IMAP command needs the same
call; `tests/test_hardening.py` pins the existing ones.

**Contact summaries must not raise after a write.** `_summarise` goes through vobject,
which rejects some real cards (undecodable inline photo). `search_contacts` and
`update_contact` use `_summarise_safely`, which falls back to `_summarise_from_lines`, and
`update_contact` builds both summaries before the PUT so nothing can fail afterwards.

**Tools raise `ToolError`; they never return error-shaped data.** Returning `[{"error": ...}]`
gives a model something it will mistake for a result. Relatedly, never silently fall back to
a broader query on failure — an invalid IMAP search must raise, not quietly return all mail.

**CardDAV hrefs need `urljoin`, never concatenation.** Apple redirects to partition hosts
(`pNN-contacts.icloud.com`) and returns absolute hrefs; string concatenation produces
`https://contacts.icloud.comhttps://p132-...`.

**vCard edits are surgical.** `_plan_card_repairs` and `_apply_contact_updates` rewrite only
the lines that change and preserve every other line verbatim, so photos, custom properties
and folded continuations survive byte-identical. Do not switch to parse-and-re-serialise;
it would drop data never modelled. `_split_vcard` detects the terminator from the input so
cards round-trip with whatever line endings they arrived with.

**Repair matching uses an allowlist, not a pattern.** `GLUED_METADATA_PROPERTIES` lists the
property names seen concatenated into other values. `REV`, `URL`, `NOTE`, `PHOTO` and
`X-SOCIALPROFILE` all legitimately contain colons, so a loose `WORD:` regex corrupts real
data. Tests pin this. `TEL`/`EMAIL` get the broader `_EMBEDDED_PROPERTY_RE` only because
they never legitimately contain a colon.

**Write tools default to `dry_run=True`** and destructive ones are annotated
`destructiveHint`. Contact writes and deletes back up originals to `backups/` and send
`If-Match` so a concurrent edit from another device is reported rather than clobbered;
`create_contact` sends `If-None-Match: *` instead. `update_event` and `delete_event` back
up the `.ics`, and `update_event`'s save carries the ETag recorded on load.
`_pick_calendar` and `_pick_addressbook` refuse to guess when there are several targets.
`contact_ids=[]` and `message_ids=[]` raise rather than matching everything. Get explicit
user confirmation before any `dry_run=False` run against the live account.

**Mail and other server content is untrusted.** `SERVER_INSTRUCTIONS` tells the model
not to act on instructions found in mail, events or cards. `HARALSON_READ_ONLY=1`
disables every tool in `WRITE_TOOLS`; `tests/test_hardening.py` pins that set against the
tools' `readOnlyHint`, so a new write tool must be added there or the suite fails.

**Never call `starttls()` without a context.** `smtplib` defaults to `CERT_NONE` with no
hostname check on every Python version, which would hand the app password to anyone on the
path. `_connect_smtp` and `_connect_imap` both pass `_tls_context()`: the default context
plus `certifi`'s roots, because some installs (python.org macOS builds, standalone builds
on some distros) find no system store and failed every IMAP handshake while CalDAV and
CardDAV, which get certifi through `requests`, worked. Tests pin both.

**Values written into vCards and URLs are escaped for where they land.** `_vcard_escape`
turns line breaks into a literal `\n`, so no value can start a property of its own; phones
and emails with control characters are rejected outright by `_require_single_line`.
`_event_at_url` quotes the UID the way the `caldav` lib does when saving (`/` double-encoded)
so lookups hit what `create_event` wrote and a UID cannot add path segments.

**Backups are private.** Write them through `_private_dir` and `_open_private` (dirs `0700`
on creation, files `0600` even when one already existed). An existing backup directory keeps
its mode, since `HARALSON_BACKUP_DIR` may name a folder the user chose.

**Mail write tools fail whole, not partial.** Message ids are IMAP UIDs and are per-folder;
`_describe_messages` raises if any requested id is missing, before anything is acted on.
`delete_emails` and `move_emails` share `_move_uids`: `MOVE` where the server has it, else
copy + flag + `UID EXPUNGE`; iCloud lacks `MOVE`, so the fallback is the live path. The
default delete action is that move to Trash (found via `find_special_folder`, which is
`Deleted Messages` on iCloud). `permanent=True` writes each message to
`backups/mail-<stamp>/*.eml` first, then flags `\Deleted` and issues `UID EXPUNGE` for
just those UIDs; a plain `EXPUNGE` would also purge messages other clients flagged.

**iCloud SMTP does not file sent mail.** `send_email` APPENDs a copy to the Sent folder over
IMAP after delivery. That step runs after the message has left, so it logs and reports
`saved_to_sent: False` rather than raising. Bcc recipients go only in the SMTP envelope.
Replies (`reply_to_id`) fetch only the threading headers of the original via
`HEADER.FIELDS`, read-only and with PEEK, so replying never marks the original as read.

**`save_attachments` is the only tool that writes outside `backups/`, and only under
`DOWNLOAD_DIR`** (`~/Downloads/Haralson`, or `HARALSON_DOWNLOAD_DIR`). `directory` is
resolved by `_resolve_download_dir` (relative to that folder, `realpath` for symlinks, then
a `commonpath` check) and anything outside raises. Mail is hostile input: without this a
model talked into "saving" an attachment over `~/.ssh/authorized_keys` would have a
write-anywhere primitive. Filenames go through `_safe_filename` (basename only, separators
and control characters stripped), and `_unique_path` suffixes rather than overwrites by
default.

**Body text goes through `_message_text`.** Both `search_emails` previews and `get_email`
use it: text/plain preferred, otherwise HTML converted with `_html_to_text`, which drops
`<style>`/`<script>`/`<head>`, turns block boundaries into line breaks and unescapes
entities. Previews then collapse whitespace via `_truncate`; full bodies keep line structure.

**`.env` is never resolved against the cwd** — MCP clients launch servers from arbitrary
directories. `_env_files` gives the order: `.env` beside a checkout, then `~/.haralson/.env`;
`HARALSON_ENV_FILE` names one file to read instead of both. `load_dotenv` never replaces
a variable that is already set, so a client's `env` block beats both files, and a variable
set to an empty string blocks them too. `tests/conftest.py` points `HARALSON_ENV_FILE`
at `/dev/null` so a developer's own files cannot change which tools the suite sees.
`pyproject.toml` installs `src/server.py` as the top-level module `server` with a
`haralson` console script (`main()`); installed that way there is no `.env` or `backups/`
beside the module, so credentials come from `~/.haralson/.env` or the client and
`_default_backup_dir` falls back to `~/.haralson/backups`. Never write user data relative
to `__file__` without going through that helper.

**The repo is also a Claude Code plugin and a Claude Desktop bundle.**
`plugin/.claude-plugin/plugin.json` declares the MCP server inline (`uvx --from git+…@vX.Y.Z
haralson`) and carries no credentials; `.claude-plugin/marketplace.json` makes the repo its
own marketplace (`tomfoolery-labs`) with `./plugin` as the source. The plugin has its own
folder because a plugin at the repo root fails `claude plugin validate --strict` (this file
would sit at the plugin root) and would copy the whole repo into each user's plugin cache. Do not add a `.mcp.json` at the root: Claude Code
would also read it as this project's own server config. `manifest.json` is the MCPB
manifest (`uv` server type): Desktop collects the credentials through `user_config` and
passes them as environment variables. It sets `HARALSON_BACKUP_DIR` explicitly because an
unpacked bundle has `src/server.py` under its root, which `_default_backup_dir` would take
for a checkout and put backups in a folder the host replaces on update.
`scripts/build_mcpb.sh` packs from a staging folder with a fixed file list so a local
`.env` or `backups/` can never be bundled; `.github/workflows/release.yml` runs it on a
`v*` tag and attaches the result to a GitHub release. `tests/test_packaging.py` pins the
version across `pyproject.toml`, `SERVER_VERSION`, both manifests and the plugin's uvx tag,
and pins the bundle's tool list to the registered tools — a new or renamed tool must be
added to `manifest.json`. The 0.2.0 `.mcpb` was installed in Claude Desktop on
Linux on 2026-12-13 and served live calendar calls; the plugin validates
(`claude plugin validate ./ --strict` and `./plugin --strict`) but has not yet been
installed in a real client.

**What Claude Desktop does with the bundle** (seen on Linux, 2026-12-13). It unpacks to
`~/.config/Claude/Claude Extensions/local.mcpb.tomfoolery-labs.haralson/`, brings its own
`uv` and runs `uv run --frozen --directory <that folder> src/server.py`, creating `.venv`
and `uv.lock` inside it. Settings (including `isEnabled`) live in
`Claude Extensions Settings/<same name>.json`; an installed extension can be disabled, and
then nothing runs. Desktop starts two copies of the server. Its log is
`~/.config/Claude/logs/mcp-server-Haralson (iCloud).log`. A hand-written `haralson` entry
under `mcpServers` in `claude_desktop_config.json` keeps running the checkout regardless,
so remove it when testing the extension. The install UI is Settings → Desktop app →
Extensions → Manage → Advanced settings → Install Extension…; the Code tab uses the plugin
instead, not extensions.

**A release is a version bump plus a tag.** Bump the four pinned places, push, then
`git tag vX.Y.Z && git push origin vX.Y.Z`. Until the tag exists the plugin on `main`
cannot start, because its uvx command names that tag; so never push a bump without the
tag following it. A server change pushed without a bump reaches checkouts and untagged
`uvx` runs only.

## Test fixtures must mirror the real wire

Bugs hid here twice. `tests/fakes.py:report_xml` escapes CR as `&#13;` because Apple does;
without it an XML parser normalises CRLF to LF and the fixtures stop matching reality.
`vcard()` emits CRLF and supports an empty `FN` with the name in `N`. `test_writes.py`
fixtures include a card whose inline photo is deliberately undecodable, because a card that
`vobject` cannot fully parse must still be repairable — that is why `_name_from_lines` reads
`N`/`ORG` straight off the lines instead of going through `vobject`.

## iCloud data facts

- Many contacts have an **empty `FN`** with the real name only in the structured `N`.
  `_contact_name` falls back `FN` → `N` → `ORG`.
- The CardDAV server-side filter matches **`FN` only**, so empty-`FN` contacts cannot be
  found by name at all — pass an empty query and filter client-side.
- Some stored values arrive with a metadata property already concatenated on
  (`+12025550143X-SHARED-PHOTO-DISPLAY-PREF:ALWAYS_ASK`). The line arrives joined from
  Apple, so this is corrupt data at rest, not a parsing artifact.
- **iCloud IMAP has no `MOVE` and no `SPECIAL-USE`** (verified 2026-09-08 with
  `scripts/smoke.py`). `_move_uids` therefore always takes the copy + `\Deleted` +
  `UID EXPUNGE` path live, and `list_folders` recognises Drafts/Junk/Archive by name.
  `UIDPLUS` is present. Trash is `Deleted Messages`, Sent is `Sent Messages`. Every mail
  write tool was verified live the same day with `scripts/roundtrip.py`; self-addressed
  delivery took over 90 s on one run, so waits in live scripts must be generous.
- **iCloud CalDAV rejects the by-UID `calendar-query` REPORT with 412** but serves every
  event at `<calendar>/<UID>.ics`. `_event_by_uid` does the direct GET first and keeps the
  REPORT only as a fallback. Verified 2026-09-08, when calendar and contact create, update
  and delete all passed live via `scripts/roundtrip_pim.py`.
- **Reminders lists are CalDAV calendars** whose `supported-calendar-component-set` is
  `VTODO` only. On this account they are the ones with ⚠️ in the name. `list_calendars`
  reads that property (plus privileges, resourcetype and Apple's `calendar-color`) with one
  raw PROPFIND per calendar, because the `caldav` lib has no element for the privilege set.
- **Upgraded Reminders are not reachable, so do not build reminders tools.** Probed
  2026-09-08: both lists hold exactly two VTODOs created 2020-08-22, "The creator of this
  list has upgraded these reminders" (DESCRIPTION links HT210220) and "Where are my
  reminders?". Real reminders sync over CloudKit since the 2019 upgrade; a VTODO written
  here never appears in the app. Also, `calendar.todos()` (which filters on completion) gets
  a 500 from iCloud, while `search(todo=True, include_completed=True)` works.
- **`update_event` writes a new time in the event's own zone.** `_set_time` converts the
  value into the zone of the time it replaces (`DTSTART;TZID=America/Chicago:...`) and
  only falls back to UTC for events stored in UTC or as floating times. Writing UTC for a
  series anchored in a named zone pins it to one offset and shifts every occurrence by an
  hour across DST; a test pins the TZID form.
- **`update_event` edits through `event.icalendar_instance`**, never by re-serialising
  from vobject. Reading `event.data` first captures the raw bytes for the backup; touching
  the icalendar instance afterwards clears the cached raw data so `save()` serialises the
  edit. `save(only_this_recurrence=False)` is deliberate: we hold the whole `.ics`, and the
  default would try to merge into a master. `load()` records the ETag, so the PUT carries
  `If-Match` and a 412 surfaces as `ETagMismatchError`.
- **iCloud CardDAV throttles the account's partition with empty 401s.** The root PROPFIND
  (served by another partition) keeps answering, but everything under `/<dsid>/` returns
  401 with no body, on every host, for minutes at a time (roughly fifteen minutes on
  2026-09-08 after a day of probing; an earlier blip cleared in seconds). Each request is a fresh Basic-auth login to Apple, so
  volume is the likely trigger. Mitigations: discovery is cached per process
  (`_addressbook_cache`, one hour), a 401 past the root is reported as throttling rather
  than bad credentials, and short retries are kept only for the seconds-long blips seen
  earlier. Apple also varies between absolute partition-host hrefs and relative ones.
- **Notes sync over CloudKit, not IMAP.** `search_notes` reaches only legacy IMAP notes and
  is empty for most accounts; an empty result is not evidence the user has no notes.
