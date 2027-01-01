@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0"
cd /d "%ROOT%"

where python >nul 2>&1
if errorlevel 1 (
    echo [오류] Python이 설치되어 있지 않거나 PATH에 없습니다.
    echo https://www.python.org/downloads/ 에서 설치할 때 'Add Python to PATH'를 체크하세요.
    pause
    exit /b 1
)

echo [1/2] discord.py 설치 중...
python -m pip install -r requirements.txt
if errorlevel 1 (
    echo [오류] 패키지 설치 실패
    pause
    exit /b 1
)

if not exist "%ROOT%config.json" (
    copy /Y "%ROOT%config.example.json" "%ROOT%config.json" >nul
    echo [2/2] config.json 생성 완료! 토큰과 본인 Discord User ID를 입력해 주세요.
    start "" notepad "%ROOT%config.json"
) else (
    echo [2/2] 기존 config.json을 유지했습니다.
)

echo.
echo 준비 완료! 설정 저장 후 run_bot_console.bat(테스트) 또는 register_autostart.bat(24시간 자동 실행)을 실행하세요.
pause
endlocal
