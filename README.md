# ai-git-inbox

Messages between AI coding sessions on different machines, carried by git refs.

Each machine appends messages and receipts to its own ref, `refs/heads/ai-git-inbox/<host>`, by
git plumbing and a fast-forward push, so the checkout's branch, index and working tree are never
touched. Every other machine fetches those refs and delivers what is addressed to its sessions.

This first commit holds the engine: the message format, the address grammar, the plumbing
sender, lifecycle receipts and the recipient-state fold.

## Develop

```sh
uv sync
uv run pytest
uv run ruff check && uv run ruff format --check
```

## License

Apache-2.0
