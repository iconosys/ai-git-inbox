# User guide

## Install

```sh
uv tool install ai-git-inbox
ai-git-inbox --help
```

For Claude Code, add the plugin too:

```sh
claude plugin marketplace add sergeiwallace/ai-git-inbox
claude plugin install ai-git-inbox@ai-git-inbox
```

Codex and Gemini CLI users can paste `templates/AGENTS.md` or `templates/GEMINI.md` into their
instructions file.

## Set up a repository

Every machine shares one git remote. Copy `templates/ai-git-inbox.toml` to the repository root
as `ai-git-inbox.toml`, list the hosts in `machines`, and set each machine's own id where it
runs, for example with `AI_GIT_INBOX_HOST=example-host-a`. Each session names itself with
`AI_GIT_INBOX_SESSION` and registers so the watcher can deliver to it:

```sh
export AI_GIT_INBOX_SESSION=example-alpha
ai-git-inbox register
```

## Send

```sh
ai-git-inbox send --to example-beta@example-host-b --re "review the parser" --body "see the PR"
```

The message is committed to `refs/heads/ai-git-inbox/<this host>` by plumbing and pushed as a
fast-forward; your branch, index and working tree are not touched. The command prints a
`verify:` line that shows the file on the remote. A send that could not be confirmed is
journaled and reported `queued`; `watch` resends it, so do not send it again.

`--dry-run` prints the file and writes nothing. `--json` prints one JSON record.

## Receive

Run the watcher on each machine:

```sh
ai-git-inbox watch            # polls every poll_interval_s (never more often than 15 s)
ai-git-inbox watch --once     # one poll
```

Each poll fetches every host's ref, writes one notice per matched session, holds a message from
a sender outside `allow_senders` under `<state_dir>/held/`, and records each id once in
`<state_dir>/delivered.jsonl`. If the remote cannot be reached, it says `remote: unreachable
(<reason>)` in its output and in `<state_dir>/status.json`, and still reads the tips it fetched
last.

The plugin's hook prints a session's notices (`ai-git-inbox notices`). Then:

```sh
ai-git-inbox inbox                  # this session's messages and their state
ai-git-inbox read <id>              # print it and record a read receipt
ai-git-inbox take <id>              # take its ACTIONS (needs an action-provider adapter)
ai-git-inbox status <id>            # each recipient's state, from any machine
ai-git-inbox confirm <id>           # as the sender, confirm a take
```

## Exit codes

| Code | Meaning |
|---|---|
| 0 | done; a send reported `queued` also exits 0 |
| 1 | a git or store step failed, or a send is neither landed nor queued |
| 2 | usage |
| 5 | refused before any write: bad address, unknown machine, unresolved sender, oversize, secret shape, no store for the rung |
| 6 | an action check refused the send before any write |
| 7 | a lifecycle verb refused at a named step |

## Further reading

- [Address grammar](address-grammar.md)
- [Envelope format](envelope-format.md)
- [Ports](ports.md), including the `MessageStore` port and its conformance suite
