AetherTD Discord 봇 브리지 설치 가이드
====================================

1. 디스코드 봇 만들기
   - https://discord.com/developers/applications 접속 → New Application 생성
   - 왼쪽 메뉴 [Bot] → Reset Token → 토큰 복사 (외부 공유 금지!)
   - (슬래시 명령어만 쓰므로 Message Content Intent 등 별도 권한 토글 불필요)
   - 왼쪽 메뉴 [OAuth2] → URL Generator → Scopes: bot, applications.commands 체크
     → 생성된 주소로 본인 개인 서버에 봇 초대

2. 본인 Discord User ID 확인
   - 디스코드 설정 → 고급 → 개발자 모드 켜기
   - 내 프로필 우클릭 → '사용자 ID 복사' (숫자)
   - (선택) 서버 ID도 복사해 guild_id에 넣으면 슬래시 명령어가 즉시 등록됩니다.

3. 설치 및 실행
   1) setup_bot.bat 실행 (discord.py 설치 + config.json 생성)
   2) 메모장이 열리면 bot_token, allowed_user_id, bg_user(기본 AetherBG) 입력 후 저장
   3) run_bot_console.bat 으로 먼저 정상 로그인되는지 테스트
   4) 문제 없으면 register_autostart.bat 실행 (로그인 시 창 없이 24시간 상주)

4. 사용 가능한 명령어
   - /상태 : 세션/앱/Roblox 3단계 상태, 맵, 웨이브, 전적, 메모리
   - /스샷 : 가상 데스크톱 화면 캡처 전송
   - /오토목록 : 메인 컴퓨터에 저장된 .atd 목록
   - /시작 [오토명] : 그냥 시작 또는 지정 오토 전송 후 시작(START_AUTO)
   - /일시정지 / /중지 / /긴급정지
   - /도크 / /로블록스재실행 / /가상앱켜기
   - /로그 [줄수] : 최근 로그 보기
