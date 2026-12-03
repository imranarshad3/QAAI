#!/usr/bin/env bash
# Push the browserless API image to Docker Hub so Render can pull it.
#   docker login -u <your-docker-hub-user>      # once, paste an access token
#   ./deploy/render.sh <your-docker-hub-user>
# Prints the image reference to paste into Render. No secrets are printed.
set -euo pipefail

USER="${1:?usage: deploy/render.sh <docker-hub-username>}"
REF="docker.io/$USER/verity-api:latest"
cd "$(dirname "$0")/.."

docker build -f Dockerfile.render -t "$REF" .
docker push "$REF"

echo
echo "Image: $REF"
echo "Render: New > Web Service > Existing image, paste the line above, plan Free,"
echo "        health check path /health, and add VERITY_API_TOKEN as an env var."
