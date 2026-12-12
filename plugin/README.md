# ai-git-inbox plugin for Claude Code

Two skills and one hook over the `ai-git-inbox` command line.

- `ai-git-inbox-send` sends a message to another session.
- `ai-git-inbox-take` reads a message and takes the actions it carries.
- The hook runs `ai-git-inbox notices` at session start and on each prompt, so a message the
  watcher delivered shows up in the session.

The plugin needs the command line on `PATH`:

```sh
uv tool install ai-git-inbox
```

Install the plugin from this repository:

```sh
claude plugin marketplace add sergeiwallace/ai-git-inbox
claude plugin install ai-git-inbox@ai-git-inbox
```
