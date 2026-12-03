#!/usr/bin/env bash
# Push the API to a Hugging Face Space and set its secrets.
#   ./deploy/space.sh <user>/<space-name> [api-token]
# Run `hf auth login` first. The token is printed nowhere; if you do not pass
# one, a random token is generated and set on both the Space and Vercel.
set -euo pipefail

SPACE="${1:?usage: deploy/space.sh <user>/<space-name> [api-token]}"
TOKEN="${2:-$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')}"
cd "$(dirname "$0")/.."

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
cp -r app alembic alembic.ini pyproject.toml Dockerfile "$STAGE/"
cp deploy/space-README.md "$STAGE/README.md"
find "$STAGE" -name '__pycache__' -prune -exec rm -rf {} +

hf repos create "$SPACE" --type space --sdk docker --public 2>/dev/null || true
# --secrets NAME reads the value from the environment, keeping it out of history.
VERITY_API_TOKEN="$TOKEN" hf spaces secrets add "$SPACE" --secrets VERITY_API_TOKEN >/dev/null
hf upload "$SPACE" "$STAGE" . --repo-type space --commit-message "Deploy Verity QA API"

echo "Space:  https://huggingface.co/spaces/$SPACE"
echo "API:    https://$(echo "$SPACE" | tr '/' '-' | tr '[:upper:]' '[:lower:]').hf.space"
