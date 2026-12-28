# TAR 하나로 오프라인 배포

GitHub Actions 또는 인터넷이 되는 Docker PC에서 `tms-deploy-linux-amd64.tar` 하나를 만듭니다. 서버로 이 파일만 옮겨 압축을 풀고 `install.sh`를 실행하면 됩니다. 서버에는 Docker Engine과 Docker Compose 플러그인이 설치되어 있어야 합니다. 현재 서버에는 이미 다른 컨테이너가 실행 중이므로 기존 Docker를 사용합니다.

## 내 PC에 Docker 설치 없이 만들기: GitHub Actions

`.github/workflows/offline-package.yml`과 이 배포 스크립트들을 저장소에 올리면 GitHub의 Ubuntu 러너에서 빌드할 수 있습니다. 내 PC의 Docker·WSL 설치는 필요하지 않습니다. 워크플로는 수동 실행만 허용하며 push 때마다 자동 빌드하지 않습니다.

1. GitHub 저장소의 **Actions** 탭을 엽니다.
2. **Build offline deployment TAR**를 선택합니다.
3. **Run workflow**에서 `main` 브랜치로 실행합니다.
4. 완료된 실행 화면의 **Artifacts**에서 `tms-deploy-linux-amd64.tar`를 다운로드합니다.
5. 아래 3번부터 따라 서버로 파일을 옮기고 설치합니다.

단일 TAR을 그대로 업로드하도록 구성하여 ZIP 안에서 다시 꺼내는 절차가 필요하지 않습니다. 빌드 결과는 7일 보관하며 필요하면 다시 실행해 생성합니다. GitHub Actions가 저장소에서 허용되어 있어야 하며, 비공개 저장소는 계정의 Actions 사용량·요금 설정도 확인하세요. 회사 소스의 클라우드 빌드가 허용되는 환경에서 사용합니다.

워크플로는 서버와 같은 `linux/amd64` 이미지를 빌드하고, TAR 내부 체크섬·설치 스크립트를 검사한 뒤 임시 컨테이너로 TMS 첫 화면 응답까지 검증합니다. Lothar 주소나 인증 토큰을 전달하지 않으며 서버 배포·로봇 명령 실행은 수행하지 않습니다.

참고: [GitHub 호스팅 러너](https://docs.github.com/en/actions/reference/runners/github-hosted-runners), [단일 파일 다운로드를 지원하는 upload-artifact](https://github.com/actions/upload-artifact#upload-an-individual-file-unzipped).

## 1. 서버 플랫폼 확인

```bash
uname -m
sudo docker compose version
mkdir -p ~/apps
```

확인된 서버는 `x86_64`이므로 빌드 플랫폼은 `linux/amd64`입니다. ARM 서버(`aarch64`)이면 `linux/arm64`로 빌드합니다.

## 2. 인터넷이 되는 PC에서 배포 TAR 만들기

Linux 컨테이너 모드로 Docker Desktop을 실행하고 프로젝트 폴더의 PowerShell에서 실행합니다.

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\Export-Offline.ps1 -Platform linux/amd64
```

스크립트가 이미지 빌드, 플랫폼 확인, 이미지 내보내기, 설정·설치 스크립트 복사, SHA256 체크섬 생성, 최종 TAR 포장을 수행합니다. Windows의 Git 설정과 관계없이 설치 스크립트는 Linux용 LF 줄바꿈으로 묶습니다. 실행 정책 우회는 해당 PowerShell 프로세스에만 적용됩니다.

완료 결과는 아래 파일 하나입니다.

```text
offline-package/tms-deploy-linux-amd64.tar
```

압축 안의 구성:

```text
tms-deploy/
  tms-image.tar
  compose.yaml
  .env.example
  platform.txt
  install.sh
  SHA256SUMS
  README.md
```

Python·패키지·TMS 코드는 `tms-image.tar` 안에 모두 포함됩니다. 개인 `.env`와 `instance`의 설정·지도·작업 기록은 기본 패키지에 포함하지 않습니다. 생성된 이미지와 TAR은 Git에서 제외합니다. PC에서 직접 빌드하는 경우 Docker가 실행되어 있어야 하며, GitHub Actions로 빌드할 때는 내 PC에 Docker가 필요하지 않습니다.

## 3. TAR 하나를 서버로 옮기기

USB나 SFTP로 TAR을 Ubuntu의 `/home/tusk/apps/`에 복사합니다. PC에서 서버로 SSH 연결이 된다면 PowerShell에서 아래처럼 전송할 수도 있습니다. `서버IP`는 실제 주소로 바꾸세요.

```powershell
scp .\offline-package\tms-deploy-linux-amd64.tar tusk@서버IP:/home/tusk/apps/
```

서버에 인터넷이 없어도 PC와 서버 사이의 사내망 연결은 사용할 수 있습니다.

## 4. Ubuntu에서 설치·실행

```bash
cd ~/apps
tar -xf tms-deploy-linux-amd64.tar
cd tms-deploy
sudo bash install.sh
```

`install.sh`는 다음 순서로 실행합니다.

1. 기존 Docker Engine과 Compose 접근 확인
2. 패키지 파일의 SHA256과 서버 CPU 확인
3. `.env`가 없을 때만 기본 설정 생성
4. 로컬 TAR에서 TMS 이미지 불러오기
5. 인터넷 다운로드·이미지 빌드 없이 TMS 컨테이너 실행

기본 접속 주소는 `http://서버IP:8080`입니다. 설치 완료는 컨테이너 시작 기준이며 실제 응답은 아래 명령과 브라우저에서 확인하세요.

```bash
sudo docker compose ps
sudo docker compose logs --tail=100 tms
```

8080이 사용 중이면 `sudo nano .env`에서 `TMS_PORT=8081` 등으로 수정하고 `sudo bash install.sh`를 다시 실행합니다. 기존 `.env`는 덮어쓰지 않습니다. 이 패키지는 TMS 프로젝트만 실행하며 다른 프로젝트의 컨테이너를 중지하거나 Docker 서비스를 재시작하지 않습니다.

## 5. 설정과 데이터 이전

접속 후 톱니바퀴에서 Lothar LAN IP를 설정하고 지도 ZIP을 올립니다. 서버는 인터넷 대신 사내망으로 Lothar의 7777 포트에 연결합니다. 같은 서버의 Lothar라면 Ubuntu 서버의 LAN IP 또는 `host.docker.internal`을 사용할 수 있습니다. TMS 컨테이너에서 `127.0.0.1`은 TMS 자신입니다.

기존 PC 데이터를 처음 이전할 때는 기존 TMS를 중지한 상태에서 `instance` 폴더를 Ubuntu의 `~/apps/tms-deploy/instance`로 복사하고 아래처럼 적용합니다. 대상 볼륨에 이미 운영 데이터가 있다면 먼저 백업해야 합니다. 위 설치를 마쳐 TMS 컨테이너가 생성된 상태에서 실행하세요.

```bash
cd ~/apps/tms-deploy
sudo docker compose stop tms
sudo docker compose cp ./instance/. tms:/app/instance/
sudo docker compose run --rm --no-deps --pull never --user 0 --entrypoint chown tms -R 10001:10001 /app/instance
sudo docker compose up -d --no-build --pull never
```

기존 데이터를 보관하려면 쓰기를 중지한 뒤 새 백업 폴더로 복사합니다.

```bash
sudo docker compose stop tms
sudo docker compose cp tms:/app/instance ./instance-backup
sudo docker compose start tms
```

## 6. 업데이트

온라인 PC에서 새 TAR을 만든 뒤 서버로 옮겨 똑같이 실행합니다.

```bash
cd ~/apps
tar -xf tms-deploy-linux-amd64.tar
cd tms-deploy
sudo bash install.sh
```

배포 TAR에는 실제 `.env`가 없으므로 기존 포트·인증 설정은 유지됩니다. 같은 Compose 프로젝트명과 이름 있는 볼륨을 사용하여 지도·설정·SQLite 작업 기록도 유지합니다. 데이터가 필요하면 `docker compose down -v`는 사용하지 마세요. 설치 폴더에는 인터넷을 요구하는 일반 compose.yaml 대신 패키지에 들어 있는 오프라인 compose.yaml을 사용합니다.

참고: [Docker 이미지 저장](https://docs.docker.com/reference/cli/docker/image/save/), [이미지 불러오기](https://docs.docker.com/reference/cli/docker/image/load/).
