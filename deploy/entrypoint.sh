#!/bin/sh
# api     HTTP front end (runs as the grader user, no FMSLogo)
# runner  grades queued jobs (root with a few capabilities; FMSLogo as the sandbox user)
# test    the test suite, FMSLogo sandboxed as in production
# other   run as a command
set -e
role="$1"
case "$role" in
  api)
    exec python3 -m logo_grader.service api ;;
  runner|test)
    Xvfb :99 -screen 0 1280x1024x24 -nolisten tcp >/dev/null 2>&1 &
    export DISPLAY=:99
    python3 -c "from logo_grader.service import _reset_sandbox; _reset_sandbox()"
    if [ "$role" = runner ]; then exec python3 -m logo_grader.service runner; fi
    # tests reset the sandbox once; good enough for our own test programs
    exec python3 -m pytest -q -p no:cacheprovider tests ;;
  *)
    exec "$@" ;;
esac
