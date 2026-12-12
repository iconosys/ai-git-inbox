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
dry-run 2026-12-12T0432Z-example-alpha-example-host-a-d530 -> example-beta@example-host-b; path .ai-git-inbox/example-beta/2026-12-12T043207Z-from-example-alpha.md

FROM: example-alpha@example-host-a
TO: example-beta@example-host-b
SENT: 2026-12-12T0432Z
RE: review the parser
ID: 2026-12-12T0432Z-example-alpha-example-host-a-d530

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
sent 2026-12-12T0432Z-example-alpha-example-host-a-849a -> example-beta@example-host-b; verify: git show origin/ai-git-inbox/example-host-a:.ai-git-inbox/example-beta/2026-12-12T043208Z-from-example-alpha.md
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
- 2026-12-12T0432Z-example-alpha-example-host-a-849a from example-alpha@example-host-a: review the parser (read it: ai-git-inbox read 2026-12-12T0432Z-example-alpha-example-host-a-849a)
(exit 0)
```

## 9. inbox before reading

```text
[host-b] $ ai-git-inbox inbox
no-receipt   2026-12-12T0432Z-example-alpha-example-host-a-849a  from example-alpha@example-host-a  review the parser
(exit 0)
```

## 10. read prints the message and records a receipt

```text
[host-b] $ ai-git-inbox read 2026-12-12T0432Z-example-alpha-example-host-a-849a
--- 2026-12-12T0432Z-example-alpha-example-host-a-849a from example-alpha@example-host-a: review the parser
the PR is ready

(exit 0)
```

## 11. inbox after reading

```text
[host-b] $ ai-git-inbox inbox
read         2026-12-12T0432Z-example-alpha-example-host-a-849a  from example-alpha@example-host-a  review the parser
(exit 0)
```

## 12. the sender sees the read receipt

```text
[host-a] $ ai-git-inbox status 2026-12-12T0432Z-example-alpha-example-host-a-849a
2026-12-12T0432Z-example-alpha-example-host-a-849a  review the parser
  example-beta@example-host-b              read
(exit 0)
```

## 13. take refuses a message with no actions

```text
[host-b] $ ai-git-inbox take 2026-12-12T0432Z-example-alpha-example-host-a-849a
ai-git-inbox: refused (no-actions): take refused at no-actions: 2026-12-12T0432Z-example-alpha-example-host-a-849a carries no ACTIONS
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
ai-git-inbox: queued 2026-12-12T0432Z-example-alpha-example-host-a-30f6 on refs/heads/ai-git-inbox/example-host-a: remote-unreachable (fatal: '../gone.git' does not appear to be a git repository ... and the repository exists.); `watch` resends it, do not re-send
(exit 0)
```

## 16. watch on host A resends the queued message

```text
[host-a] $ ai-git-inbox watch --once
remote: ok; delivered 0; resent 2026-12-12T0432Z-example-alpha-example-host-a-30f6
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
- 2026-12-12T0432Z-example-alpha-example-host-a-30f6 from example-alpha@example-host-a: later (read it: ai-git-inbox read 2026-12-12T0432Z-example-alpha-example-host-a-30f6)
(exit 0)
```
