// 새 구성원 온보딩 문구 — 화면 코드(pages/*.tsx)·라우트(App.tsx)·메뉴 역할(components/Layout.tsx)·
// 백엔드 라우터와 대조해 작성. 화면 동작이 바뀌면 여기 문구도 함께 고칠 것.
// CHECKLIST 의 "// done:" 주석은 자동 체크 근거 — 실제 판정은 Checklist.tsx 의 CHECKS.

export const PAGE_GUIDES: Record<string, { title: string; does: string[]; tips?: string[] }> = {
  "/": {
    title: "대시보드",
    does: [
      "오늘 근태·미확인 공지·결재 대기·할 일 수를 한눈에 봐요.",
      "출근·자리비움·퇴근을 여기서 바로 누를 수 있어요.",
      "오늘 업무일지를 화면 이동 없이 한 줄씩 적을 수 있어요.",
      "내 업무·회의 액션·필독 공지·내 차례 결재를 모아 보여 줘요.",
    ],
    tips: [
      "퇴근 체크가 빠진 날이 있으면 맨 위에 '출퇴근 시간 보정' 버튼이 떠요.",
    ],
  },
  "/calendar": {
    title: "캘린더",
    does: [
      "일정을 월간·주간으로 보고 '+ 일정 추가'로 등록해요.",
      "휴가·자원예약·업무 마감·과제 마일스톤도 함께 표시돼요.",
      "공유 범위를 개인·전체 구성원·구성원 선택 중에서 골라요.",
    ],
    tips: [
      "남의 일정 수정은 교수·행정만 가능해요. 내 일정은 내가 고쳐요.",
      "마이페이지에서 딥워크 시간을 켜면 캘린더에 블록으로 보여요.",
    ],
  },
  "/daily": {
    title: "업무일지",
    does: [
      "그날 할 일을 적고 끝나면 체크해요. 본인만 볼 수 있어요.",
      "할 일에 과제를 연결하고 '한 일·결과'를 메모해요.",
      "'남은 일 가져오기'로 지난날 못 끝낸 일을 옮겨 와요.",
      "기간을 골라 주간·월간 보고서 초안을 자동으로 만들어요.",
    ],
    tips: [
      "보고서 초안은 복사해서 전자결재 주간보고에 붙여 넣으면 돼요.",
      "할 일에 과제를 연결해 두면 보고서가 과제별로 묶여요.",
    ],
  },
  "/tasks": {
    title: "세부업무",
    does: [
      "과제·프로젝트에서 나에게 배정된 업무를 모아 봐요.",
      "상태(예정·진행 중·완료)별로 거르고 검색할 수 있어요.",
      "업무를 열어 상태·기간·내용을 고치면 과제에도 반영돼요.",
    ],
    tips: [
      "기본 필터가 '진행 중'이라 목록이 비면 '전체'로 바꿔 보세요.",
      "완료로 바꾸고 실제 마감일을 비우면 오늘 날짜로 기록돼요.",
    ],
  },
  "/goals": {
    title: "목표(OKR)",
    does: [
      "분기별 목표(O)와 숫자로 잰 결과지표(KR)를 적어요.",
      "지표의 현재값을 올리면 달성률이 자동 계산돼요.",
      "연간 보기에서 목표를 끌어 다른 분기로 옮길 수 있어요.",
    ],
    tips: [
      "결과지표는 '학회 투고 1편'처럼 숫자로 끝나게 적으세요.",
    ],
  },
  "/notes": {
    title: "연구노트",
    does: [
      "트리형 페이지로 연구 기록을 쓰고 자동 저장돼요.",
      "과제·프로젝트 연결, 태그, 구성원 공유를 설정해요.",
      "'제출(잠금)'하면 지도교수에게 공유되고 확인을 요청해요.",
      "서식대로 인쇄하거나 PDF로 저장할 수 있어요.",
    ],
    tips: [
      "제출 후엔 수정 불가예요. 확인 전이면 '제출 취소'로 풀어요.",
      "교수가 확인한 노트는 잠겨서 교수·관리자만 풀 수 있어요.",
    ],
  },
  "/grants": {
    title: "연구과제",
    does: [
      "연구과제(국가·기관 과제)의 협약 정보와 기간을 봐요.",
      "과제를 열면 세부 업무를 칸반(예정·진행·완료)으로 관리해요.",
      "참여자는 '+ 업무 추가'로 업무를 올리고 끌어서 옮겨요.",
      "성과 목표 대비 확인된 실적 달성을 함께 보여 줘요.",
    ],
    tips: [
      "연차는 협약 1년 단위 구간이에요(휴가 '연차'와 다른 뜻).",
      "과제 등록·수정은 교수·행정(위임)·책임자·담당자만 해요.",
    ],
  },
  "/projects": {
    title: "프로젝트",
    does: [
      "논문·활동처럼 과제가 아닌 일을 프로젝트로 만들어요.",
      "구성원 누구나 프로젝트를 만들고 업무를 더할 수 있어요.",
      "세부 업무를 칸반으로 끌어 상태를 바꿔요.",
    ],
  },
  "/publications": {
    title: "실적",
    does: [
      "논문·학술대회·특허 실적을 직접 등록해요.",
      "상태를 작성중→투고→심사중→게재확정→게재완료로 관리해요.",
      "사사(연구비 출처) 과제를 골라 과제 성과에 연결해요.",
    ],
    tips: [
      "교수·행정이 '확인'한 게재 실적만 과제 성과로 집계돼요.",
    ],
  },
  "/archive": {
    title: "아카이브",
    does: [
      "연구실 공용 자료를 트리형 페이지로 모아 둬요.",
      "구성원 누구나 읽고 쓰고 고칠 수 있어요.",
      "'이전 판'에서 예전 내용을 보고 되돌릴 수 있어요.",
    ],
    tips: [
      "삭제는 작성자·교수만 가능하고, 하위 자료도 함께 지워져요.",
    ],
  },
  "/notices": {
    title: "공지사항",
    does: [
      "연구실 공지를 읽고 '이 공지를 확인했습니다'를 눌러요.",
      "필독·확인 마감일이 있는 공지는 목록 위에 보여요.",
      "구성원 누구나 공지를 쓰고 대상을 지정할 수 있어요.",
    ],
    tips: [
      "확인하지 않은 공지는 대시보드 '미확인 공지'에 계속 잡혀요.",
    ],
  },
  "/board": {
    title: "게시판",
    does: [
      "정보공유·논문리뷰·자유게시판 분류로 글을 나눠요.",
      "글에 댓글·답글을 달고 첨부·링크를 넣어요.",
      "공개 범위를 석사과정 이상·박사과정 이상으로 좁힐 수 있어요.",
    ],
  },
  "/meetings": {
    title: "회의록",
    does: [
      "회의 일자·참석자·결정사항을 기록해요.",
      "액션아이템에 '누가 언제까지 무엇을'을 적어요.",
      "과제를 연결하면 액션이 세부업무(예정)로 자동 등록돼요.",
    ],
    tips: [
      "세부업무로 넘어간 액션은 그 업무를 완료해야 완료로 바뀌어요.",
    ],
  },
  "/approvals": {
    title: "전자결재",
    does: [
      "기안(결재 문서 작성) 후 상신(결재선에 올림)해요.",
      "결재선은 위에서 아래 순서로 차례대로 결재해요.",
      "수신함에서 내 차례 문서를 승인하거나 사유를 적어 반려해요.",
      "자리를 비울 땐 '부재 설정'으로 대결자를 지정해요.",
    ],
    tips: [
      "누군가 결재를 시작하면 수정 불가예요. 그 전에 '회수'하세요.",
      "반려·회수된 문서는 '재상신'으로 고쳐 다시 올려요.",
    ],
  },
  "/budget": {
    title: "예산",
    does: [
      "과제별·연차별로 비목(인건비·재료비 같은 예산 항목) 편성을 봐요.",
      "편성 대비 집행액과 잔액을 확인해요.",
      "남은 돈을 '다음 연차로 이월'할 수 있어요(사유 필수).",
      "'정산 보기'와 엑셀 내보내기로 정산 자료를 만들어요.",
    ],
    tips: [
      "연차가 안 나뉘면 과제에 총 과제기간·해당 연도 기간을 넣으세요.",
    ],
  },
  "/expenses": {
    title: "연구비집행",
    does: [
      "과제·비목을 골라 사용한 연구비를 '+ 집행 등록'해요.",
      "등록할 때 그 비목에 남은 예산을 미리 보여 줘요.",
      "승인된 구매·출장 품의는 '작성중' 초안으로 들어와요.",
    ],
    tips: [
      "집행 결재를 켠 연구실은 증빙 파일을 붙여야 상신돼요.",
    ],
  },
  "/payroll": {
    title: "학생인건비",
    does: [
      "학생: 과제별·월별로 내 인건비 지급 내역을 봐요.",
      "교수·행정: 참여율(과제에 들이는 비율)을 월별로 편성해요.",
      "편성을 저장하면 월별 명세(예정)가 생기고 지급확정해요.",
      "과제별 집행 탭에서 학생인건비 예산 잔여를 봐요.",
    ],
    tips: [
      "지급 내역이 비어 있으면 아직 참여율 편성이 안 된 거예요.",
    ],
  },
  "/booking": {
    title: "자원예약",
    does: [
      "세미나실·회의실·장비 같은 공용 자원을 예약해요.",
      "시간을 비우면 종일, 종료일을 넣으면 여러 날 예약이에요.",
      "예정·지난 예약을 나눠 보고 자원별로 걸러요.",
    ],
    tips: [
      "지난 날짜·겹치는 시간은 예약되지 않아요.",
      "내 예약만 고칠 수 있어요(교수·행정은 조정 가능).",
    ],
  },
  "/assets": {
    title: "자산",
    does: [
      "연구실 장비·비품 자산대장을 검색해요.",
      "자산번호·위치·책임자·규격을 확인해요.",
      "관리자는 '예약' 체크로 자원예약 목록에 올려요.",
    ],
  },
  "/infra": {
    title: "인프라",
    does: [
      "서버·스위치·스토리지 장비와 IP를 확인해요.",
      "랙 배치도로 장비가 어느 랙 몇 U에 있는지 봐요.",
    ],
    tips: [
      "등록·수정은 교수·행정·인프라 담당자만, 그 외는 조회만 돼요.",
    ],
  },
  "/attendance": {
    title: "출퇴근",
    does: [
      "출근 체크·자리비움·복귀·퇴근 체크를 눌러요.",
      "내 출퇴근 기록과 근무시간을 기간별로 봐요.",
      "잘못 찍힌 날은 '출퇴근 시간 정정 요청'을 올려요(사유 필수).",
    ],
    tips: [
      "자리비움 동안은 근무시간에 들어가지 않아요.",
      "새벽 6시 전 기록은 전날 근무로 처리돼요.",
    ],
  },
  "/leave": {
    title: "휴가",
    does: [
      "연차(1년에 받는 유급 휴가)의 부여·사용·잔여 일수를 봐요.",
      "'+ 휴가 신청'을 하면 전자결재로 자동 상신돼요.",
      "일수는 주말·공휴일을 빼고 자동 계산돼요.",
      "대기 중이거나 시작 전인 승인 휴가는 취소할 수 있어요.",
    ],
    tips: [
      "병가·공가·학회·출장은 연차에서 차감되지 않아요.",
      "대기 중 신청도 잔여에서 빠지고, 잔여를 넘으면 신청이 막혀요.",
    ],
  },
  "/att-admin": {
    title: "근태 관리",
    does: [
      "구성원 근태 현황과 오늘 휴가자를 봐요.",
      "출퇴근 정정 요청을 승인·반려해요.",
      "근태를 직접 보정하고 변경 전·후 이력을 남겨요.",
      "구성원별 연차를 조정하거나 연도 초기화를 해요.",
    ],
    tips: [
      "본인이 올린 정정 요청은 다른 관리자가 처리해야 해요.",
    ],
  },
  "/members": {
    title: "구성원",
    does: [
      "연구실 구성원 목록과 연락처·소속을 검색해요.",
      "관리자는 '+ 구성원 추가'로 계정과 임시 비밀번호를 만들어요.",
      "퇴실자는 비활성화하고 결재 등 남은 일을 인계해요.",
    ],
    tips: [
      "임시 비밀번호는 만들 때 한 번만 보여요. 바로 전달하세요.",
    ],
  },
  "/philosophy": {
    title: "지도 철학",
    does: [
      "교수가 승인한 연구·교육·실무 지도 지침을 읽어요.",
      "교수는 AI 인터뷰로 철학을 정리해 지침으로 승인해요.",
      "승인된 지침이 AI 멘토가 학생을 도울 때의 기준이 돼요.",
    ],
  },
  "/coaching": {
    title: "지도 현황",
    does: [
      "학생별 지연 업무·정체 업무·기한 준수율을 봐요.",
      "챙겨야 할 순서대로 학생을 정렬해 보여 줘요.",
    ],
    tips: [
      "표본이 적은 학생은 기한 준수율을 '표본 부족'으로 표시해요.",
    ],
  },
  "/admin": {
    title: "환경설정",
    does: [
      "휴가 종류·공휴일·비목 등 연구실 기준값(마스터데이터)을 고쳐요.",
      "결재 문서유형·양식과 예약 자원 목록을 관리해요.",
      "엑셀 시트에서 과제·실적 등을 한 번에 가져와요.",
    ],
    tips: [
      "브랜딩·AI 멘토·백업·권한표 탭은 시스템관리자만 보여요.",
    ],
  },
  "/audit": {
    title: "감사로그",
    does: [
      "누가 언제 무엇을 바꿨는지 기록을 기간·서비스별로 봐요.",
      "구성원이 권한·입력 규칙에 막힌 곳을 집계해 보여 줘요.",
    ],
  },
  "/mypage": {
    title: "마이페이지",
    does: [
      "연락처·학번·인건비 계좌 등 내 정보를 입력·수정해요.",
      "비밀번호를 바꿔요(8자 이상).",
      "딥워크 시간을 켜면 그 시간엔 알림이 뜨지 않아요.",
      "Claude 앱 연결 주소를 복사하고 연결을 끊을 수 있어요.",
    ],
    tips: [
      "이메일은 로그인 ID라 바꿀 수 없어요.",
      "비밀번호를 바꾸면 다른 기기의 로그인이 끊겨요.",
    ],
  },
};

export const TOUR_STEPS: Record<"student" | "prof" | "staff", { target: string; title: string; body: string }[]> = {
  student: [
    { target: "", title: "LabMate에 오신 것을 환영해요", body: "연구실 업무를 한곳에서 해요. 매일 쓰는 메뉴부터 짧게 둘러볼게요." },
    { target: 'aside a[href="/attendance"]', title: "출퇴근", body: "출근·퇴근 체크를 눌러요. 잘못 찍은 날은 정정 요청을 올려요." },
    { target: 'aside a[href="/daily"]', title: "업무일지", body: "오늘 할 일을 적고 체크해요. 주간·월간 보고서 초안도 만들어 줘요." },
    { target: 'aside a[href="/notes"]', title: "연구노트", body: "연구 기록을 남기고 '제출(잠금)'하면 지도교수가 확인해요." },
    { target: 'aside a[href="/approvals"]', title: "전자결재", body: "보고·품의를 기안해 상신해요. 결재가 시작되면 수정할 수 없어요." },
    { target: 'aside a[href="/leave"]', title: "휴가", body: "잔여 연차를 보고 휴가를 신청해요. 신청하면 결재로 자동 상신돼요." },
    { target: 'aside a[href="/notices"]', title: "공지사항", body: "새 공지를 읽고 '확인했습니다'를 눌러 주세요." },
    { target: '[data-testid="notif-bell"]', title: "알림", body: "결재 요청·공지·노트 확인 같은 새 소식이 여기 쌓여요." },
    { target: '[data-testid="global-search-open"]', title: "전체 검색", body: "Ctrl+K로 과제·노트·공지 등을 한 번에 찾을 수 있어요." },
    { target: '[data-testid="guide-toggle"]', title: "화면 안내", body: "어느 화면이든 ? 를 누르면 그 화면에서 하는 일과 주의할 점이 나와요." },
  ],
  prof: [
    { target: "", title: "LabMate에 오신 것을 환영합니다", body: "연구실 현황 확인과 결재·지도를 한곳에서 하실 수 있어요." },
    { target: 'aside a[href="/approvals"]', title: "전자결재", body: "수신함에서 내 차례 문서를 승인·반려해요. 휴가 신청도 여기로 와요." },
    { target: 'aside a[href="/notes"]', title: "연구노트 확인", body: "학생이 제출한 노트를 열어 '확인'하면 잠겨 기록으로 남아요." },
    { target: 'aside a[href="/publications"]', title: "실적 확인", body: "학생이 등록한 실적을 '확인'해야 과제 성과에 집계돼요." },
    { target: 'aside a[href="/att-admin"]', title: "근태 관리", body: "구성원 근태와 오늘 휴가자를 보고 출퇴근 정정 요청을 처리해요." },
    { target: 'aside a[href="/coaching"]', title: "지도 현황", body: "학생별 지연·정체 업무와 기한 준수율로 챙길 사람을 찾아요." },
    { target: 'aside a[href="/philosophy"]', title: "지도 철학", body: "AI 인터뷰로 지도 지침을 만들고 승인하면 멘토링 기준이 돼요." },
    { target: 'aside a[href="/budget"]', title: "예산", body: "과제·연차별 비목 편성과 집행 잔액을 확인해요." },
    { target: '[data-testid="notif-bell"]', title: "알림", body: "결재 요청·노트 제출·실적 등록 소식이 여기 모여요." },
    { target: '[data-testid="guide-toggle"]', title: "화면 안내", body: "어느 화면이든 ? 를 누르면 그 화면에서 하는 일과 주의할 점이 나와요." },
  ],
  staff: [
    { target: "", title: "LabMate에 오신 것을 환영해요", body: "근태·결재·연구비 행정을 한곳에서 처리해요. 주요 메뉴를 둘러볼게요." },
    { target: 'aside a[href="/attendance"]', title: "출퇴근", body: "행정도 근태 기록 대상이에요. 출근·퇴근 체크를 눌러 주세요." },
    { target: 'aside a[href="/approvals"]', title: "전자결재", body: "결재선에 들어온 문서를 승인·반려하고, 부재 시 대결자를 정해요." },
    { target: 'aside a[href="/expenses"]', title: "연구비집행", body: "집행을 등록해요. 승인된 품의는 '작성중' 초안으로 들어와요." },
    { target: 'aside a[href="/budget"]', title: "예산", body: "과제·연차별 비목을 편성하고 이월·정산을 처리해요." },
    { target: 'aside a[href="/payroll"]', title: "학생인건비", body: "참여율을 편성하면 월별 명세가 생기고, 지급확정을 해요." },
    { target: 'aside a[href="/att-admin"]', title: "근태 관리", body: "정정 요청 처리, 근태 직접 보정, 연차 조정을 해요." },
    { target: 'aside a[href="/admin"]', title: "환경설정", body: "휴가 종류·공휴일·비목 같은 연구실 기준값을 관리해요." },
    { target: '[data-testid="notif-bell"]', title: "알림", body: "결재 요청과 처리할 일이 생기면 여기에 표시돼요." },
    { target: '[data-testid="guide-toggle"]', title: "화면 안내", body: "어느 화면이든 ? 를 누르면 그 화면에서 하는 일과 주의할 점이 나와요." },
  ],
};

export const CHECKLIST: Record<"student" | "prof" | "staff", { id: string; label: string; to: string; how: string }[]> = {
  student: [
    {
      id: "profile",
      label: "내 정보 채우기",
      to: "/mypage",
      how: "'수정'을 눌러 연락처·학번·인건비 계좌를 입력하고 저장해요.",
    },
    // done: GET /api/members/me → phone, student_id, bank_account 가 모두 비어 있지 않음
    {
      id: "checkin",
      label: "첫 출근 체크",
      to: "/attendance",
      how: "'출근 체크' 버튼을 누르고, 퇴근할 때 '퇴근 체크'를 눌러요.",
    },
    // done: GET /api/attendance/attendance/me → 레코드가 1건 이상(check_in 값 있음)
    {
      id: "daily",
      label: "업무일지 한 줄 쓰기",
      to: "/daily",
      how: "오늘 할 일을 적고 '추가', 끝나면 체크해요.",
    },
    // done: GET /api/projects/dailylogs?start=<가입일>&end=<오늘> → 1건 이상 (기간 없이 부르면 오늘만 반환)
    {
      id: "notices",
      label: "공지 모두 확인",
      to: "/notices",
      how: "공지를 열어 '이 공지를 확인했습니다'를 눌러요.",
    },
    // done: GET /api/boards/notices → (target_user_ids 비었거나 내 id 포함) 공지 중 acked_user_ids 에 내 id 없는 것이 0건 (대시보드 '미확인 공지'와 같은 계산)
    {
      id: "note",
      label: "연구노트 첫 페이지 만들기",
      to: "/notes",
      how: "'+ 새 페이지'로 노트를 만들고 과제를 연결해요.",
    },
    // done: GET /api/projects/notes → owner_id == 내 id 인 노트 1건 이상
    {
      id: "goal",
      label: "이번 분기 목표 세우기",
      to: "/goals",
      how: "'+ 목표 추가' 후 숫자로 된 결과지표를 하나 이상 넣어요.",
    },
    // done: GET /api/projects/objectives?period=<YYYY>-<Q>분기 → 1건 이상(학생에겐 본인 것만 옴), key_results 1개 이상이면 더 확실
    {
      id: "leave",
      label: "내 연차 확인하기",
      to: "/leave",
      how: "부여·사용·잔여 일수를 보고 휴가 신청 방법을 익혀요.",
    },
    // done: visit
  ],
  prof: [
    {
      id: "inbox",
      label: "결재 수신함 비우기",
      to: "/approvals",
      how: "결재 수신함에서 내 차례 문서를 승인하거나 반려해요.",
    },
    // done: GET /api/boards/approvals/inbox → status == "진행" 이고 첫 미결재 step 의 uid == 내 id 인 문서 0건 (대시보드 myTurn 과 같은 계산)
    {
      id: "notes-confirm",
      label: "제출된 연구노트 확인",
      to: "/notes",
      how: "공유 연구노트에서 '제출됨' 노트를 열어 '확인'을 눌러요.",
    },
    // done: GET /api/projects/notes → locked_at 있고 locked_by == owner_id 이며 owner_id != 내 id 인 노트(제출 후 미확인) 0건
    {
      id: "pubs-confirm",
      label: "실적 확인 대기 처리",
      to: "/publications",
      how: "'확인 대기' 필터로 모아 실적을 열고 '확인'을 눌러요.",
    },
    // done: GET /api/projects/publications → confirmed == false 인 실적 0건
    {
      id: "att-requests",
      label: "출퇴근 정정 요청 처리",
      to: "/att-admin",
      how: "'출퇴근 시간 정정 요청'에서 대기 건을 승인·반려해요.",
    },
    // done: GET /api/attendance/attendance/correct-requests → status == "대기" 이고 uid != 내 id 인 요청 0건 (교수·행정은 전체 반환)
    {
      id: "philosophy",
      label: "지도 지침 하나 승인하기",
      to: "/philosophy",
      how: "'인터뷰 시작'으로 답하고 정리된 초안을 반영(승인)해요.",
    },
    // done: GET /api/mentor/philosophy/principles → approved == true 인 지침 1건 이상
    {
      id: "coaching",
      label: "지도 현황 살펴보기",
      to: "/coaching",
      how: "지연·정체 업무가 많은 학생부터 확인해요.",
    },
    // done: visit
  ],
  staff: [
    {
      id: "profile",
      label: "내 정보 채우기",
      to: "/mypage",
      how: "'수정'을 눌러 연락처 등 내 정보를 입력하고 저장해요.",
    },
    // done: GET /api/members/me → phone 이 비어 있지 않음
    {
      id: "checkin",
      label: "첫 출근 체크",
      to: "/attendance",
      how: "'출근 체크'를 누르고 퇴근할 때 '퇴근 체크'를 눌러요.",
    },
    // done: GET /api/attendance/attendance/me → 레코드 1건 이상
    {
      id: "inbox",
      label: "결재 수신함 확인",
      to: "/approvals",
      how: "내 차례 문서를 승인·반려하고, 필요하면 부재 설정을 해 둬요.",
    },
    // done: GET /api/boards/approvals/inbox → status == "진행" 이고 첫 미결재 step 의 uid == 내 id 인 문서 0건
    {
      id: "att-requests",
      label: "출퇴근 정정 요청 처리",
      to: "/att-admin",
      how: "대기 중인 정정 요청을 승인·반려해요.",
    },
    // done: GET /api/attendance/attendance/correct-requests → status == "대기" 이고 uid != 내 id 인 요청 0건
    {
      id: "budget",
      label: "과제별 예산 편성 확인",
      to: "/budget",
      how: "과제와 연차를 골라 비목별 편성과 잔액을 확인해요.",
    },
    // done: visit
    {
      id: "expenses",
      label: "연구비 집행 흐름 익히기",
      to: "/expenses",
      how: "승인된 품의 초안을 확인하거나 '+ 집행 등록'을 해 봐요.",
    },
    // done: visit
    {
      id: "master",
      label: "휴가 종류·공휴일 점검",
      to: "/admin",
      how: "마스터데이터 탭에서 휴가 종류·공휴일·연 부여 연차를 확인해요.",
    },
    // done: visit
  ],
};
