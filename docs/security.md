# 보안

| 대상 | 정책 |
|---|---|
| 인증 | JWT(access 15분 / refresh 14일). 서비스 간 호출 없이 공유 시크릿으로 서명 검증 |
| 화면 세션 | 토큰은 httpOnly 쿠키로만 — `lm_at`(접근, `path=/api`)·`lm_rt`(갱신, `path=/api/members`), `SameSite=Strict`. 화면 응답 본문·localStorage 에 토큰 없음(XSS 가 나도 토큰을 빼 가지 못함). 스크립트·QA 같은 API 클라이언트는 지금처럼 `Authorization: Bearer` |
| CSRF | 쿠키로 들어온 쓰기 요청(POST·PATCH·PUT·DELETE)과 쿠키 갱신은 화면 헤더 `X-LM-Client: web` 필수(없으면 403). 서비스 CORS 는 자격증명 비허용 |
| 화면 응답 헤더 | `Content-Security-Policy`(스크립트는 `'self'` 만, 인라인·`on*`·외부 전송 차단, 동영상 프레임은 유튜브·비메오만, `frame-ancestors 'none'`) · `nosniff` · `X-Frame-Options: DENY` · `Referrer-Policy` — `frontend/nginx.conf` |
| 본문 HTML | 화면·인쇄 창에 넣기 전 DOMPurify 로 거름(`ui/richHtml.ts`) |
| 세션 종료 | 비밀번호 변경·초기화·비활성화 시 그 전에 발급된 refresh·다운로드 토큰 전부 무효(사용자별 토큰 버전 `token_version`) |
| 임시 비밀번호 | 기본값 없음(화면이 무작위 생성). 변경 전 토큰(`pwc`)은 모든 서비스가 거절 — `/members/me`·`/members/change-password` 만 허용 |
| 로그인 시도 | 계정 5회 · IP 20회 실패 시 5분 잠금(Redis), 성공하면 초기화. IP 는 gateway 가 넣는 `X-Real-IP` 만 사용 |
| 권한 | 역할(prof/phd/master/under/staff/admin) + 위임 관리자·인프라 담당 플래그 |
| 구성원 관리 범위 | admin: 전부 · prof: admin 외 전부 · staff·위임 학생: 학생 계정만(역할도 학생 사이에서만). 위임·인프라 부여는 prof·staff·admin. 본인 계정은 관리 경로로 못 바꿈 |
| 개인정보 | 구성원 목록의 계좌·생년월일·과학기술인번호는 구성원 관리 권한자에게만 응답 |
| 연구비 | 참여율 조회는 관리 권한이 없으면 본인 것만. 예산 이력·집행 등록은 교수·행정·위임만 |
| 연구과제 | 과제 단건·업무 조회는 참여자(책임자·담당자·참여 연구원)와 교수·행정·위임만 |
| 연구노트 | 열람은 소유자·공유 대상. 수정·삭제는 소유자 또는 공유받은 교수·관리자. 전체 ZIP 은 교수·관리자 |
| 게시판 | 댓글 작성·수정·삭제도 글 공개범위(min_role)를 따름 |
| 자원예약 | 서버도 자원 목록·시각 형식·지난 날짜를 검사. 행정·관리자는 예약 불가(화면과 동일) |
| AI 멘토 대화 | 대화 기록은 user/assistant 역할만 받고 최근 10개·메시지당 4,000자로 자름(system 주입 차단) |
| 첨부 업로드 | 확장자 허용 목록 + 한 개당 `MAX_UPLOAD_MB`(기본 30MB). `.html`·`.svg` 등 실행 가능한 형식은 거부 |
| 첨부 다운로드 | 로그인 필수 — gateway 가 `auth_request` 로 httpOnly 쿠키를 확인. 무인증으로 열리는 경로 없음 |
| 첨부 응답 | `nosniff` · `Content-Security-Policy: default-src 'none'; sandbox` · 이미지·PDF 외에는 `Content-Disposition: attachment` |
| AI 키 | 암호화 저장, 평문 미노출, 관리자 전용 — [AI 멘토](ai-mentor.md#키-취급) |
| 감사 로그 | 서비스별 `audit_logs` 기록, 관리자 화면에서 전 서비스 집계 조회 |
| 막힌 요청 | 각 서비스의 403·400·409·422 응답을 (서비스·경로 틀·사유)별로 Redis 에 날짜별로 세어 40일 보관(`labmate_common/friction.py`). 감사로그 화면 위 '막힌 요청' 표(지도교수·관리자). 사유의 숫자는 `#` 로 묶고, 화면·API 에는 사람 수와 역할만 — 이름·id 는 내보내지 않음 |

첨부는 앱과 같은 출처(`/uploads/...`)에서 서빙되므로 업로드(형식 제한)와 다운로드(인증·응답 헤더)
양쪽에서 막습니다. 로그인 화면 로고는 파일이 아니라 설정값(data URI)으로 보관해 무인증 경로를
만들지 않습니다.

운영 시 앞단에 HTTPS 리버스 프록시를 두세요 — `ENV=production` 이면 세션·다운로드 쿠키에 `Secure` 가 붙습니다
(그래서 운영 설정으로 http 로 접속하면 로그인이 유지되지 않습니다). CSP 등 화면 보안 헤더는 앱(frontend 컨테이너)이
붙이므로 프록시에서 따로 넣을 필요는 없습니다.
프록시를 두면 `deploy/nginx/gateway.conf` 의 `set_real_ip_from` 주석을 풀어 프록시 IP 를 적으세요.
그러지 않으면 모든 접속이 프록시 IP 하나로 보여 IP 기준 로그인 잠금을 다 같이 쓰게 됩니다.
