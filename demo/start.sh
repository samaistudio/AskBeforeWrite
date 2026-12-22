#!/bin/sh
# Starts the demo: Odoo with an invented company on port 8369, the desk on port 8325.
# All passwords and keys are made fresh and stay in .env and .demo, which git ignores.
set -eu
cd "$(dirname "$0")/.."
umask 077
mkdir -p .demo
[ -f .env ] || echo "DEMO_DB_PASSWORD=$(openssl rand -hex 16)" > .env
[ -f .demo/desk.env ] || : > .demo/desk.env

docker compose up -d db odoo
echo "Waiting for Odoo. The first start takes about two minutes."
tries=0
until curl -fsS -o /dev/null http://127.0.0.1:8369/web/login 2>/dev/null; do
  tries=$((tries + 1)); [ "$tries" -lt 120 ] || { echo "Odoo did not start. See: docker compose logs odoo"; exit 1; }
  sleep 3
done
docker compose exec -T odoo sh -c 'odoo shell -d demo --no-http --log-level=error --db_host db --db_user odoo --db_password "$PASSWORD"' \
  < demo/setup_odoo.py 2>.demo/setup.log | sed -n 's/^RESULT //p' > .demo/odoo.json
[ -s .demo/odoo.json ] || { echo "The demo company could not be created. See .demo/setup.log"; exit 1; }
python3 - <<'PY'
import json
d = json.load(open(".demo/odoo.json"))
open(".demo/desk.env", "w").write(f"ABW_READ_KEY={d['reader_key']}\nABW_WRITE_KEY={d['writer_key']}\n")
PY
[ "${1:-}" = "--odoo-only" ] && { echo "Odoo is ready on http://127.0.0.1:8369"; exit 0; }

[ -f .demo/person_password ] || openssl rand -hex 8 > .demo/person_password
docker compose build -q desk
docker compose run --rm -T -e ABW_NEW_PASSWORD="$(cat .demo/person_password)" desk add-person "Mara Muster"
docker compose run --rm -T desk add-agent "office helper" 2>/dev/null > .demo/agent_token
docker compose up -d --force-recreate desk
echo "The desk asks Odoo what the two logins can do. This takes a few seconds."
tries=0
until curl -fsS -o /dev/null http://127.0.0.1:8325/login 2>/dev/null; do
  tries=$((tries + 1)); [ "$tries" -lt 60 ] || break
  sleep 1
done
docker compose logs desk --no-log-prefix --tail 5
echo "Approval page: http://127.0.0.1:8325, name: Mara Muster, password: see .demo/person_password"
echo "Token for the agent: see .demo/agent_token"
echo "Odoo: http://127.0.0.1:8369, login: admin, password: see admin_password in .demo/odoo.json"
