#!/bin/bash
set -eu
[[ $1 == call && $3 == --params && -z ${FIXTURE_SECRET+x} ]] || exit 91
case $2:$4 in
    workspace.list:*nextToken*) echo '{"workspaces":[{"id":"allowed","status":"Active"}]}' ;;
    workspace.list:*) echo '{"workspaces":[{"id":"not-allowed","status":"Active"}],"nextToken":"next"}' ;;
    note.list:*not-allowed*) exit 92 ;;
    note.list:*nextToken*) echo '{"notes":[{"id":"working","workspaceId":"allowed","rev":3,"tags":["gemini-handoff"],"metadata":{"task":{"status":"in_progress"}}}]}' ;;
    note.list:*) echo '{"notes":[{"id":"skip","workspaceId":"allowed","tags":[]},{"id":"pick","workspaceId":"allowed","rev":2,"tags":["gemini-handoff"]}],"nextToken":"next"}' ;;
    *) exit 93 ;;
esac
