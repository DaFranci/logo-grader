#!/bin/sh
# Deploy the grader from GitHub on the server (as root):
#   /opt/logo-grader/src/deploy/deploy.sh [branch]         (default: main)
# Uses the read-only deploy key (ssh host alias github-logo-grader in /root/.ssh/config).
# Not in git and kept: deploy/.env (token) and third_party/fmslogo-8.5.0 (FMSLogo).
set -e
branch="${1:-main}"
cd /opt/logo-grader/src
test -f third_party/fmslogo-8.5.0/fmslogo.exe || { echo "FMSLogo missing in third_party/"; exit 1; }
git fetch --prune origin
git checkout -q --force -B "$branch" "origin/$branch"
cd deploy
docker network inspect logo-grading >/dev/null 2>&1 || docker network create logo-grading
docker compose up -d --build
# cached references were built by the previous version: rebuild them with this one
docker run --rm -v logo-grader_cache:/cache alpine sh -c 'rm -rf /cache/* /cache/.new-*'
docker builder prune -af >/dev/null
docker image prune -f >/dev/null
echo "grader: deployed $(git rev-parse --short HEAD) from $branch"
