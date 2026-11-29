#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
WEB_ROOT="/var/www/sitecheck-copilot"

echo "==> Building backoffice-frontend (VITE_API_MODE=live)..."
(cd "${REPO_ROOT}/backoffice-frontend" && VITE_API_MODE=live npx vite build)

echo "==> Building clientchat-frontend (VITE_API_MODE=live)..."
(cd "${REPO_ROOT}/clientchat-frontend" && VITE_API_MODE=live npx vite build)

echo "==> Syncing builds to ${WEB_ROOT}..."
sudo mkdir -p "${WEB_ROOT}/backoffice" "${WEB_ROOT}/clientchat"
sudo rsync -a --delete "${REPO_ROOT}/backoffice-frontend/dist/" "${WEB_ROOT}/backoffice/"
sudo rsync -a --delete "${REPO_ROOT}/clientchat-frontend/dist/" "${WEB_ROOT}/clientchat/"
sudo chown -R berlin:www-data "${WEB_ROOT}"
sudo chmod -R a+rX "${WEB_ROOT}"

echo "==> Done! Frontends deployed to ${WEB_ROOT}."
