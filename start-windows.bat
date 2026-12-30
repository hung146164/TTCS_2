@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ============================================================
echo   AI ORCHESTRATOR - KHOI CHAY NHANH 1-CLICK (WINDOWS)
echo ============================================================
echo.

where docker >nul 2>&1
if errorlevel 1 (
    echo [LOI] May chua cai Docker Desktop!
    echo Hay tai va cai Docker Desktop tai: https://www.docker.com/products/docker-desktop/
    pause
    exit /b 1
)

docker info >nul 2>&1
if errorlevel 1 (
    echo [LOI] Docker Desktop chua duoc mo!
    echo Hay mo ung dung Docker Desktop, doi bieu tuong ca voi xanh len roi chay lai file nay.
    pause
    exit /b 1
)

if not exist ".env" (
    if exist ".env.example" (
        copy /y ".env.example" ".env" >nul
        echo [OK] Da tu tao tep .env tu .env.example
    )
)

if not exist "studio_vault\00_INBOX_THA_VAO_DAY" (
    mkdir "studio_vault\00_INBOX_THA_VAO_DAY" >nul 2>&1
)

if "%WEB_PORT%"=="" if exist ".env" (
    for /f "usebackq tokens=1,* delims==" %%A in (".env") do if /i "%%A"=="WEB_PORT" set WEB_PORT=%%B
)
if "%WEB_PORT%"=="" set WEB_PORT=8040

set NEED_BUILD=0
docker image inspect ai-orchestrator-codex:latest >nul 2>&1 || set NEED_BUILD=1
docker image inspect ai-orchestrator-antigravity:latest >nul 2>&1 || set NEED_BUILD=1
docker image inspect ai-orchestrator-sandbox:latest >nul 2>&1 || set NEED_BUILD=1
if "!NEED_BUILD!"=="1" (
    echo [0/3] Lan chay dau: dang tu dong build anh CLI Worker va Sandbox loi...
    docker compose --profile images build codex antigravity sandbox
    if errorlevel 1 (
        echo [LOI] Khong the build anh Worker/Sandbox. Kiem tra ket noi mang va chay lai.
        pause
        exit /b 1
    )
)

echo [1/3] Dang dung va khoi dong cac dich vu nen tang (Postgres, Orchestrator, Manager)...
docker compose up -d --build
if errorlevel 1 (
    echo [LOI] Khong the khoi dong Docker Compose. Chay kiem tra lai port %WEB_PORT% / 8060 hoac xem log tren.
    pause
    exit /b 1
)

echo [2/3] Dang cho Web Dashboard san sang tai http://127.0.0.1:%WEB_PORT% ...
set READY=0
for /L %%i in (1,1,45) do (
    curl.exe -fsS "http://127.0.0.1:%WEB_PORT%/api/health" >nul 2>&1
    if not errorlevel 1 (
        set READY=1
        goto :ready
    )
    timeout /t 2 /nobreak >nul
)

:ready
echo.
if "%READY%"=="1" (
    echo [3/3] HE THONG DA SAN SANG!
    echo   - AI Orchestrator : http://127.0.0.1:%WEB_PORT%
    echo   - Worker Manager  : http://127.0.0.1:8060
    echo   - Tai lieu (/docs): http://127.0.0.1:%WEB_PORT%/docs
    echo.
    echo Dang tu dong mo trinh duyet...
    start "" "http://127.0.0.1:%WEB_PORT%"
) else (
    echo [CANH BAO] Dich vu khoi dong hoi cham. Hay mo trinh duyet vao:
    echo   http://127.0.0.1:%WEB_PORT%
)
echo.
echo Ban co the dong cua so nay. Khi muon tat he thong, chay file stop-windows.bat.
pause
