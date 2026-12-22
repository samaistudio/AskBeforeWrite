#!/bin/sh
# Runs all tests side by side. The groups use different records in Odoo, so they do not disturb each other.
# Needs: demo/start.sh --odoo-only, and port 8325 free (docker compose stop desk).
cd "$(dirname "$0")/.."
python=${PYTHON:-python3}
out=$(mktemp -d)
for group in offline refusals desk rights pages; do
  [ -f "tests/test_$group.py" ] || continue
  ( "$python" -m pytest -q -p no:cacheprovider "tests/test_$group.py" > "$out/$group" 2>&1; echo $? > "$out/$group.code" ) &
done
wait
failed=0
for code in "$out"/*.code; do
  [ "$(cat "$code")" = 0 ] || { failed=1; cat "${code%.code}"; }
done
tail -qn 1 "$out"/offline "$out"/refusals "$out"/desk "$out"/rights "$out"/pages 2>/dev/null
rm -r "$out"
exit $failed
