#!/bin/sh
# Copy the working tree (tracked files + deploy files + the FMSLogo subset) to the grader droplet.
# Usage: deploy/upload.sh user@host [dir]   (default dir /opt/logo-grader/src)
set -e
host="$1"; dir="${2:-/opt/logo-grader/src}"; key="${SSH_KEY:-$HOME/.ssh/logo_evaluator}"
cd "$(dirname "$0")/.."
list=$(mktemp); tgz=$(mktemp)
{ git ls-files; git ls-files --others --exclude-standard; \
  for f in fmslogo.exe fmslogo.scr startup.logoscript turtle.bmp LICENSE.TXT Logolib; do echo "third_party/fmslogo-8.5.0/$f"; done; } \
  | grep -v "^deploy/.env$" | sort -u > "$list"
tar --force-local -czf "$tgz" -T "$list"
scp -q -i "$key" -o LogLevel=ERROR "$tgz" "$host:/tmp/logo-grader-src.tgz"
ssh -i "$key" -o LogLevel=ERROR "$host" "mkdir -p '$dir' && cd '$dir' && find . -mindepth 1 -maxdepth 1 ! -name deploy -exec rm -rf {} + && find deploy -mindepth 1 ! -name .env -exec rm -rf {} + 2>/dev/null; tar -xzf /tmp/logo-grader-src.tgz && rm /tmp/logo-grader-src.tgz && find . -name '*.sh' -exec sed -i 's/\r\$//' {} +"
rm -f "$list" "$tgz"
echo "uploaded to $host:$dir"
