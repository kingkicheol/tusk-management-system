# Ubuntu Docker 배포

서버에 인터넷이 없다면 [오프라인 배포 안내](OFFLINE.md)를 사용하세요. 인터넷이 되는 PC에서 이미지를 빌드·저장하고 서버에 파일로 옮겨 실행합니다.

Docker Engine과 Docker Compose 플러그인이 설치된 Ubuntu에서 실행합니다. `docker --version`과 `docker compose version`으로 확인하세요. 설치가 필요하면 [Docker의 Ubuntu 설치 안내](https://docs.docker.com/engine/install/ubuntu/)를 참고하세요. 아래 명령은 Docker 사용 권한이 있는 계정 기준이며, 권한 오류가 있으면 `sudo docker ...`로 실행합니다.

## 1. 접속 포트 확인

Ubuntu 서버에서 실행하세요.

```bash
sudo ss -ltnp 'sport = :8080'
docker ps --format 'table {{.Names}}\t{{.Ports}}'
```

첫 명령에 `LISTEN` 행이 있으면 8080 포트를 사용하는 프로세스가 있습니다. 두 번째 명령에서 `0.0.0.0:8080->80/tcp` 또는 `[::]:8080->80/tcp`처럼 **화살표 왼쪽의 호스트 포트가 8080**이면 이미 다른 컨테이너가 사용 중입니다. Docker 포트 전달 방식에 따라 `ss`에 표시되지 않을 수도 있으므로 두 결과를 함께 확인하세요. `8080/tcp`만 보이는 것은 호스트의 8080 포트를 점유한다는 뜻이 아닙니다.

겹치면 기존 서비스를 종료하지 말고 TMS 포트를 8081 등으로 바꿉니다. 새 포트도 같은 명령으로 확인하세요.

## 2. 프로젝트 준비 및 실행

이 프로젝트의 최신 파일을 Ubuntu에 복사하거나 GitHub에서 받습니다. GitHub에서 받을 때는 이 Docker 설정을 포함한 커밋이 먼저 올라가 있어야 합니다.

```bash
git clone https://github.com/kingkicheol/tusk-management-system.git
cd tusk-management-system
cp .env.example .env
nano .env
```

8080이 사용 중이면 `.env`에서 다음처럼 변경합니다.

```dotenv
TMS_PORT=8081
TMS_BIND_IP=0.0.0.0
```

`TMS_BIND_IP`에는 서버가 실제로 사용하는 IP 또는 전체 인터페이스를 뜻하는 `0.0.0.0`을 넣습니다. 이미 설정한 `.env`가 있으면 덮어쓰지 말고 수정하세요. Lothar의 API 포트 7777과 TMS 웹 접속 포트는 별개입니다. 이 Compose 파일은 Lothar의 7777 포트를 추가로 열지 않습니다.

```bash
docker compose config --quiet
docker compose up -d --build
docker compose ps
docker compose logs --tail=100 tms
```

기본 접속 주소는 `http://서버IP:8080`, 위 예시는 `http://서버IP:8081`입니다. 원격 PC에서 접속되지 않으면 서버 방화벽과 네트워크의 해당 TCP 포트 허용 여부를 확인하세요. 이 앱은 로그인 기능이 없으므로 사내망 또는 접근이 제한된 네트워크에서 사용하세요.

브라우저에서 톱니바퀴를 열어 Lothar의 IP/호스트를 설정하고 지도를 등록합니다. 여러 PC에서 접속하면 같은 서버 설정과 배경 지도를 공유합니다.

## 3. Lothar 연결

TMS 컨테이너에서 Lothar의 HTTP/WebSocket 7777 포트에 접근할 수 있어야 합니다. Lothar가 별도 장비라면 그 장비의 LAN IP를 입력합니다. 같은 Ubuntu 서버에 Lothar가 있고 7777 포트를 호스트에 공개했다면 Ubuntu의 LAN IP 또는 `host.docker.internal`을 사용할 수 있습니다. `host.docker.internal`은 Compose가 호스트 게이트웨이로 등록합니다. Lothar가 호스트의 `127.0.0.1`에서만 수신한다면 이 경로로는 접근되지 않으므로 Lothar의 바인딩 설정도 확인해야 합니다.

TMS 설정에 `127.0.0.1`을 넣으면 TMS 컨테이너 자신을 가리킵니다. 다른 프로젝트의 컨테이너 이름은 별도 네트워크에서는 자동으로 해석되지 않습니다. 처음에는 Lothar가 이미 공개한 호스트 IP와 7777 포트를 이용하면 됩니다.

작업을 생성하지 않고 연결을 확인하려면 다음을 실행하세요. `LOTHAR_HOST`는 실제 IP/호스트로 바꿉니다.

```bash
docker compose exec tms python -c "import urllib.request; r=urllib.request.urlopen('http://LOTHAR_HOST:7777/rpc/map/name', timeout=5); print('HTTP', r.status)"
```

API 인증을 사용하면 `.env`의 `LOTHAR_API_TOKEN`을 설정한 뒤 `docker compose up -d`로 반영하세요. 위 간단한 연결 확인 명령은 인증 토큰을 보내지 않으므로 인증이 필요한 서버에서는 401/403이 나올 수 있습니다.

## 4. 데이터 유지와 기존 PC 데이터 이전

`/app/instance`에는 서버 설정, 배경 지도, 작업 전송 기록(SQLite)이 저장됩니다. Compose의 `tms-data` 이름 있는 볼륨으로 유지하므로 컨테이너 재생성·이미지 업데이트 후에도 남습니다. 기존 PC의 `instance`는 이미지나 Git에 포함되지 않으므로 최초 배포에서는 자동 이전되지 않습니다.

기존 데이터를 이전하려면 기존 PC의 TMS를 중지한 상태에서 `instance` 폴더를 Ubuntu 프로젝트 폴더로 복사하세요. **신규 서버에 기존 데이터를 처음 옮길 때만** 아래 절차를 실행합니다. 대상 볼륨에 이미 운영 데이터가 있다면 먼저 백업해야 합니다.

```bash
docker compose build
docker compose create tms
docker compose stop tms
docker compose cp ./instance/. tms:/app/instance/
docker compose run --rm --no-deps --user 0 --entrypoint chown tms -R 10001:10001 /app/instance
docker compose up -d
```

이전 없이 시작할 경우 톱니바퀴에서 서버 주소를 저장하고 지도 ZIP을 다시 업로드하면 됩니다. 작업 기록은 이전되지 않으므로 이전 전송 결과가 불확실한 작업은 먼저 Lothar에서 상태를 확인하세요.

현재 서버 데이터를 백업하려면 쓰기를 멈춘 뒤 복사합니다. 백업 대상은 새 폴더를 사용하세요.

```bash
docker compose stop tms
docker compose cp tms:/app/instance ./instance-backup
docker compose start tms
```

`docker compose down`은 기본적으로 이름 있는 볼륨을 유지합니다. `docker compose down -v`는 데이터 볼륨까지 삭제하므로 운영 데이터가 필요하면 사용하지 마세요.

## 5. 업데이트·포트 변경·운영 확인

```bash
git pull --ff-only
docker compose up -d --build
docker compose ps
docker compose logs -f --tail=100 tms
```

포트만 바꿀 때는 `.env`를 수정하고 `docker compose up -d`를 실행합니다. 단순 `restart`로는 포트 변경이 적용되지 않습니다. 다른 프로젝트의 컨테이너는 이 명령의 관리 대상이 아닙니다.

프로세스가 종료되거나 Docker가 재시작되면 `unless-stopped` 정책으로 다시 실행됩니다. 직접 중지한 컨테이너는 중지 상태를 유지합니다. Docker 서비스 자체가 부팅 시 자동 시작되는지도 `systemctl is-enabled docker`로 확인하세요.

컨테이너는 root 대신 UID/GID `10001`로 실행됩니다. Gunicorn은 `0.0.0.0:8000`에서 프로세스 1개·스레드 8개로 동작하여 실시간 조회 캐시를 공유합니다. 상태 검사는 TMS 첫 화면의 HTTP 응답만 확인하며 Lothar 명령은 보내지 않습니다. `unhealthy`는 재시작 정책만으로 자동 재시작되지 않으므로 로그를 확인하세요.

참고: [Compose 환경 변수](https://docs.docker.com/compose/how-tos/environment-variables/variable-interpolation/), [Docker 볼륨](https://docs.docker.com/reference/compose-file/volumes/), [Flask의 Gunicorn 배포](https://flask.palletsprojects.com/en/stable/deploying/gunicorn/).
