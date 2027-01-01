@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0"
set "TASK_NAME=AetherTD_DiscordBot"
set "BAT_PATH=%ROOT%run_bot_hidden.bat"

schtasks /create /tn "%TASK_NAME%" /tr "\"%BAT_PATH%\"" /sc onlogon /f
if errorlevel 1 (
    echo [오류] 작업 스케줄러 등록 실패. 우클릭 → 관리자 권한으로 실행해 보세요.
    pause
    exit /b 1
)

schtasks /run /tn "%TASK_NAME%"
echo [완료] 로그인 시 창 없이 자동 실행 등록 및 즉시 시작되었습니다: %TASK_NAME%
echo (팁: 작업 스케줄러에서 '설정' 탭의 '작업이 실패하면 다시 시작'을 켜면 튕겨도 자동 복구됩니다.)
pause
endlocal
