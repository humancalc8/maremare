#!/usr/bin/env bash
# Update the POS on the VPS to the newest code.
# Run as the winespos user:   sudo -u winespos bash /opt/winespos/app/deploy/vps/update.sh
# It makes a backup first, stops at the first error, and finishes by telling you to restart the service.
set -euo pipefail
APP=/opt/winespos/app
VENV=/opt/winespos/venv
cd "$APP"

echo "1/5  Backup before updating"
"$VENV/bin/python" manage.py backup_db

echo "2/5  Fetch the new code"
git pull --ff-only

echo "3/5  Update Python packages (server list: without the Windows-only PySide6 screens)"
REQ="$(mktemp)"
grep -v -i -E '^(pyside6|shiboken6)' requirements.txt > "$REQ"
"$VENV/bin/pip" install -q -r "$REQ"
rm -f "$REQ"

echo "4/5  Update the database tables and the screens' files"
"$VENV/bin/python" manage.py migrate --noinput
"$VENV/bin/python" manage.py collectstatic --noinput | tail -1

echo "5/5  Health check"
"$VENV/bin/python" manage.py selfcheck

echo
echo "Done. Now restart the service to start using the new code:"
echo "    sudo systemctl restart winespos"
