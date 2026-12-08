#!/bin/bash
set -eu
[[ $1 == call && $3 == --params && -z ${FIXTURE_SECRET+x} && -z ${INTENTD_BIN+x} ]] || exit 91
[[ ${INTENTD_DATA_DIR:-} == "$HOME/data & fixture" ]] || exit 92
printf "%s %s\n" "$2" "$4" >> "$HOME/rpc.log"
case $2:$4 in
    workspace.list:*nextToken*) echo '{"workspaces":[{"id":"allowed","status":"Active","worktreePath":" /example/checkout ","repositoryPath":"/example/repo"}]}' ;;
    workspace.list:*) echo '{"workspaces":[{"id":"not-allowed","status":"Active","worktreePath":" ","repositoryPath":" /example/plain folder "},{"id":"archived","archived":true},{"id":"retired","status":"Retired"}],"nextToken":"next"}' ;;
    note.list:*not-allowed*) echo '{"notes":[{"id":"other","workspaceId":"not-allowed","rev":1,"tags":["gemini-handoff"]}]}' ;;
    note.list:*archived*|note.list:*retired*) exit 93 ;;
    note.list:*nextToken*) echo '{"notes":[{"id":"working","workspaceId":"allowed","rev":3,"tags":["gemini-handoff"],"metadata":{"task":{"status":" in_progress "}}}]}' ;;
    note.list:*) echo '{"notes":[{"id":"skip","workspaceId":"allowed","tags":[]},{"id":"SPEC","workspaceId":"allowed","rev":7,"tags":["gemini-handoff"]},{"id":"pick","workspaceId":"allowed","rev":2,"tags":["gemini-handoff"]}],"nextToken":"next"}' ;;
    *) exit 94 ;;
esac
