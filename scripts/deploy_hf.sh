#!/usr/bin/env bash
# Push this repo to a Hugging Face Docker Space.
#   HF_USER=<you> HF_SPACE=dellivery-ndr HF_TOKEN=<write token> ./scripts/deploy_hf.sh
# Set the Space's secrets (DATABASE_URL, TMS_API_KEY, PUBLIC_URL, OPS_PASSWORD, SESSION_SECRET ...)
# in the Space settings first; see .env.example.
set -euo pipefail
: "${HF_USER:?set HF_USER}" "${HF_SPACE:?set HF_SPACE}" "${HF_TOKEN:?set HF_TOKEN}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
cd "$TMP"
git clone -q "https://user:${HF_TOKEN}@huggingface.co/spaces/${HF_USER}/${HF_SPACE}" space
cd space
find . -mindepth 1 -maxdepth 1 ! -name .git -exec rm -rf {} +
cp -r "$ROOT"/{app,config,data,scripts,docs,Dockerfile,requirements.txt,.dockerignore} .
cp "$ROOT/deploy/hf/README.md" README.md
git add -A
git -c user.name="deploy" -c user.email="deploy@localhost" commit -qm "deploy $(cd "$ROOT" && git rev-parse --short HEAD 2>/dev/null || date +%s)" || echo "nothing to deploy"
git push -q origin HEAD:main
echo "Pushed. Build logs: https://huggingface.co/spaces/${HF_USER}/${HF_SPACE}?logs=build"
echo "App URL:          https://${HF_USER}-${HF_SPACE}.hf.space"
