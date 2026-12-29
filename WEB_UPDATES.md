# TMS 화면에서 오프라인 업데이트

Ubuntu 서버에 업데이트 서비스를 최초 한 번 설치하면, 이후에는 설정에서 배포 TAR을 업로드하고 업데이트를 시작할 수 있습니다. 서버 인터넷 연결은 필요하지 않습니다.

## 최초 설치

이 기능이 포함된 새 배포 TAR을 서버의 기존 `~/apps/tms-deploy`에 풀고 기존과 같이 실행합니다.

```bash
cd ~/apps
tar -xf tms-v새버전-linux-amd64.tar
cd tms-deploy
sudo bash install.sh
```

설치 프로그램은 기존 Docker를 사용하고, Ubuntu에 이미 있는 Python 3와 systemd로 `tms-updater.service`를 설치합니다. Python 3·Docker Engine·Compose·systemd가 준비되어 있어야 합니다. 기존 `.env`의 접속 포트·Lothar 설정은 유지하고, 이미지 선택용 `TMS_IMAGE`와 내부 소켓 경로 `TMS_UPDATER_SOCKET_DIR`만 설정합니다. 데이터 볼륨은 그대로 유지합니다.

관리자 업데이트 키는 서버에서 확인합니다. 이 키를 TMS 업데이트 창에 입력합니다.

```bash
sudo cat /etc/tms-updater/admin.key
```

키는 생성 후 유지되며, 이미지·배포 TAR·웹 응답에 포함되지 않습니다. 웹에서는 화면을 닫거나 업데이트를 시작하면 키 입력을 지우고 브라우저 저장소에 보관하지 않습니다. Lothar 로그인과는 별개이므로 Lothar 연결이 끊겼을 때도 TMS 업데이트가 가능합니다.

Windows에서 Flask를 직접 실행하는 개발 환경에는 Ubuntu 업데이트 서비스가 없으므로 업로드 버튼이 비활성화됩니다. 최초 서비스 설치 전의 서버에서도 같은 안내가 표시됩니다.

## 이후 업데이트

1. TMS 설정 → **TAR 파일로 업데이트**를 엽니다.
2. 업데이트 키와 새 배포 TAR을 선택합니다. 파일은 압축하지 않은 `.tar`, 최대 1GB입니다.
3. **업로드 · 파일 검사**를 누릅니다. 버전·CPU·체크섬·이미지 태그를 확인한 뒤 새 버전과 패치노트를 표시합니다.
4. **업데이트 시작**을 누릅니다. 기존 TMS 요청을 마무리하고 설정·지도·작업 데이터 전체를 백업한 뒤 TMS 컨테이너만 교체합니다.
5. 정상 실행이 확인되면 화면이 자동으로 새로고침됩니다. Lothar 세션은 메모리 정보이므로 다시 로그인합니다.

현재보다 새로운 정식 버전만 설치할 수 있습니다. 같은 버전 재설치와 다운그레이드는 웹에서 허용하지 않습니다. TAR에 들어 있는 설치 스크립트와 Compose 파일은 웹 업데이트 중 실행·적용하지 않습니다. 현재 서버의 신뢰된 Compose 설정에서 TMS 이미지만 변경합니다.

새 버전 실행을 확인하지 못하면 이전 이미지와 업데이트 전 데이터로 자동 복구합니다. 복구 데이터의 소유권도 TMS 실행 사용자에게 맞춥니다. 업데이트 도중 서버가 재시작된 경우 서비스가 저장된 진행 상태를 읽고 복구합니다. 명령 전송과 설정 변경은 교체·복구 중 차단하며, 상태 조회는 유지합니다. 업로드한 뒤 시작하지 않았다면 실행 중인 TMS는 중지하지 않습니다.

## 운영 확인

```bash
sudo systemctl status tms-updater --no-pager
sudo journalctl -u tms-updater -n 100 --no-pager
cd ~/apps/tms-deploy
sudo docker compose ps tms
```

서비스는 외부 포트를 열지 않고 `/run/tms-updater/control.sock`으로 TMS와 통신합니다. TMS 컨테이너에는 Docker 소켓을 마운트하지 않습니다. 서비스는 지정된 `tusk-management-system` 프로젝트의 `tms`만 교체하며 다른 프로젝트·컨테이너·Docker 데몬 설정을 변경하지 않습니다. 관련 Docker 권한의 배경은 [Docker Engine 보안 문서](https://docs.docker.com/engine/security/)를 참고하세요.

업데이트 파일과 백업은 `/var/lib/tms-updater/<작업ID>/`에 관리자 전용으로 남습니다. 정상 업데이트와 데이터 확인 후 오래된 백업 정리는 서버 관리자가 진행합니다. 자동 복구까지 실패하면 새 명령 전송을 차단하고 관리자 확인을 안내합니다. 이 경우 백업과 상태 파일을 삭제하지 말고 서버의 데이터·컨테이너 상태를 먼저 확인하세요.

업데이트 서비스 자체의 변경은 새 TAR의 `install.sh`를 서버에서 직접 실행해 반영합니다. 웹 업데이트는 서비스를 실행한 채 TMS 이미지만 교체하도록 제한합니다.
