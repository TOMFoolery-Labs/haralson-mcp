# Haralson

[![CI](https://github.com/TOMFoolery-Labs/haralson-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/TOMFoolery-Labs/haralson-mcp/actions/workflows/ci.yml)

A Model Context Protocol (MCP) server for iCloud — Mail, Calendar, Contacts and Notes —
using an Apple app-specific password. Twenty-one tools: read, search, send, edit and delete,
every write previewed by default. All of them are verified against a real account.

It talks to the open protocols Apple supports (IMAP and SMTP for mail, CalDAV for calendar,
CardDAV for contacts), so no private API and no Apple ID password are involved.

## Setup

1. Generate an app-specific password at [account.apple.com](https://account.apple.com)
   (Sign-In and Security → App-Specific Passwords).
2. Put the two credentials in `~/.haralson/.env`, readable by you alone:
   ```bash
   mkdir -p ~/.haralson && chmod 700 ~/.haralson
   cat > ~/.haralson/.env <<'EOF'
   ICLOUD_EMAIL=your.email@icloud.com
   ICLOUD_APP_PASSWORD=your-app-specific-password
   EOF
   chmod 600 ~/.haralson/.env
   ```
   Every way of running the server below reads that file, so no client configuration has
   to hold the password. (Claude Desktop is the exception: it asks for them itself.)
3. Install it in your client.

### Claude Code (plugin)

Needs [uv](https://docs.astral.sh/uv/) on your `PATH`.

```
/plugin marketplace add TOMFoolery-Labs/haralson-mcp
/plugin install haralson@tomfoolery-labs
```

The Code tab of the Claude desktop app takes the same plugin: click **+** beside the
prompt box, then **Plugins**, add `TOMFoolery-Labs/haralson-mcp` under Marketplaces and
install `haralson`. Or type the two commands above into a Code session.

The plugin launches the tagged release with `uvx` on your machine. Third-party
marketplaces do not update on their own: run `/plugin marketplace update tomfoolery-labs`
to pick up a new release.

### Claude Desktop (bundle)

This is for the Chat side of the desktop app, on macOS, Windows or Linux.

1. Download `haralson-<version>.mcpb` from the
   [latest release](https://github.com/TOMFoolery-Labs/haralson-mcp/releases/latest).
2. In Claude Desktop go to **Settings → Desktop app** and click **Manage** next to
   **Extensions** (older versions: Settings → Extensions).
3. Click **Advanced settings**, and under **Extension Developer** click
   **Install Extension…** and pick the file. Double-clicking the file or dragging it into
   the window opens the same dialog.
4. Enter the iCloud email and app-specific password. There is also a read-only switch.
5. Turn the extension on in the Extensions list if it is not already, and restart Claude
   Desktop.

Claude Desktop stores the credentials itself, so step 2 of Setup is not needed here, and
it brings its own `uv`, so nothing else has to be installed. Backups go to
`~/.haralson/backups`.

If you registered Haralson by hand before (a `haralson` entry under `mcpServers` in
`claude_desktop_config.json`), remove that entry. Otherwise Desktop keeps running that
copy alongside or instead of the extension.

### Any other MCP client

```bash
# No install, no venv: uv fetches, builds and caches the package on first run.
uvx --from git+https://github.com/TOMFoolery-Labs/haralson-mcp haralson

# Or install once and get a `haralson` command on PATH.
uv tool install git+https://github.com/TOMFoolery-Labs/haralson-mcp

# Or work from a clone.
uv venv && uv pip install -r requirements.txt   # or: pip install -r requirements.txt
.venv/bin/python src/server.py
```

### Where credentials come from

In order, first one to set a variable wins:

1. The process environment, which is where a client's `env` block and Claude Desktop's
   settings arrive.
2. `.env` in the project root, when running from a clone.
3. `~/.haralson/.env`.

`HARALSON_ENV_FILE=/some/path` reads that one file instead of 2 and 3. Nothing is ever
resolved against the working directory, because clients launch servers from anywhere.

Backups go to `backups/` beside a clone, or `~/.haralson/backups` otherwise;
`HARALSON_BACKUP_DIR` overrides both. Backup files are created `0600` and new backup
folders `0700`, because they hold whole messages, cards and events.

Set `HARALSON_READ_ONLY=1` to run without any of the thirteen tools that send, save,
change or delete: only search, list and get remain. Mail is untrusted input, and this is the
setting to use if your client approves tool calls automatically.

### Registering with another MCP client

With `~/.haralson/.env` in place none of these needs an `env` block; add one only to
override it. `uvx`, nothing to install (pin a commit or tag after `@` to freeze the
version):

```json
{
  "mcpServers": {
    "haralson": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/TOMFoolery-Labs/haralson-mcp", "haralson"]
    }
  }
}
```

`uv tool install`:

```json
{
  "mcpServers": {
    "haralson": {
      "command": "haralson"
    }
  }
}
```

Checkout:

```json
{
  "mcpServers": {
    "haralson": {
      "command": "/absolute/path/to/haralson-mcp/.venv/bin/python",
      "args": ["/absolute/path/to/haralson-mcp/src/server.py"]
    }
  }
}
```

## Tools

### Read

| Tool | Description |
| --- | --- |
| `list_folders()` | Every mail folder with its role (inbox, sent, trash, ...) and message and unseen counts. |
| `search_emails(folder, limit, sender, to, subject, text, since, before, unread, flagged, query)` | Search a mail folder with structured filters (ANDed) or, as an escape hatch, raw IMAP `query`. Returns sender, subject, date, flags and a decoded preview, newest first. |
| `get_email(message_id, folder, max_chars)` | One message in full: headers, decoded body (HTML converted to text), attachment names and sizes. |
| `save_attachments(message_id, folder, filenames, directory, overwrite)` | Write a message's attachments into the download folder (`~/Downloads/Haralson`) or a folder beneath it, never overwriting unless asked. |
| `list_calendars()` | Every calendar with its kind (events or reminders), writability, sharing and colour. |
| `get_calendar_events(start_date, end_date, limit)` | Events across all calendars in a date range, recurrences expanded, sorted by start time. Each carries an `id` for `update_event` and `delete_event`. |
| `list_addressbooks()` | Every address book, for `create_contact`. |
| `search_contacts(query, limit)` | Search all address books. Returns id, name, organization, and every email and phone per contact. |
| `search_notes(query, limit)` | Legacy IMAP notes only — see the caveat below. |

### Write

| Tool | Description |
| --- | --- |
| `move_emails(message_ids, to_folder, folder, dry_run)` | Move messages between folders: archive, file, or restore from Trash. |
| `mark_emails(message_ids, folder, read, flagged, dry_run)` | Mark messages read/unread or flagged/unflagged. |
| `delete_emails(message_ids, folder, permanent, dry_run)` | Move messages to Trash, or expunge them outright with `permanent=True`. |
| `forward_email(message_id, to, folder, body, cc, bcc, include_attachments, subject, dry_run)` | Forward a message with its attachments, with an optional note on top. |
| `send_email(body, to, subject, cc, bcc, reply_to_id, reply_folder, dry_run)` | Send a plain-text email over SMTP and file a copy in Sent. Pass `reply_to_id` to reply in-thread. |
| `create_event(summary, start, end, calendar, all_day, location, description, dry_run)` | Create a timed or all-day event. |
| `update_event(event_id, calendar, summary, start, end, location, description, dry_run)` | Change an event's title, time, location or notes; everything else is preserved. |
| `delete_event(event_id, calendar, dry_run)` | Delete an event (every occurrence of a recurring one), backing up its iCalendar text first. |
| `create_contact(name, phones, emails, organization, addressbook, dry_run)` | Create a contact. |
| `update_contact(contact_id, name, phones, emails, dry_run)` | Edit one contact. |
| `delete_contact(contact_id, dry_run)` | Delete a contact, backing up the card first. |
| `repair_contacts(dry_run, limit, contact_ids)` | Fix systematic contact data defects in bulk or for a chosen subset. |

Every write tool defaults to `dry_run=True`: it reports exactly what would change and sends
nothing. Pass `dry_run=False` to apply. The server also sends usage guidance to the model in
the MCP handshake (`instructions`), covering how the tools chain together and this
preview-then-confirm convention.

Mail:

- **Trash first.** `delete_emails` moves messages to the account's Trash folder (`Deleted
  Messages` on iCloud), so they stay recoverable. It uses IMAP `MOVE` where the server
  offers it and otherwise copy, flag and `UID EXPUNGE`; iCloud has no `MOVE`, so that
  fallback is the live path. Deleting from Trash itself requires `permanent=True`.
- **Permanent deletes are backed up.** With `permanent=True` each message is saved in full to
  `backups/mail-<timestamp>/` as an `.eml` file before it is expunged. Only the requested UIDs
  are expunged (`UID EXPUNGE`), never every `\Deleted` message in the folder.
- **All-or-nothing ids.** Ids are per-folder. If any id is not found, nothing is deleted,
  moved or marked. `move_emails` also checks that the destination exists before opening
  the source folder.
- **Replies thread properly.** With `reply_to_id`, `send_email` reads the original's headers
  and sets `In-Reply-To` and `References`, so the reply lands in the same conversation in
  every mail client. `to` defaults to the original's `Reply-To` or `From`, and `subject` to
  `Re: <original>` (no stacked prefixes). The original text is not quoted automatically.
- **Sent mail is filed.** iCloud's SMTP server does not save outgoing mail, so `send_email`
  appends a copy to the Sent folder after delivery, the same way Mail.app does. If that step
  fails the message has still gone out; the result says `saved_to_sent: false`.
- **Partial refusals are reported.** When the SMTP server accepts some recipients and turns
  others away, the message goes to the accepted ones and the result's `refused` maps each
  rejected address to the server's reason. It is empty on a clean send.

Calendar:

- **Explicit targets.** `create_event` needs `calendar=` when the account has more than one,
  rather than guessing. Naive times are treated as UTC, so pass an offset for local times.
  All-day events take dates, with `end` being the day after the last day.
- **Edits preserve the rest.** `update_event` changes only the fields you pass; alarms,
  attendees, recurrence rules, time zones and custom properties survive. A new time is
  written in the zone the event already uses, so a series anchored in, say,
  `America/Chicago` keeps following that zone's DST changes. Passing `start`
  alone moves the event and keeps its duration. For a recurring event the change applies to
  the series. The save carries an `If-Match` ETag, so a concurrent edit is refused.
- **Backups.** `update_event` and `delete_event` save the event's iCalendar text to
  `backups/` before touching it. Deleting a recurring event removes every occurrence.
- **Reminders lists look like calendars.** iCloud exposes them over CalDAV too; they are the
  entries `list_calendars` reports as `kind: reminders`, and cannot hold events.

Contacts:

- **Creation is guarded.** `create_contact` PUTs with `If-None-Match: *`, so it can never
  overwrite an existing card, and needs `addressbook=` only when there are several.
  `create_event` checks the event's URL the same way before writing.
- **Surgical edits.** Only changed lines are rewritten; every other line — photos, custom
  properties, folded continuations — is preserved byte for byte.
- **Backups.** Originals are saved to `backups/` as a timestamped `.vcf` before any write,
  including deletes. `delete_contact` sends `If-Match` too.
- **Optimistic concurrency.** Every `PUT` carries an `If-Match` ETag, so an edit made on
  another device since the read is reported rather than clobbered.
- **Idempotent.** Re-running a repair on an already-repaired card is a no-op.
- **Targeted runs.** `repair_contacts(contact_ids=[...])` repairs a chosen subset in one
  pass, so a single card can be verified on-device before a bulk run.

## Caveats worth knowing

**Contacts with no `FN`.** iCloud stores many contacts with an empty `FN`, keeping the name
only in the structured `N` property. `search_contacts` falls back `FN` → `N` → `ORG`, so
they still come back named. But the CardDAV filter runs **server-side against `FN` only**,
so such a contact cannot be found by name no matter what you pass — call with an empty
`query` and filter client-side. `repair_contacts` fixes this at the source by populating
`FN`.

**Corrupt stored values.** Some cards arrive with a metadata property concatenated onto a
value, e.g. `+12025550143X-SHARED-PHOTO-DISPLAY-PREF:ALWAYS_ASK`. The line arrives from
Apple already joined, so this is bad data at rest rather than a parsing artifact. Reads
strip the suffix and log a warning; `repair_contacts` splits it back onto its own line.

**CardDAV throttling.** After many requests in a short time, iCloud answers every contacts
request for the account with an empty HTTP 401 for several minutes, even though the
credentials are fine. The server reports this as temporary throttling rather than an
authentication failure, and caches address-book discovery for an hour so routine use makes
one request per call instead of four. A throttled request raises; it never comes back as an
empty search or a "no contact found". If you see it, wait a few minutes.

**Notes.** Notes created in the modern Notes app sync over CloudKit, not IMAP, and are not
reachable here. `search_notes` sees only notes stored on the IMAP account, which for most
accounts is empty. An empty result does not mean the user has no notes.

**Reminders.** The same applies to Reminders since Apple's 2019 upgrade: they sync over
CloudKit and are not exposed over CalDAV. What CalDAV shows is each upgraded list as a
calendar of kind `reminders` (often with a warning emoji in the name) holding two Apple
placeholder items: "The creator of this list has upgraded these reminders" and "Where are my
reminders?". Nothing written there reaches the Reminders app, so there are no reminders
tools. See [Apple's note](https://support.apple.com/HT210220).

## Behaviour

- **Errors are raised, not returned.** Tools raise `ToolError` so the client sees a real
  protocol error, never an error-shaped value a model could mistake for data. An invalid
  IMAP query fails loudly rather than silently falling back to returning all mail.
- **Search filters compile to IMAP criteria.** `sender`, `to`, `subject`, `text`, `since`,
  `before`, `unread` and `flagged` are handed to imapclient as a list, which quotes values
  and formats dates itself, so there is no query string for a model to get wrong. Raw
  `query` remains for `OR` and other things the filters cannot say, but cannot be combined
  with them.
- **Calendar queries are bounded.** Without `end_date` the range defaults to 90 days after
  `start_date` (`DEFAULT_CALENDAR_WINDOW`). A closed interval is also what makes recurrence
  expansion possible.
- **Message previews are bounded.** Only the first 16 KB of each message is fetched
  (`PREVIEW_FETCH_BYTES`), using `BODY.PEEK` so mail is never marked read, and the text is
  MIME-decoded before truncation to 500 characters. `get_email` fetches the whole message,
  still with `BODY.PEEK`, and caps the returned body at `max_chars` (20,000 by default).
  Attachments are listed, and `save_attachments` writes them to disk on request. Writes are
  confined to the download folder (`HARALSON_DOWNLOAD_DIR`, default `~/Downloads/Haralson`)
  and folders beneath it, with symlinks resolved first, and declared filenames are reduced
  to a single safe path component. Mail is untrusted input, so neither a hostile message
  nor a misled model can land a file anywhere else.
- **The IMAP connection is cached** across tool calls and re-established when stale, because
  iCloud caps concurrent connections and throttles repeated logins. Access is serialised
  with a lock, as `IMAPClient` is not thread-safe. CardDAV discovery is cached too, for the
  same reason.
- **Event lookups go by URL.** iCloud rejects the CalDAV query-by-UID report, so events are
  fetched at `<calendar>/<UID>.ics`, with the report kept as a fallback for other servers.
  Single-contact lookups (`update_contact`, `delete_contact`) do the same with
  `<addressbook>/<UID>.vcf`, so editing one contact no longer downloads the whole address
  book; the full `REPORT` remains the fallback for cards stored under another name.
- **TLS is verified on every connection.** IMAP and SMTP share one context
  (`_tls_context`): the system trust store plus the `certifi` roots that CalDAV and
  CardDAV already use through `requests`, so a Python install with no usable system
  store still verifies iCloud. SMTP's STARTTLS gets it explicitly, since `smtplib`'s
  own default checks neither the certificate nor the hostname. Behind a TLS-inspecting
  proxy, set `SSL_CERT_FILE` to its root certificate.
- **Diagnostics go to stderr.** This is a stdio server, so stdout carries the JSON-RPC
  stream exclusively. Set `HARALSON_LOG_LEVEL=DEBUG` for more detail.
- **Event contents stay out of the log.** Clients keep a server's stderr in a log file.
  When the `caldav` library repairs an event iCloud served out of standard, it logs a
  diff of the whole event; the server keeps the one-line notice and drops the diff, at
  every log level.

## Development

```bash
uv pip install -r requirements-dev.txt
.venv/bin/python -m pytest tests/ -q
```

Tests run fully offline against fakes in `tests/fakes.py` — no credentials, no network.
CI (`.github/workflows/ci.yml`) runs them on Python 3.11 through 3.14 for every push and
pull request, then builds the wheel, installs it and completes an MCP handshake over stdio.
`scripts/smoke.py` is the complement: a read-only walk of every tool against the live
account (needs `.env`) that also prints the server facts the mail tools rely on. On
iCloud it shows no `MOVE` capability, so moves and deletes run the copy + flag +
`UID EXPUNGE` fallback, and only Sent and Trash carry special-use flags.
`scripts/roundtrip.py` is the live mail write check: it sends one tagged message to the
account's own address, runs every mail write tool on it (mark, move, reply, delete,
permanent delete) and removes every copy. It sends real mail, so run it deliberately. If a
slow delivery trips it, `--resume <tag>` finishes the cleanup. `scripts/roundtrip_pim.py`
does the same for calendar and contacts: create, update and delete a tagged event on a
non-shared calendar and a tagged contact, verifying each step and the backups
(`--calendar` or `--contacts` runs one half). Space CardDAV-heavy runs out; see the
throttling caveat above.

The fixtures deliberately mirror bytes observed on a real account (CRLF line endings, empty
`FN` with a populated `N`, an undecodable inline photo), because earlier fixtures that
didn't hid real bugs. See `CLAUDE.md` for the architecture and the constraints behind it.

### Releasing

The version lives in four places that a test keeps equal: `pyproject.toml`,
`SERVER_VERSION`, `plugin/.claude-plugin/plugin.json` (including the `@vX.Y.Z` tag its `uvx`
command launches) and `manifest.json`. Bump all four, merge, then push the tag:

```bash
git tag vX.Y.Z && git push origin vX.Y.Z
```

The tag is what the Claude Code plugin runs, and `.github/workflows/release.yml` builds the
Claude Desktop bundle from it and attaches it to a GitHub release. To build the bundle
locally, run `scripts/build_mcpb.sh` (needs Node for `npx`); it writes
`dist/haralson-<version>.mcpb`. `claude plugin validate ./ --strict` checks the marketplace manifest and
`claude plugin validate ./plugin --strict` the plugin.
