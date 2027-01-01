#!/usr/bin/env bash
# Forced SSH command for repeat releases only. The operator stages the reviewed
# source and digest locally. CI cannot alter the approved image or run a shell.
set -euo pipefail
cd /opt/twerz
[[ -f /etc/twerz/approved-commit ]]
commit=$(cat /etc/twerz/approved-commit)
[[ "$commit" =~ ^[0-9a-f]{40}$ ]]
[[ "$(git rev-parse HEAD)" == "$commit" ]]
git diff --quiet HEAD -- infra/production
image=$(sed -n 's/^CORE_IMAGE=//p' /etc/twerz/release.env)
[[ "$image" =~ ^ghcr.io/[a-z0-9._/-]+@sha256:[0-9a-f]{64}$ ]]
[[ "${SSH_ORIGINAL_COMMAND:-}" == "release $commit $image" ]]
mv -T /etc/twerz/approved-commit "/etc/twerz/consumed-$commit-$$"
exec bash infra/production/release.sh
