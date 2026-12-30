#!/usr/bin/env bash
set -euo pipefail

[[ "$(id -u)" == 0 ]] || { printf 'Run this installer with sudo.\n' >&2; exit 1; }
command -v python3 >/dev/null
command -v systemctl >/dev/null
deploy_dir="$(cd -- "${1:-.}" && pwd -P)"
[[ -f "$deploy_dir/updater-agent.py" && -f "$deploy_dir/updater-package.py" && -f "$deploy_dir/compose.yaml" ]] || { printf 'Updater package files are missing.\n' >&2; exit 1; }

install -d -m 0755 /opt/tms-updater
install -d -m 0700 /etc/tms-updater /var/lib/tms-updater
install -d -m 0750 -g 10001 /run/tms-updater
python3 - "$deploy_dir" <<'PY'
import json, pathlib, secrets
import sys
root=pathlib.Path('/etc/tms-updater')
key=root/'admin.key'
if not key.exists():
    key.write_text(secrets.token_urlsafe(32)+'\n');key.chmod(0o600)
state=pathlib.Path('/var/lib/tms-updater/state.json')
if state.exists() and json.loads(state.read_text()).get('phase') in {'loading','stopping','backup','switching','checking','rolling_back'}:
    raise SystemExit('An update is active. Wait for it to finish before installing manually.')
(root/'config.json').write_text(json.dumps(dict(deployDir=sys.argv[1],stateDir='/var/lib/tms-updater',keyFile=str(key))))
env=pathlib.Path(sys.argv[1])/'.env'
content=env.read_text()
lines=[line for line in content.splitlines() if not line.startswith('TMS_UPDATER_SOCKET_DIR=')]
lines.append('TMS_UPDATER_SOCKET_DIR=/run/tms-updater')
env.write_text('\n'.join(lines)+'\n');env.chmod(0o600)
PY
install -m 0644 "$deploy_dir/updater-agent.py" /opt/tms-updater/agent.py
install -m 0644 "$deploy_dir/updater-package.py" /opt/tms-updater/package.py
cat > /etc/systemd/system/tms-updater.service <<'UNIT'
[Unit]
Description=TMS offline web updater
After=docker.service
Requires=docker.service

[Service]
Type=simple
ExecStart=/usr/bin/python3 /opt/tms-updater/agent.py --config /etc/tms-updater/config.json
Restart=on-failure
RestartSec=3
UMask=0077
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable tms-updater.service
systemctl restart tms-updater.service
printf 'Web updater installed. Configure TMS_UPDATE_ADMIN_USERNAME and TMS_UPDATE_ADMIN_PASSWORD in the deployment .env for browser login.\n'
