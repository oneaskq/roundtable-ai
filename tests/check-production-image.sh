#!/usr/bin/env bash
set -euo pipefail

repo=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
context=$(mktemp -d)
image="roundtable-image-test:${context##*/}"
cleanup() {
    docker image rm "$image" >/dev/null 2>&1 || true
    rm -rf -- "$context"
}
trap cleanup EXIT

git -C "$repo" archive HEAD | tar -x -C "$context"
mkdir -p "$context/backups"
printf '%s\n' 'synthetic image regression fixture' > "$context/backups/ci.dump"
docker build --tag "$image" "$context"
docker run --rm --network none --entrypoint sh "$image" -ec '
    test ! -e /app/backups/ci.dump
    cd /app
    for file in manage.py accounts/models.py config/production_settings.py \
        delivery/models.py operations/production.py workspace/models.py \
        static/app.js static/examples/internship.html templates/app.html \
        static/mode-picker.js static/favicon.svg static/icons/deepseek.png \
        static/icons/kimi.svg static/icons/qwen.png; do
        test -s "$file" || { echo "Missing runtime file: $file" >&2; exit 1; }
    done
    test -x deployment/entrypoint.sh
'
echo 'Production image excludes the synthetic backup and contains the runtime files.'
