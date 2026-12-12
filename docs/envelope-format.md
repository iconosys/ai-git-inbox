# Envelope format

A message is one Markdown file: a header of `KEY: value` lines, a blank line, then the body.

```text
FROM: example-alpha@example-host-a
TO: example-beta@example-host-b
SENT: 2026-01-02T0304Z
RE: one-line subject
ID: 2026-01-02T0304Z-example-alpha-example-host-a-0a1b
ACTIONS: example-task-1@example-repo

body text
```

| Key | Meaning |
|---|---|
| `FROM` | the sending session, `slug@host` |
| `TO` | the address list ([grammar](address-grammar.md)) |
| `SENT` | UTC minute, `YYYY-MM-DDTHHMMZ` |
| `RE` | one-line subject |
| `ID` | `<SENT>-<slug>-<host>-<4 hex>` unless `send --id` set it; `[A-Za-z0-9._:-]` only |
| `ACTIONS` | optional `<task-id>@<repo>` list a recipient takes |
| `ACTIONS-NOTE` | `assigned-allowed` when `send --allow-assigned` let an assigned action through |
| `FORWARDED-FOR`, `FIRSTMATE-LEASE` | optional; `build_message(forwarded_for=..., firstmate_lease=...)` writes them and the parser keeps them |

The header ends at the first blank line, and the body is opaque. A header line with any other
key, or a repeated key, refuses the file (`malformed:header-line`, `malformed:duplicate-header`),
so an old reader never misreads a newer file. The body is capped at `max_bytes` (4096 by
default) on send and on receipt. The send checks the body as stored, with the trailing newline
the builder adds, so a body that fits on send also fits on receipt. A `build_message(launch_event=...)` body is the JSON carrier
`{"message": <body>, "launch_event": <event>}`, and the cap and the secret-shape check run on
that carrier.

The sender refuses, before any write, a body that matches a secret shape (an AWS access key id,
a PEM private key, a GitHub token, an `sk-` key, a `Bearer` token, or a literal from
`--deny-pattern-file`), naming the class and never the matched text.

## Paths

A message lands at `<inbox_dir>/<dir>/<UTC-seconds>-from-<sender-slug>.md`, where `<dir>` is the
one recipient's slug, or `_broadcast` for any other list. Two sends in one second from one
session get distinct paths, and a resend of one id adds no second copy.

## Legacy files

A file whose first line is not a known header reads through two legacy forms:

- `FROM: slug (machine)` and `TO: slug (machine, any note)` read `slug@machine`; a parenthetical
  that is not a machine name reads `slug@*`.
- A file with no `TO:` line under `<inbox_dir>/<slug>/` is addressed to `<slug>@*`. Anywhere
  else it is refused as `unaddressed`.

Such a file's id is `<source>:<path>`.

## Receipts

A receipt is a JSON `recipient-state/1` record (`schema`, `rung`, `message_id`, `recipient`,
`event`, `at`, plus `message_ref` and `evidence`) at
`<inbox_dir>/_receipts/<YYYY-MM-DD>/<message-id>/<slug>@<host>.<event>.json` on the acting
machine's ref. The recipient writes `read`, `taken` and `expired`; the sender writes `confirmed`
and `confirm-refused`. Retention drops a receipt with the message it names.
