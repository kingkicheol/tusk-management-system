"""Validate bounded deployment archives without executing supplied scripts/config."""
import hashlib
import json
import re
import shutil
import tarfile
from pathlib import Path

REQUIRED = {'tms-image.tar', 'compose.yaml', '.env.example', 'platform.txt', 'install.sh', 'README.md', 'VERSION', 'CHANGELOG.md', 'SHA256SUMS'}
OPTIONAL = {'updater-agent.py', 'updater-package.py', 'install-updater.sh'}
MAX_ARCHIVE = 1024*1024*1024


class PackageError(ValueError):
    pass


def release_version(value):
    if not isinstance(value, str) or not re.fullmatch(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)', value):
        raise PackageError('올바른 배포 버전이 아닙니다.')
    return tuple(map(int, value.split('.')))


def validate_package(archive, destination, platform, current_version):
    archive, destination = Path(archive), Path(destination)
    if not 0 < archive.stat().st_size <= MAX_ARCHIVE:
        raise PackageError('배포 TAR은 1GB 이하여야 합니다.')
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    try:
        with tarfile.open(archive, 'r:') as bundle:
            members, total = {}, 0
            for entry in bundle:
                if entry.isdir() and entry.name.rstrip('/') == 'tms-deploy':
                    continue
                if not entry.isfile() or not entry.name.startswith('tms-deploy/'):
                    raise PackageError('배포 TAR에 허용하지 않는 경로나 링크가 있습니다.')
                name = entry.name[len('tms-deploy/'):]
                if name not in REQUIRED | OPTIONAL or name in members:
                    raise PackageError('배포 TAR 구성 파일이 올바르지 않습니다.')
                total += entry.size
                if entry.size < 0 or total > MAX_ARCHIVE or (name != 'tms-image.tar' and entry.size > 2*1024*1024):
                    raise PackageError('배포 TAR의 파일 크기 제한을 초과했습니다.')
                members[name] = entry
            if not REQUIRED <= members.keys():
                raise PackageError('배포 TAR의 필수 파일이 없습니다.')
            manifest = bundle.extractfile(members['SHA256SUMS']).read().decode('ascii')
            hashes = {}
            for line in manifest.splitlines():
                match = re.fullmatch(r'([0-9a-fA-F]{64})  ([A-Za-z0-9_.-]+)', line)
                if not match or match[2] in hashes:
                    raise PackageError('체크섬 목록이 올바르지 않습니다.')
                hashes[match[2]] = match[1].lower()
            if set(hashes) != set(members)-{'SHA256SUMS'}:
                raise PackageError('체크섬 목록과 배포 파일이 일치하지 않습니다.')
            for name, entry in members.items():
                target = destination / name
                digest = hashlib.sha256()
                with bundle.extractfile(entry) as src, target.open('xb') as out:
                    for chunk in iter(lambda: src.read(1024*1024), b''):
                        digest.update(chunk);out.write(chunk)
                if name in hashes and digest.hexdigest() != hashes[name]:
                    raise PackageError('파일 체크섬이 일치하지 않습니다. TAR을 다시 전송하세요.')
        version = (destination/'VERSION').read_text().strip()
        if release_version(version) <= release_version(current_version):
            raise PackageError('현재 버전보다 새로운 배포 TAR을 선택하세요.')
        if (destination/'platform.txt').read_text().strip() != platform:
            raise PackageError('서버 CPU와 배포 플랫폼이 일치하지 않습니다.')
        expected = 'tusk-management-system:' + version
        # Compose is checked as metadata only. It is never applied from the TAR.
        if expected not in (destination/'compose.yaml').read_text():
            raise PackageError('배포 버전과 이미지 태그가 일치하지 않습니다.')
        with tarfile.open(destination/'tms-image.tar', 'r:') as image:
            entries = {}
            for entry in image:
                if entry.name in entries or entry.name.startswith('/') or '..' in Path(entry.name).parts or not (entry.isfile() or entry.isdir()):
                    raise PackageError('Docker 이미지 TAR의 경로가 올바르지 않습니다.')
                entries[entry.name] = entry
            meta = entries.get('manifest.json')
            if not meta or meta.size > 1024*1024:
                raise PackageError('Docker 이미지 manifest가 없습니다.')
            images = json.load(image.extractfile(meta))
            if not isinstance(images, list) or len(images) != 1 or images[0].get('RepoTags') != [expected]:
                raise PackageError('TMS 배포 이미지 하나만 포함할 수 있습니다.')
            config = entries.get(images[0].get('Config'))
            if not config or config.size > 2*1024*1024:
                raise PackageError('Docker 이미지 구성을 확인할 수 없습니다.')
            info = json.load(image.extractfile(config))
            if info.get('os')+'/'+info.get('architecture') != platform:
                raise PackageError('Docker 이미지의 실제 플랫폼이 일치하지 않습니다.')
            # Docker save may also include an OCI index; reject extra named images.
            if 'index.json' in entries:
                if entries['index.json'].size > 1024*1024:
                    raise PackageError('Docker 이미지 인덱스가 너무 큽니다.')
                index = json.load(image.extractfile(entries['index.json']))
                for descriptor in index.get('manifests', []):
                    annotations = descriptor.get('annotations', {})
                    for key in ('io.containerd.image.name', 'org.opencontainers.image.ref.name'):
                        ref = annotations.get(key)
                        if ref and ref not in (expected, 'docker.io/library/'+expected, version):
                            raise PackageError('다른 이미지 태그를 포함한 TAR은 사용할 수 없습니다.')
        notes = (destination/'CHANGELOG.md').read_text(encoding='utf-8')
        section = re.search(r'(?ms)^## v'+re.escape(version)+r'\b.*?(?=^## v|\Z)', notes)
        return dict(version=version, image=expected, platform=platform, notes=(section[0] if section else '')[:12000])
    except Exception as exc:
        shutil.rmtree(destination)
        if isinstance(exc, PackageError):
            raise
        raise PackageError('배포 TAR 형식을 확인할 수 없습니다.') from None
