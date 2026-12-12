#!/usr/bin/env bash
# Drives the real `ai-git-inbox` CLI through every verb the CLI-gap change touches, in a
# throwaway pair of clones of a local bare remote, and prints each command, its output and its
# exit code. Run from the repository root: docs/evidence/cli-gaps/drive.sh <ai-git-inbox binary>
# Paths under the scratch directory print as $TMP, the binary's environment as $VENV and the
# repository root as $REPO.
set -uo pipefail

BIN=$(realpath "${1:?usage: drive.sh <ai-git-inbox binary>}")
REPO=$(pwd)
VENV=$(dirname "$(dirname "$BIN")")
TMP=$(mktemp -d)
export GIT_AUTHOR_NAME="Example Tester" GIT_AUTHOR_EMAIL=tester@example.com
export GIT_COMMITTER_NAME="Example Tester" GIT_COMMITTER_EMAIL=tester@example.com
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
export PYTHONPATH="$REPO/tests"
export AI_GIT_INBOX_MACHINES=example-host-a,example-host-b

git init -q --bare -b main "$TMP/remote.git"
git init -q -b main "$TMP/seed"
echo seed >"$TMP/seed/README.md"
git -C "$TMP/seed" add README.md
git -C "$TMP/seed" commit -q -m seed
git -C "$TMP/seed" push -q "$TMP/remote.git" main
git clone -q "$TMP/remote.git" "$TMP/a"
git clone -q "$TMP/remote.git" "$TMP/b"
for clone in a b; do
    printf '[adapters]\nactions = "example_adapters:actions"\nevidence = "example_adapters:evidence"\n' \
        >"$TMP/$clone/ai-git-inbox.toml"
done
printf 'FROM: example-alpha@example-host-a\nTO: example-beta@example-host-b\nSENT: 2026-12-12T1600Z\nRE: hi\nID: x1\n\nbody\n' \
    >"$TMP/a/msg.md"

scrub() { sed -e "s#$TMP#\$TMP#g" -e "s#$VENV#\$VENV#g" -e "s#$REPO#\$REPO#g" -e "s#$HOME#\$HOME#g"; }

# run <label> <clone> <session> <dialect> <cli args...>
run() {
    local label=$1 clone=$2 session=$3 dialect=$4
    shift 4
    printf '\n### %s\n$ (cd %s; AI_GIT_INBOX_SESSION=%s%s) ai-git-inbox %s\n' "$label" "$clone" \
        "$session" "${dialect:+ AI_GIT_INBOX_CLI_DIALECT=$dialect}" "$*" | scrub
    (
        cd "$TMP/$clone" || exit 99
        export AI_GIT_INBOX_HOST="example-host-${clone}" AI_GIT_INBOX_SESSION="$session"
        export AI_GIT_INBOX_STATE_DIR="$TMP/state-$clone"
        [[ -n "$dialect" ]] && export AI_GIT_INBOX_CLI_DIALECT="$dialect"
        "$BIN" "$@" 2>&1
        echo "[exit $?]"
    ) | scrub
}

for dialect in "" git-inbox; do
    printf '\n## dialect: %s\n' "${dialect:-default}"
    run "1. bad address, json" a example-alpha "$dialect" send --to 'bad@@x' --re s --body b --json
    run "1. bad address, text" a example-alpha "$dialect" send --to 'bad@@x' --re s --body b
    run "2. take of an unknown id" a example-alpha "$dialect" take nope --json
    run "2. confirm of an unknown id, text" a example-alpha "$dialect" confirm nope
    run "3. unreadable --body-file" a example-alpha "$dialect" send --to example-beta@example-host-b \
        --re s --body-file "$TMP/absent.md" --json
    run "5. parse with no input" a example-alpha "$dialect" parse
    run "6. parse one file, json" a example-alpha "$dialect" parse msg.md --json
    run "6. parse one file, text" a example-alpha "$dialect" parse msg.md
    run "7. match, json" a example-alpha "$dialect" match --to 'b@example-host-b,*@example-host-b' \
        --machine example-host-b --live b,c --json
    run "7. match, text" a example-alpha "$dialect" match --to 'b@example-host-b,*@example-host-b' \
        --machine example-host-b --live b,c
    run "8. status of an unknown id, json" a example-alpha "$dialect" status nope --json
    run "8. status of an unknown id, text" a example-alpha "$dialect" status nope
    run "9. whoami" a example-alpha "$dialect" whoami
    run "9. whoami, no session" a "" "$dialect" whoami --json
    run "9. help" a example-alpha "$dialect" --help
done

printf '\n## broadcast budget (broadcast_reasons = gate,incident; 1 per window)\n'
export AI_GIT_INBOX_BROADCAST_REASONS=gate,incident AI_GIT_INBOX_BROADCAST_MAX_PER_WINDOW=1
run "4. wildcard send, no reason" a example-alpha "" send --to '*@example-host-b' --re s --body b --json
run "4. wildcard send, unknown reason" a example-alpha "" send --to '*@example-host-b' --re s --body b \
    --broadcast-reason whim --json
run "4. wildcard send, reason gate" a example-alpha "" send --to '*@example-host-b' --re s --body b \
    --broadcast-reason gate --json
run "4. second wildcard send in the window" a example-alpha "" send --to '*@example-host-b' --re s \
    --body b --broadcast-reason gate --json
unset AI_GIT_INBOX_BROADCAST_REASONS AI_GIT_INBOX_BROADCAST_MAX_PER_WINDOW
run "4. wildcard send, no reason, no reasons configured" a example-alpha "" send --to '*@example-host-b' \
    --re s --body b --dry-run --json

printf '\n## lifecycle with two actions\n'
out=$(cd "$TMP/a" && AI_GIT_INBOX_HOST=example-host-a AI_GIT_INBOX_SESSION=example-alpha \
    AI_GIT_INBOX_STATE_DIR="$TMP/state-a" "$BIN" send --to example-beta@example-host-b --re work \
    --body "two tasks" --action task-1@example-repo --action task-2@example-repo \
    --published-head 0123456789abcdefghijklmnopqrstuv --json)
id=$(printf '%s' "$out" | python3 -c 'import json,sys
try: print(json.loads(sys.stdin.read())["id"])
except ValueError: print("(the send failed)")')
printf 'sent %s\n' "$id" | scrub
run "9. mark-read" b example-beta "" mark-read "$id"
run "9. take --action of an action the message lacks" b example-beta "" take "$id" --action other@x
run "9. take --action task-1 --keep-status" b example-beta "" take "$id" --action task-1@example-repo \
    --keep-status --json
run "8. status, found, json" a example-alpha git-inbox status "$id" --json
run "8. status, found, text" a example-alpha git-inbox status "$id"
run "6. parse --source --to-slug" a example-alpha "" parse --source ai-git-inbox --to-slug example-beta
run "6. parse --source main (main carries no messages)" a example-alpha "" parse --source main

out=$(cd "$TMP/a" && AI_GIT_INBOX_HOST=example-host-a AI_GIT_INBOX_SESSION=example-alpha \
    AI_GIT_INBOX_STATE_DIR="$TMP/state-a" "$BIN" send --to example-beta@example-host-b --re done \
    --body "already done" --action task-3@example-repo --json)
id2=$(printf '%s' "$out" | python3 -c 'import json,sys
try: print(json.loads(sys.stdin.read())["id"])
except ValueError: print("(the send failed)")')
printf 'sent %s\n' "$id2" | scrub
run "9. settle before read" b example-beta "" settle "$id2"
run "9. read" b example-beta "" read "$id2"
run "9. settle --left-unassigned with a blank reason" b example-beta "" settle "$id2" --left-unassigned " "
run "9. settle" b example-beta "" settle "$id2" --json
run "9. status after settle" a example-alpha "" status "$id2"

rm -r "$TMP"
