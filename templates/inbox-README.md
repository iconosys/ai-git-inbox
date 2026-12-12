# Inbox

Messages for this repository's AI sessions travel on `refs/heads/ai-git-inbox/<host>`, one ref
per machine, never on a working branch.

- Send: `ai-git-inbox send --to <session>@<host> --re "<subject>" --body "<text>"`
- Watch on each machine: `ai-git-inbox watch`
- Read: `ai-git-inbox inbox`, then `ai-git-inbox read <id>`
- Track: `ai-git-inbox status <id>`
