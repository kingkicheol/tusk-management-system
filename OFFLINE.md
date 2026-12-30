# TAR 하나로 오프라인 배포

v1.6.0에서 관리자 업데이트 계정과 서비스를 설치했다면 v1.7.0은 TMS 설정에서 관리자 로그인 후 TAR 업로드로 적용할 수 있습니다. 새 환경변수나 서비스 변경은 없습니다. 이전 버전 또는 신규 설치는 아래 수동 설치 절차를 사용합니다.

인터넷이 되는 Docker PC에서 `tms-v1.7.0-linux-amd64.tar` 하나를 만듭니다. 서버로 이 파일만 옮겨 압축을 풀고 `install.sh`를 실행하면 됩니다. 서버에는 Docker Engine과 Docker Compose 플러그인이 설치되어 있어야 합니다. 현재 서버에는 이미 다른 컨테이너가 실행 중이므로 기존 Docker를 사용합니다.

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

현재 v1.7.0의 완료 결과는 아래 파일 하나입니다. 이후에는 VERSION 값에 따라 파일명의 버전이 바뀝니다. Docker 이미지도 같은 버전 태그를 사용하며, TAR에 VERSION과 패치노트를 함께 포함합니다.

```text
offline-package/tms-v1.7.0-linux-amd64.tar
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
  VERSION
  CHANGELOG.md
  updater-agent.py
  updater-package.py
  install-updater.sh
```

Python·패키지·TMS 코드는 `tms-image.tar` 안에 모두 포함됩니다. 개인 `.env`와 `instance`의 설정·지도·작업 기록은 기본 패키지에 포함하지 않습니다. 생성된 이미지와 TAR은 Git에서 제외합니다. 배포 TAR을 만드는 PC에서 Docker가 실행되어 있어야 합니다.

## 3. TAR 하나를 서버로 옮기기

USB나 SFTP로 TAR을 Ubuntu의 `/home/tusk/apps/`에 복사합니다. PC에서 서버로 SSH 연결이 된다면 PowerShell에서 아래처럼 전송할 수도 있습니다. `서버IP`는 실제 주소로 바꾸세요.

```powershell
scp .\offline-package\tms-v1.7.0-linux-amd64.tar tusk@서버IP:/home/tusk/apps/
```

서버에 인터넷이 없어도 PC와 서버 사이의 사내망 연결은 사용할 수 있습니다.

## 4. Ubuntu에서 설치·실행

```bash
cd ~/apps
tar -xf tms-v1.7.0-linux-amd64.tar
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

## 서버 `.env` 변경 및 v1.6.0 관리자 로그인 적용

이번에는 새 환경변수를 전달하는 Compose 파일이 필요하므로 웹 TAR 업데이트만으로 끝내지 말고 **기존 설치 폴더**에 위 TAR을 풀고 `install.sh`를 한 번 실행합니다. 새 폴더에 별도 설치하지 않습니다. 업데이트·설치 중인 작업이 없는지 먼저 확인하세요.

```bash
cd ~/apps
tar -xf tms-v1.7.0-linux-amd64.tar
cd tms-deploy
sudo nano .env
```

기존 `TMS_PORT`, `TMS_IMAGE`, `TMS_UPDATER_SOCKET_DIR` 등은 유지하고 아래 항목을 추가·수정합니다. Lothar 자동 로그인 항목은 선택이며, TMS 업데이트 관리자 계정은 별도로 지정합니다. 실제 설치 폴더가 다르면 그 위치에서 수정하세요.

```dotenv
LOTHAR_LOGIN_HOST=192.168.29.200
LOTHAR_USERNAME=아이디
LOTHAR_PASSWORD='실제 비밀번호'
TMS_UPDATE_ADMIN_USERNAME=admin
TMS_UPDATE_ADMIN_PASSWORD='직접 정한 관리자 비밀번호'
```

`LOTHAR_LOGIN_HOST`에는 프로토콜·포트 없이 IP/호스트만 넣습니다. Nano에서는 Ctrl+O → Enter로 저장하고 Ctrl+X로 종료합니다. 단일 인용부호로 감싼 값에서는 `$`, `#`가 그대로 유지됩니다. 비밀번호 자체에 단일 인용부호가 있으면 `\'`로 이스케이프합니다. 이 파일이나 값을 Git·채팅에 공유하지 않습니다.

```bash
sudo chmod 600 .env
sudo bash install.sh
sudo docker compose ps tms
```

v1.6.0과 새 Compose가 적용된 이후 `.env`만 변경할 때는 아래 명령으로 TMS 컨테이너만 재생성합니다. `restart`만으로는 새 환경변수가 적용되지 않습니다.

```bash
sudo docker compose up -d --no-build --pull never --force-recreate tms
```

브라우저에서 Ctrl+F5로 새로고침합니다. 자동 로그인은 첫 조회 때 실행되며 설정 화면에서 로그인 상태를 확인할 수 있습니다. 환경변수 주소가 있으면 화면의 IP/호스트 입력칸과 저장 버튼은 숨겨집니다. 토큰·쿠키는 메모리에서만 관리하며, 비밀번호는 서버 `.env`와 컨테이너 환경에 남습니다. 기존 자동 업데이트의 직전 `.env` 백업도 같은 보안 관리 대상입니다. 기존 지도·작업 데이터 볼륨과 관리자 업데이트 키는 유지됩니다.

## 5. 설정과 데이터 이전

`LOTHAR_LOGIN_HOST`를 지정했다면 해당 주소로 자동 연결됩니다. 지정하지 않았다면 접속 후 톱니바퀴에서 Lothar LAN IP를 설정합니다. 지도 ZIP은 기존과 같이 화면에서 올립니다. 서버는 인터넷 대신 사내망으로 Lothar의 7777 포트(공개 조회·명령)와 5555 포트(로그인·화면용 API)에 연결합니다. 웹 포트가 다르면 `.env`의 `LOTHAR_WEB_PORT`를 변경합니다. 업데이트 후 Ctrl+F5로 새로고침합니다. 자동 로그인 환경변수가 없으면 설정에서 Lothar에 다시 로그인합니다. 같은 서버의 Lothar라면 Ubuntu 서버의 LAN IP 또는 `host.docker.internal`을 사용할 수 있습니다. TMS 컨테이너에서 `127.0.0.1`은 TMS 자신입니다.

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
tar -xf tms-v1.7.0-linux-amd64.tar
cd tms-deploy
sudo bash install.sh
```

배포 TAR에는 실제 `.env`가 없으므로 기존 포트·인증 설정은 유지됩니다. 같은 Compose 프로젝트명과 이름 있는 볼륨을 사용하여 지도·설정·SQLite 작업 기록도 유지합니다. 데이터가 필요하면 `docker compose down -v`는 사용하지 마세요. 설치 폴더에는 인터넷을 요구하는 일반 compose.yaml 대신 패키지에 들어 있는 오프라인 compose.yaml을 사용합니다.

참고: [Docker 이미지 저장](https://docs.docker.com/reference/cli/docker/image/save/), [이미지 불러오기](https://docs.docker.com/reference/cli/docker/image/load/).

설치한 버전은 아래 명령으로 확인합니다.

```bash
cat VERSION
sudo docker compose exec tms cat /app/VERSION
```

버전 변경 기준과 릴리스 기록은 [패치노트](CHANGELOG.md)를 참고하세요.

## 화면 업데이트 지원

**v1.6.0은 새 관리자 계정 환경변수와 서버 내부 키 전달이 추가됐으므로 기존 설치 폴더에 TAR을 풀고 `sudo bash install.sh`를 한 번 실행해야 합니다.** 실제 `.env`와 관리자 내부 키는 유지되며 기본 관리자 비밀번호는 제공하지 않습니다.

이후 TMS 설정 → **TAR 파일로 업데이트**에서 지정한 관리자 ID·비밀번호로 로그인하고 TAR을 올립니다. 브라우저별로 최대 30분 유지되므로 키를 찾아 복사할 필요가 없습니다. 로그인 상태는 창을 닫았다 열거나 새로고침해도 유지되며 로그아웃·만료·TMS 재시작 시 해제됩니다. 업데이트를 시작한 뒤 재시작으로 로그인이 풀려도 진행 상태 확인과 자동 새로고침은 계속됩니다. 다음 업데이트 때 다시 로그인하면 됩니다.

키는 호스트의 `/etc/tms-updater/admin.key`를 원본으로 사용하고 업데이트 서비스 시작 시 `/run/tms-updater/web.key`에 root 소유·TMS 그룹 읽기 전용으로 전달합니다. 웹 컨테이너는 기존 읽기 전용 소켓 폴더에서 내부 요청에만 사용하며 브라우저에는 전달하지 않습니다. 관리자 계정이 없으면 업로드·적용을 허용하지 않습니다. 키 헤더만 보낸 이전 방식으로 웹 인증을 우회할 수 없습니다.

성공한 웹 업데이트는 기존처럼 현재·직전 배포 파일·복구 백업만 유지하고 오래된 TMS 자료를 정리합니다. 다른 서비스 이미지와 관리 폴더 밖 TAR은 건드리지 않습니다. 서비스·Compose 변경은 서버 설치 스크립트로 반영하며 웹에서는 TMS 이미지만 교체합니다. 자세한 안내는 [웹 업데이트 운영 문서](WEB_UPDATES.md)를 참고하세요.
