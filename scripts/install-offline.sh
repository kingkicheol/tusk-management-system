#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

fail() {
    printf 'TMS installation failed: %s\n' "$*" >&2
    exit 1
}

command -v docker >/dev/null 2>&1 || fail 'Docker Engine must already be installed on this server.'
docker info >/dev/null 2>&1 || fail 'Cannot access Docker. Start the daemon or run: sudo bash install.sh'
docker compose version >/dev/null 2>&1 || fail 'The Docker Compose plugin must already be installed.'

for file in tms-image.tar compose.yaml .env.example platform.txt VERSION CHANGELOG.md SHA256SUMS; do
    [[ -f "$file" ]] || fail "Missing package file: $file"
done
sha256sum -c SHA256SUMS || fail 'Package checksum mismatch. Transfer the archive again.'
release_version="$(tr -d '\r\n' < VERSION)"
[[ "$release_version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || fail 'Invalid release VERSION.'
image_reference="tusk-management-system:$release_version"

case "$(uname -m)" in
    x86_64) server_platform='linux/amd64' ;;
    aarch64|arm64) server_platform='linux/arm64' ;;
    *) fail 'Unsupported server architecture.' ;;
esac
package_platform="$(tr -d '\r\n' < platform.txt)"
[[ "$package_platform" == "$server_platform" ]] || fail "Package is $package_platform, server is $server_platform. Rebuild for the server platform."

# Existing settings and the named data volume survive updates.
if [[ ! -e .env ]]; then
    (umask 077; cp .env.example .env)
fi

if [[ -f updater-agent.py && -f updater-package.py && -f install-updater.sh ]]; then
    python3 - "$image_reference" <<'PY'
import pathlib, sys
p=pathlib.Path('.env')
lines=[line for line in p.read_text().splitlines() if not line.startswith('TMS_IMAGE=')]
lines.append('TMS_IMAGE='+sys.argv[1])
p.write_text('\n'.join(lines)+'\n');p.chmod(0o600)
PY
    bash ./install-updater.sh "$PWD"
fi
docker compose config --quiet

printf 'Loading TMS v%s image...\n' "$release_version"
docker image load -i tms-image.tar
image_platform="$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$image_reference")"
[[ "$image_platform" == "$server_platform" ]] || fail "Loaded image platform $image_platform does not match $server_platform."

printf 'Starting TMS v%s...\n' "$release_version"
docker compose up -d --no-build --pull never --force-recreate tms
docker compose ps tms
printf '\nTMS started. Published address: '
docker compose port tms 8000
printf 'Open http://SERVER_IP:PUBLISHED_PORT in your browser.\n'
printf 'Logs: sudo docker compose logs --tail=100 tms\n'
