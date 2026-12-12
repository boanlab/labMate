# 운영

설치·배포·백업 등 스택을 돌리는 데 필요한 것들. 처음이라면 [README](../README.md)부터 보세요.

## 환경설정 (.env)

`make up`·`make dev-up` 은 `.env` 가 없으면 `.env.example` 을 복사하면서 `JWT_SECRET`·`POSTGRES_PASSWORD`·
`ADMIN_PASSWORD` 를 **무작위 값으로 채우고** 관리자 계정을 한 번 출력합니다.
`ENV=production` 인데 `JWT_SECRET`·`ADMIN_PASSWORD` 가 공개된 예시 값이면 서비스가 기동하지 않습니다.
관리자를 예시 비밀번호로 만들었으면 첫 로그인 때 변경을 강제합니다.

```ini
ENV=development
GATEWAY_PORT=8080                  # 외부 노출 포트
POSTGRES_USER=labmate
POSTGRES_PASSWORD=change-me        # 강력한 값으로 변경
JWT_SECRET=change-me               # openssl rand -hex 32
ADMIN_EMAIL=admin@example.com      # 첫 배포 자동 관리자 시드
ADMIN_PASSWORD=(무작위)             # make env 가 채움

MAX_UPLOAD_MB=30                   # 첨부 한 개당 상한
DOWNLOAD_TOKEN_HOURS=12            # 첨부 다운로드 쿠키 수명(로그아웃 시 즉시 폐기)
PUBLIC_URL=https://lab.example.ac.kr  # 외부 주소 — Claude 연결(MCP)에 필요(docs/claude.md)
```

`JWT_SECRET` 은 인증 서명과 OpenRouter 키 암호화에 함께 쓰입니다 — 바꾸면 저장된 AI 키를 풀 수 없어 다시 등록해야 합니다.

## 배포 방식

| 방식 | 명령 | 내용 |
|---|---|---|
| 레지스트리(기본) | `make up` | `boanlab/labmate-*:v0.1` 이미지를 받아 기동. 소스·빌드 불필요 |
| 소스 빌드(개발) | `make dev-up` | 소스에서 빌드, 소스 마운트 + `--reload` |

이미지 조직·버전은 변수로 덮어씁니다: `make build-images ORG=myorg VERSION=v0.2`, `make up VERSION=latest`.

배포해도 이미 열어 둔 화면은 옛 파일 이름을 쥐고 있습니다. 화면 컨테이너는 뜰 때마다 새 자산을 `data/frontend-keep/` 에
쌓아 두고(2주 지나면 지움), 지금 배포에 없는 이름은 그쪽에서 내줍니다. 열어 둔 화면에는 오른쪽 아래에 `새 버전이 있습니다` 가 뜹니다.

## 명령어

`make help` 로 전체 목록을 봅니다.

**기동·상태**

| 명령 | 설명 |
|---|---|
| `make up` / `make deploy` | 이미지 pull + 기동 + 게이트웨이 갱신 |
| `make dev-up` | 소스에서 빌드해 기동 |
| `make stop` / `make down` / `make restart` | 중지 / 제거 / 재시작 (데이터 유지) |
| `make ps` / `make logs` / `make health` | 상태 · 로그(`S=members-service` 로 개별) · 헬스체크 |

**데이터**

| 명령 | 설명 |
|---|---|
| `make seed` | 관리자 계정 시드(멱등) |
| `make backup` | DB + 첨부파일 → `data/backups/labmate_<시각>.tar.gz` |
| `make restore FILE=…` | 백업 아카이브로 복구 |
| `make reset` | ⚠ 모든 데이터 삭제 후 관리자만 재시드 |
| `make purge` | ⚠⚠ `data/` 까지 영구 삭제 — 공장 초기화 |

**검증·배포**

| 명령 | 설명 |
|---|---|
| `make qa-seed` / `make qa` | 페르소나 계정 생성(최초 1회) · 회귀 검증 |
| `make build` / `make build-images` | 이미지 빌드 |
| `make push-images` / `make release` | 레지스트리 푸시 · 빌드+푸시 |
| `make clean` / `make clean-all` | 컨테이너 제거 · ⚠ 볼륨·이미지까지 |

## 백업 / 복구

```bash
make backup                                            # DB + 첨부파일
make restore FILE=data/backups/labmate_<시각>.tar.gz   # 현재 데이터를 덮어씀(되돌릴 수 없음)
```

`restore` 는 앱 정지 → DB 재적재 → 첨부파일 복원 → 재기동 순으로 돕니다.

관리자 화면(환경설정 › 데이터 백업)에서도 ZIP(`data.json` + `uploads/`)으로 백업·복구할 수 있습니다.
**범위가 한 곳에서 다릅니다** — mentor 서비스는 화면 백업에 들어가지 않습니다(OpenRouter 키가 백업
파일로 새지 않도록). CLI `make backup` 은 `pg_dumpall` 이라 포함되며, 키는 암호화된 상태입니다.

## 서비스 간 연동(전자결재 → 휴가·연구비 집행)

서비스는 서로 직접 호출하지 않습니다. 전자결재 문서 상태가 바뀌면 boards 가 같은 DB 트랜잭션에
이벤트를 남기고(`event_outbox`), 백그라운드 relay 가 Redis Stream `labmate:approvals` 로 옮깁니다.
attendance·funds 는 consumer group(`attendance`·`funds`)으로 읽어 휴가·집행 상태를 맞춥니다.

- Redis 가 잠시 죽어도 이벤트는 outbox 에 남았다가 살아나면 나갑니다.
- 소비 측이 죽어 있어도 Stream 에 남았다가 기동하면 처리합니다(처리 후에만 ACK).
- 반영까지 보통 1~2초 걸립니다.
- 최종 승인은 휴가는 지도교수·행정·위임, 연구비 집행은 지도교수·행정·관리자·위임만 할 수 있습니다. 소비 측도 다시 확인합니다.

예전 버전(화면이 직접 넘기던 방식)에서 어긋난 상태는 **환경설정 › 데이터 백업·복구 › 전자결재 연동 재동기화**로
한 번 맞추세요. 휴가·집행마다 가장 최근 결재 문서의 상태를 다시 보내며, 여러 번 눌러도 결과가 같습니다.
예전 문서에는 결재자 역할 기록이 없어서 화면이 구성원 역할표를 함께 보냅니다(API 로 직접 부를 때는
`{"roles": {"<uid>": {"role": "prof", "delegated": false}}}` 를 본문에 넣지 않으면 승인은 새로 반영되지 않습니다).

결재자가 부재하거나 결재 권한이 없는 사람이 결재선에 있어 문서가 멈췄으면, 문서를 열어 **결재자 변경**으로
다른 사람에게 넘기세요(기안자·현재 결재자·지도교수).

### 처리하지 못한 이벤트(dead-letter)

소비 측이 같은 이벤트를 400번 넘게(약 20분) 처리하지 못하면 `<스트림>:dead:<그룹>` 으로 옮기고 다음 이벤트로 넘어갑니다.
로그에 `dead-letter` 가 보이면 원인(DB 장애·데이터 오류)을 고친 뒤 다시 넣으세요.

| 스트림 | 그룹(서비스) |
|---|---|
| `labmate:approvals` | `attendance`, `funds` |
| `labmate:projects` | `funds-periods` |
| `labmate:users` | `projects-push`, `boards-push`, `attendance-push` |

```bash
docker compose exec funds-service python -c "from labmate_common.events import redrive; print(redrive('labmate:approvals','funds'))"
```

## 연차별 예산

예산은 **과제 · 비목 · 협약 연차**별로 잡힙니다. 연차 구간은 연구과제의 총 과제기간과 해당 연도 기간으로 정합니다.
해당 연도 기간 시작일을 기준으로 1년씩 나누고, 총 기간으로 자릅니다. 과제를 만들거나 고치면 projects 가
`labmate:projects` 이벤트를 보내고 funds 가 받아 구간을 맞춥니다. 기동할 때도 한 번 전체를 보냅니다.

- 집행은 집행일이 속한 연차, 학생인건비는 지급 달이 속한 연차에서 차감합니다.
- 남은 예산은 자동으로 넘어가지 않습니다. 예산 화면에서 지도교수·행정이 비목별로 **이월**합니다.
  금액과 사유를 적고, 음수를 넣으면 이월을 되돌립니다. 이월은 편성액과 따로 남아 구분해 볼 수 있습니다.
- 이 기능 전의 예산(연차 미지정)은 과제 기간 이벤트가 처음 올 때 자리를 잡습니다.
  편성액은 지금 연차로 옮기고, 집행액은 실제 집행·지급 기록으로 연차별로 다시 계산합니다.

## 알림

알림은 앱 안 알림(상단 종)으로만 보냅니다. 휴대폰 푸시(Web Push)는 쓰지 않습니다.
PC 에서는 LabMate 창을 열어 둔 동안 새 알림을 데스크톱 팝업으로도 띄웁니다(브라우저 알림 허용 시, 집중 시간 제외).
예전 버전에서 휴대폰 푸시를 허용해 둔 기기는 다음 접속 때 구독이 자동으로 지워집니다.

## 새 구성원 안내(온보딩)

계정을 만들어 임시 비밀번호를 주면, 그 사람이 첫 로그인에서 비밀번호를 바꾸는 순간 안내가 시작됩니다.

- **둘러보기(투어)** — 역할(학생·교수·행정)별로 매일 쓰는 메뉴를 하나씩 비추며 설명. 휴대폰에서는 메뉴 서랍을 열어 보여 줌
- **시작하기 목록** — 대시보드 위. 첫 주에 해 볼 일(출근 체크·업무일지·공지 확인 등)이 실제로 하면 저절로 체크됨. 숨기기 가능
- **화면 안내** — 상단 막대의 `?`. 그 화면에서 하는 일과 자주 헷갈리는 규칙. 처음 쓰는 동안에는 처음 들른 화면에서 한 번 저절로 펼침

기존 구성원에게는 저절로 뜨지 않습니다. 누구나 사용자 메뉴의 '처음 사용 안내'·'시작하기 목록'으로 다시 열 수 있습니다.
상태는 계정 설정(`onboarding`)에 저장되어 다른 기기에서도 이어집니다. 문구는 `frontend/src/ui/onboarding/content.ts`.

## 트러블슈팅

| 증상 | 조치 |
|---|---|
| `/api/<service>` 가 502 이거나 엉뚱한 응답 | 게이트웨이가 옛 컨테이너 IP 를 캐시한 경우 — `make gateway-restart` |
| 관리자 계정이 아예 없음 | `make seed` (`.env` 기반, 멱등 — 관리자 행이 이미 있으면 아무것도 하지 않음) |
| 관리자 비밀번호 분실·비활성화 | 다른 관리자가 구성원 화면에서 초기화. 관리자가 한 명뿐이면 `docker compose exec members-service python -c "from app.seed import reset_admin; reset_admin()"` |
| "기본 임시 비밀번호는 더 이상 쓸 수 없습니다" | 예전 기본값(`labmate123`)으로 만든 미로그인 계정 — 구성원 화면에서 임시 비밀번호 재발급 |
| 포트 충돌 | `.env` 의 `GATEWAY_PORT` 변경 후 `make up` |
| 완전 초기화 | 데이터만 `make reset` · DB 파일까지 `make purge` |
| 결재했는데 휴가·집행 상태가 안 바뀜 | `docker compose logs boards-service attendance-service funds-service` 에서 `event` 경고 확인 · Redis 동작 확인 · 위 재동기화 |
