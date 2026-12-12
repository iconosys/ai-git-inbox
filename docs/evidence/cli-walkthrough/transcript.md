# CLI walkthrough

Two clones of one local bare remote, driven with the installed wheel.

## 1. help lists every verb

```text
[host-a] $ ai-git-inbox --help
usage: ai-git-inbox [-h] [--version] [--repo REPO]
                    {send,parse,match,inbox,status,read,take,confirm,watch,register,notices} ...

ai-git-inbox: send, read and track messages between AI sessions, carried by
git refs.

positional arguments:
  {send,parse,match,inbox,status,read,take,confirm,watch,register,notices}
    send                send a message
    parse               parse message files, or every message on the fetched
                        inbox refs
    match               show which sessions an address list reaches on a
                        machine
    inbox               list the messages addressed to this session
    status              show each recipient's state for one message
    read                print messages and record that this session read them
    take                take a message's actions after reading it
    confirm             as the sender, confirm a recipient's take
    watch               run the watcher: fetch, match and write notices
    register            register this session so the watcher can deliver to it
    notices             print this session's undelivered notices (the plugin
                        hook runs this)

options:
  -h, --help            show this help message and exit
  --version             show program's version number and exit
  --repo REPO           the git checkout (default: cwd)
(exit 0)
```

## 2. register the receiving session

```text
[host-b] $ ai-git-inbox register
registered example-beta@example-host-b
(exit 0)
```

## 3. dry-run shows the file and writes nothing

```text
[host-a] $ ai-git-inbox send --to example-beta@example-host-b --re 'review the parser' --body 'the PR is ready' --dry-run
dry-run 2026-12-12T1843Z-example-alpha-example-host-a-ac3f -> example-beta@example-host-b; path .ai-git-inbox/example-beta/2026-12-12T184319Z-from-example-alpha.md

FROM: example-alpha@example-host-a
TO: example-beta@example-host-b
SENT: 2026-12-12T1843Z
RE: review the parser
ID: 2026-12-12T1843Z-example-alpha-example-host-a-ac3f

the PR is ready

(exit 0)
```

## 4. refused before any write: unknown machine

```text
[host-a] $ ai-git-inbox send --to example-beta@example-host-z --re typo --body x
ai-git-inbox: refused (unknown-machine): example-host-z (pass --allow-unknown-machine)
(exit 5)
```

## 5. refused before any write: secret shape

```text
[host-a] $ ai-git-inbox send --to example-beta@example-host-b --re creds --body 'token ghp_QQQQQQQQQQQQQQQQQQQQQQQQQQQQQQ'
ai-git-inbox: refused (secret-shape): the message matches the github-token pattern class
(exit 5)
```

## 6. send lands on the host's own ref

```text
[host-a] $ ai-git-inbox send --to example-beta@example-host-b --re 'review the parser' --body 'the PR is ready'
sent 2026-12-12T1843Z-example-alpha-example-host-a-ac3f -> example-beta@example-host-b; verify: git show origin/ai-git-inbox/example-host-a:.ai-git-inbox/example-beta/2026-12-12T184319Z-from-example-alpha.md
(exit 0)
```

## 7. watch on host B delivers a notice

```text
[host-b] $ ai-git-inbox watch --once
remote: ok; delivered 1
(exit 0)
```

## 8. the hook prints the notice

```text
[host-b] $ ai-git-inbox notices
ai-git-inbox: 1 message(s) for example-beta:
- 2026-12-12T1843Z-example-alpha-example-host-a-ac3f from example-alpha@example-host-a: review the parser (read it: ai-git-inbox read 2026-12-12T1843Z-example-alpha-example-host-a-ac3f)
(exit 0)
```

## 9. inbox before reading

```text
[host-b] $ ai-git-inbox inbox
no-receipt   2026-12-12T1843Z-example-alpha-example-host-a-ac3f  from example-alpha@example-host-a  review the parser
(exit 0)
```

## 10. read prints the message and records a receipt

```text
[host-b] $ ai-git-inbox read 2026-12-12T1843Z-example-alpha-example-host-a-ac3f
--- 2026-12-12T1843Z-example-alpha-example-host-a-ac3f from example-alpha@example-host-a: review the parser
the PR is ready

(exit 0)
```

## 11. inbox after reading

```text
[host-b] $ ai-git-inbox inbox
read         2026-12-12T1843Z-example-alpha-example-host-a-ac3f  from example-alpha@example-host-a  review the parser
(exit 0)
```

## 12. the sender sees the read receipt

```text
[host-a] $ ai-git-inbox status 2026-12-12T1843Z-example-alpha-example-host-a-ac3f
2026-12-12T1843Z-example-alpha-example-host-a-ac3f  review the parser
  example-beta@example-host-b              read
(exit 0)
```

## 13. take refuses a message with no actions

```text
[host-b] $ ai-git-inbox take 2026-12-12T1843Z-example-alpha-example-host-a-ac3f
ai-git-inbox: refused (no-actions): take refused at no-actions: 2026-12-12T1843Z-example-alpha-example-host-a-ac3f carries no ACTIONS
(exit 7)
```

## 14. an unreachable remote is reported, not read as no messages

```text
[host-b] $ ai-git-inbox watch --once
remote: unreachable (fatal: '../gone.git' does not appear to be a git repository ... and the repository exists.); delivered 0
(exit 0)
```

## 15. a send that cannot reach the remote is queued

```text
[host-a] $ ai-git-inbox send --to example-beta@example-host-b --re later --body 'queued one'
ai-git-inbox: queued 2026-12-12T1843Z-example-alpha-example-host-a-6a80 on refs/heads/ai-git-inbox/example-host-a: remote-unreachable (fatal: '../gone.git' does not appear to be a git repository ... and the repository exists.); `watch` resends it, do not re-send
(exit 0)
```

## 16. watch on host A resends the queued message

```text
[host-a] $ ai-git-inbox watch --once
remote: ok; delivered 0; resent 2026-12-12T1843Z-example-alpha-example-host-a-6a80
(exit 0)
```

## 17. host B, back online, receives the resent message

```text
[host-b] $ ai-git-inbox watch --once
remote: ok; delivered 1
(exit 0)
```

## 18. and its hook shows it

```text
[host-b] $ ai-git-inbox notices
ai-git-inbox: 1 message(s) for example-beta:
- 2026-12-12T1843Z-example-alpha-example-host-a-6a80 from example-alpha@example-host-a: later (read it: ai-git-inbox read 2026-12-12T1843Z-example-alpha-example-host-a-6a80)
(exit 0)
```

## 19. with fetch_also, watch reads main's tree; a command with no FROM: is refused

```text
[host-b] $ ai-git-inbox watch --once --json
{"delivered": [["legacy-note-1", "example-beta"]], "outcomes": {"legacy-cmd-1": "session-refused", "legacy-note-1": "written"}, "remote": "ok", "resent": []}
(exit 0)
```

## 20. the hook shows the message read from main

```text
[host-b] $ ai-git-inbox notices
ai-git-inbox: 2 message(s) for example-beta:
- 2026-12-12T1843Z-example-alpha-example-host-a-6a80 from example-alpha@example-host-a: later (read it: ai-git-inbox read 2026-12-12T1843Z-example-alpha-example-host-a-6a80)
- legacy-note-1 from example-alpha@example-host-a: left in main (read it: ai-git-inbox read legacy-note-1)
(exit 0)
```

## 21. the ledger ends on a torn line, as after a crash

```text
[host-b] $ tail -n 1 <demo>/state-host-b/delivered.jsonl
{"id": "torn-by-a-crash", "outc(exit 0)
```

## 22. host A sends again

```text
[host-a] $ ai-git-inbox send --to example-beta@example-host-b --re after --body x
sent 2026-12-12T1843Z-example-alpha-example-host-a-d478 -> example-beta@example-host-b; verify: git show origin/ai-git-inbox/example-host-a:.ai-git-inbox/example-beta/2026-12-12T184321Z-from-example-alpha-d478.md
(exit 0)
```

## 23. watch skips the torn line and cuts it before appending the new record

```text
[host-b] $ ai-git-inbox watch --once
remote: ok; delivered 1
(exit 0)
```

## 24. the ledger now ends on a whole record

```text
[host-b] $ tail -n 1 <demo>/state-host-b/delivered.jsonl
{"at": "2026-12-12T18:43:22Z", "blob": "7337d9aa2c5c134ad5315bb2238e44a85e9e98cd", "classes": {"example-beta": "direct"}, "expired": [], "held": [], "id": "2026-12-12T1843Z-example-alpha-example-host-a-d478", "layers": {"example-beta": {"hook": "written"}}, "outcome": "written", "path": ".ai-git-inbox/example-beta/2026-12-12T184321Z-from-example-alpha-d478.md", "pending": false, "pending_targets": [], "reason": "", "source": "ai-git-inbox/example-host-a", "targets": ["example-beta"]}
(exit 0)
```

## 25. a corrupt middle ledger line stops the watcher, naming the line

```text
[host-b] $ ai-git-inbox watch --once
ai-git-inbox: <demo>/state-host-b/delivered.jsonl unreadable (line 2 is not JSON); the watcher stopped
(exit 1)
```
