# Claude 연결 (MCP)

구성원이 Claude(웹·데스크톱·모바일 앱, Claude Code)에서 **자기 계정으로** LabMate 업무를 처리합니다.
"오늘 할 일 정리해 줘", "어제 실험 내용을 연구노트에 붙여 줘", "내 결재 차례 문서 보여 주고 승인해 줘",
"다음 주 금요일 연차 신청해 줘", "목요일 2시 세미나실 잡아 줘" 같은 요청을 Claude 가 LabMate 도구로 실행합니다.

## 연결하기(구성원)

마이페이지 → **Claude 연결** 카드에 주소(`https://<LabMate 주소>/mcp`)와 방법이 나옵니다.

- **Claude 앱·웹**: 설정 → 커넥터 → 커스텀 커넥터 추가 → 주소 입력 → 연결.
  LabMate 의 허용 화면이 열리면 로그인 상태를 확인하고 **허용**을 누릅니다.
- **Claude Code**: `claude mcp add --transport http labmate https://<LabMate 주소>/mcp` 실행 후 `/mcp` 에서 인증.

연결은 마이페이지에서 언제든 끊을 수 있고, 비밀번호를 바꾸거나 초기화·비활성화되면 자동으로 끊깁니다.

## 연결 관리(교수·행정·관리자)

환경설정 → **Claude 연결** 탭에서 구성원들의 연결(구성원·클라이언트·연결한 때·마지막 사용)을 보고 끊을 수 있습니다.
노트북 분실처럼 계정은 그대로 두고 연결만 정리할 때 씁니다(**이 사람 모두**로 한 사람의 연결을 한 번에 끊기).
보이는 범위는 구성원 관리와 같습니다 — 관리자는 모두, 교수는 관리자 계정을 뺀 모두, 행정은 학생만.
본인 연결은 마이페이지에서 다루고, 끊은 기록은 감사 로그에 `Claude 연결 해제(관리)`로 남습니다.

## 운영자 설정

- `.env` 에 `PUBLIC_URL=https://lab.example.ac.kr` 처럼 외부 주소를 적습니다.
  OAuth 메타데이터와 401 응답이 이 주소를 알려 주므로, 앞단에 HTTPS 프록시를 두면 꼭 필요합니다
  (비우면 요청의 `Host`·`X-Forwarded-Proto` 로 짐작).
- **Claude 앱·웹**으로 연결하려면 이 주소가 인터넷에서 https 로 열려 있어야 합니다 — Anthropic 서버가 MCP 서버를 부르기 때문입니다.
  학내망 전용 배치면 사용자 PC 에서 직접 붙는 **Claude Code** 만 쓸 수 있습니다.
- 서비스: `mcp-service`(DB 없음). 게이트웨이가 `/mcp`, `/.well-known/oauth-protected-resource`,
  `/.well-known/oauth-authorization-server` 를 연결합니다.

## 할 수 있는 일

도구는 역할에 맞춰 보입니다(예: 행정에게는 연구노트·회의록 도구가 없고, 학생에게는 집행 등록·공지 작성 도구가 없습니다).
권한 판단은 모두 기존 서비스가 화면과 똑같이 합니다 — MCP 서버는 따로 권한을 두지 않습니다.

| 영역 | 도구 |
|---|---|
| 공통 | `whoami` `my_briefing` `search` `list_members` `get_notifications` `mark_notifications_read` `get_lab_settings` |
| 과제·업무 | `list_projects` `get_project` `list_tasks` `create_task` `update_task` `set_milestone_done` |
| 업무일지 | `list_daily_logs` `add_daily_log` `update_daily_log` |
| 연구 | `list_notes` `get_note` `write_note` `list_publications` `add_publication` `list_goals` `update_key_result` |
| 회의·소통 | `list_meetings` `create_meeting` `toggle_meeting_action` `list_notices` `ack_notice` `create_notice`* `list_posts` `create_post` |
| 전자결재 | `list_approvals` `get_approval` `create_approval` `decide_approval` `recall_approval` |
| 근태·휴가 | `attendance` `leave_status` `request_leave` `cancel_leave` `request_attendance_fix` `pending_hr_requests`* `decide_attendance_fix`* |
| 연구비 | `list_expenses` `budget_status`* `create_expense`* `my_payroll` |
| 일정·예약 | `list_events` `create_event` `list_bookings` `book_resource` `cancel_booking` |

\* 교수·행정·위임만.

일부러 넣지 않은 것: 계정·권한 관리, 예산 편성·마감, 인건비 확정, 삭제 위주의 작업, 파일 업로드.
결재 승인·휴가 신청처럼 기록이 남는 일은 서버 안내문(instructions)에 "실행 전 사용자 확인"을 적어 두었고,
Claude 도 도구 주석(readOnly/destructive)에 따라 실행 전에 묻습니다.

## 보안 설계

- **OAuth 2.1** — 동적 클라이언트 등록(RFC 7591, 공개 클라이언트만) + PKCE(S256) + 인가 코드(2분·1회용).
  돌아갈 주소는 https 이거나 사용자 PC 의 localhost 만 등록할 수 있고, 등록된 주소가 아니면 허용 화면이 열리지 않습니다.
- **비밀번호는 Claude 로 가지 않습니다.** 사용자는 LabMate 화면에서 평소처럼 로그인한 채 허용만 누릅니다.
- **MCP 전용 토큰** — `aud=labmate-mcp` 가 붙어 일반 API 에는 통하지 않습니다. MCP 서버는 요청마다 그 사용자의
  짧은 내부 토큰을 새로 만들어 서비스를 부릅니다(받은 토큰을 그대로 넘기지 않음).
- **refresh 회전 + 재사용 감지** — 이미 쓴 refresh 가 다시 오면 탈취로 보고 그 연결을 끊습니다.
- **연결 단위 해제** — 마이페이지에서 끊으면 refresh 는 즉시, 남은 접근 토큰도 MCP 서버가 Redis 로 바로 거절합니다.
  비밀번호 변경·초기화·비활성화(토큰 버전)도 다음 갱신부터 끊습니다.
- 감사 로그에 `Claude 연결`·`Claude 연결 해제`·`Claude 연결 해제(관리)`가 남습니다.
