"""Exercise offline packaging and installation without touching a Docker daemon."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
VERSION = (ROOT / 'VERSION').read_text(encoding='utf8').strip()
POWERSHELL = shutil.which('pwsh') or shutil.which('powershell')
BASH = (str(Path('C:/Program Files/Git/bin/bash.exe')) if os.name == 'nt'
        and Path('C:/Program Files/Git/bin/bash.exe').exists() else shutil.which('bash'))


class OfflinePackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    @unittest.skipUnless(POWERSHELL and shutil.which('tar'), 'PowerShell and tar required')
    def test_export_creates_one_archive_with_verified_files_and_no_old_secrets(self):
        result = self.export()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        archive = self.root / f'offline-package/tms-v{VERSION}-linux-amd64.tar'
        self.assertTrue(archive.is_file())
        with tarfile.open(archive) as package:
            names = package.getnames()
            expected = {'tms-image.tar', 'compose.yaml', '.env.example', 'platform.txt', 'install.sh', 'SHA256SUMS', 'README.md', 'VERSION', 'CHANGELOG.md', 'updater-agent.py', 'updater-package.py', 'install-updater.sh'}
            self.assertEqual(set(names), {'tms-deploy/' + name for name in expected})
            manifest = package.extractfile('tms-deploy/SHA256SUMS').read().decode()
            for line in manifest.splitlines():
                digest, filename = line.split('  ', 1)
                self.assertEqual(hashlib.sha256(package.extractfile('tms-deploy/' + filename).read()).hexdigest(), digest)
            install = package.extractfile('tms-deploy/install.sh').read()
            self.assertTrue(install.startswith(b'#!/usr/bin/env bash\n'))
            self.assertNotIn(b'\r', install)
            self.assertEqual(package.extractfile('tms-deploy/platform.txt').read(), b'linux/amd64\n')
            self.assertEqual(package.extractfile('tms-deploy/VERSION').read().decode().strip(), VERSION)
            self.assertIn('tusk-management-system:' + VERSION, package.extractfile('tms-deploy/compose.yaml').read().decode())
            self.assertNotIn(':latest', package.extractfile('tms-deploy/compose.yaml').read().decode())
            self.assertEqual(package.extractfile('tms-deploy/CHANGELOG.md').read().decode(), (ROOT/'CHANGELOG.md').read_text(encoding='utf8').replace('\r\n','\n'))

    @unittest.skipUnless(POWERSHELL and shutil.which('tar'), 'PowerShell and tar required')
    def test_build_failure_does_not_produce_deployment_archive(self):
        result = self.export(fail=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / f'offline-package/tms-v{VERSION}-linux-amd64.tar').exists())

    @unittest.skipUnless(POWERSHELL and shutil.which('tar'), 'PowerShell and tar required')
    def test_invalid_version_does_not_produce_archive(self):
        result = self.export(version='invalid')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('VERSION must contain', result.stdout + result.stderr)
        self.assertFalse(list((self.root / 'offline-package').glob('*.tar')))

    def export(self, fail=False, version=None):
        (self.root / 'scripts').mkdir()
        (self.root / 'updater').mkdir()
        for relative in ['scripts/Export-Offline.ps1', 'scripts/install-offline.sh', 'scripts/install-updater.sh', 'updater/agent.py', 'updater/package.py', 'compose.offline.yaml', '.env.example', 'OFFLINE.md', 'VERSION', 'CHANGELOG.md']:
            shutil.copyfile(ROOT / relative, self.root / relative)
        if version is not None:
            (self.root / 'VERSION').write_text(version, encoding='utf8')
        # Simulate a checkout using Windows line endings.
        installer = self.root / 'scripts/install-offline.sh'
        installer.write_bytes(installer.read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n'))
        stage = self.root / 'offline-package/tms-deploy'
        stage.mkdir(parents=True)
        (stage / '.env').write_text('OLD_SECRET_DO_NOT_ARCHIVE=1')
        (stage / 'unrelated-file.txt').write_text('old staging file')
        harness = self.root / 'harness.ps1'
        harness.write_text('''param([string]$ProjectRoot)
$ErrorActionPreference = 'Stop'
function docker {
    $global:LASTEXITCODE = 0
    if ($args[0] -eq 'info') { return 'linux' }
    if ($args[0] -eq 'build' -and $env:TMS_TEST_FAIL_BUILD -eq '1') { $global:LASTEXITCODE = 1; return }
    if ($args[0] -eq 'image' -and $args[1] -eq 'inspect') { return 'linux/amd64' }
    if ($args[0] -eq 'image' -and $args[1] -eq 'save') {
        [System.IO.File]::WriteAllBytes($args[3], [System.Text.Encoding]::ASCII.GetBytes('synthetic image for packaging test'))
    }
}
& (Join-Path $ProjectRoot 'scripts/Export-Offline.ps1') -Platform linux/amd64
''', encoding='utf8')
        env = os.environ | {'TMS_TEST_FAIL_BUILD': '1' if fail else '0'}
        return subprocess.run([POWERSHELL, '-NoProfile', '-File', str(harness), '-ProjectRoot', str(self.root)],
                              capture_output=True, text=True, env=env, timeout=40)

    def installer_fixture(self, platform='linux/amd64'):
        shutil.copyfile(ROOT / 'scripts/install-offline.sh', self.root / 'install.sh')
        for name, content in {'tms-image.tar': b'test image', 'compose.yaml': b'services: {}\n',
                              '.env.example': b'TMS_PORT=8080\n', 'platform.txt': (platform + '\n').encode(),
                              'VERSION': (VERSION + '\n').encode(), 'CHANGELOG.md': ('# v' + VERSION + '\n').encode()}.items():
            (self.root / name).write_bytes(content)
        manifest = ''.join(hashlib.sha256((self.root / name).read_bytes()).hexdigest() + '  ' + name + '\n'
                           for name in ['tms-image.tar', 'compose.yaml', '.env.example', 'platform.txt', 'install.sh', 'VERSION', 'CHANGELOG.md'])
        (self.root / 'SHA256SUMS').write_bytes(manifest.encode())
        bin_dir = self.root / 'bin'
        bin_dir.mkdir()
        docker = bin_dir / 'docker'
        docker.write_bytes(b'''#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$TMS_TEST_DOCKER_LOG"
case "$*" in
    'image inspect '*) printf 'linux/amd64\\n' ;;
    'compose port '*) printf '0.0.0.0:8080\\n' ;;
esac
exit 0
''')
        docker.chmod(0o755)
        uname = bin_dir / 'uname'
        uname.write_bytes(b'#!/usr/bin/env bash\nprintf "x86_64\\n"\n')
        uname.chmod(0o755)
        return bin_dir

    def install(self, bin_dir):
        env = os.environ | {'TMS_TEST_DOCKER_LOG': (self.root / 'docker.log').as_posix()}
        # MSYS converts the inherited Windows PATH; prepend the POSIX mock directory inside bash.
        command = 'export PATH="$(cd "$1" && pwd):$PATH"; cd "$2"; bash install.sh'
        result = subprocess.run([BASH, '-c', command, 'test', bin_dir.as_posix(), self.root.as_posix()],
                                capture_output=True, text=True, env=env, timeout=25)
        log = (self.root / 'docker.log').read_text() if (self.root / 'docker.log').exists() else ''
        return result, log

    @unittest.skipUnless(BASH, 'bash required')
    def test_installer_loads_and_starts_offline_preserving_settings(self):
        bin_dir = self.installer_fixture()
        (self.root / '.env').write_bytes(b'TMS_PORT=9001\nEXISTING_SETTING=yes\n')
        result, log = self.install(bin_dir)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.root / '.env').read_bytes(), b'TMS_PORT=9001\nEXISTING_SETTING=yes\n')
        self.assertIn('image load -i tms-image.tar', log)
        self.assertIn('tusk-management-system:' + VERSION, log)
        self.assertIn('compose up -d --no-build --pull never --force-recreate tms', log)
        self.assertNotIn('compose down', log)

    @unittest.skipUnless(BASH, 'bash required')
    def test_installer_creates_default_settings_on_first_install(self):
        result, _ = self.install(self.installer_fixture())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.root / '.env').read_bytes(), b'TMS_PORT=8080\n')

    @unittest.skipUnless(BASH, 'bash required')
    def test_corrupt_package_is_rejected_before_loading(self):
        bin_dir = self.installer_fixture()
        (self.root / 'tms-image.tar').write_bytes(b'corrupted')
        result, log = self.install(bin_dir)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('checksum mismatch', result.stderr)
        self.assertNotIn('image load', log)

    @unittest.skipUnless(BASH, 'bash required')
    def test_wrong_architecture_is_rejected_before_loading(self):
        result, log = self.install(self.installer_fixture(platform='linux/arm64'))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('server is linux/amd64', result.stderr)
        self.assertNotIn('image load', log)
