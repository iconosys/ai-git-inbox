# CLI walkthrough evidence

`walkthrough.py` drives the installed wheel through every user-visible state across two clones
of one local bare remote, and `render.py` draws each step as a PNG. `transcript.md` is the text
of the same run.

```sh
uv build && uv tool install --force ./dist/ai_git_inbox-*.whl
python docs/evidence/cli-walkthrough/walkthrough.py <empty-dir> <out-dir> <dir-holding-ai-git-inbox>
uv run --with pillow python docs/evidence/cli-walkthrough/render.py <out-dir>
```
