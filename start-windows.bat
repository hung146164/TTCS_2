@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"

set FORCE_REBUILD=0
if /i "%~1"=="--rebuild" set FORCE_REBUILD=1

echo ============================================================
echo   AI ORCHESTRATOR - KHOI CHAY NHANH 1-CLICK (WINDOWS)
echo ============================================================
echo.

where docker >nul 2>&1
if errorlevel 1 (
    echo [LOI] May chua cai Docker Desktop^^!
    echo Hay tai va cai Docker Desktop tai: https://www.docker.com/products/docker-desktop/
    echo.
    echo Cua so nay KHONG tu dong tat. Nhan phim bat ky hoac nut X de dong.
    pause
    exit /b 1
)

docker info >nul 2>&1
if errorlevel 1 (
    echo [LOI] Docker Desktop chua duoc mo^^!
    echo Hay mo ung dung Docker Desktop, doi bieu tuong ca voi xanh len roi chay lai file nay.
    echo.
    echo Cua so nay KHONG tu dong tat. Nhan phim bat ky hoac nut X de dong.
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

set MISSING_CORE=
if "!FORCE_REBUILD!"=="1" (
    set MISSING_CORE=codex antigravity claude sandbox sandbox-node sandbox-qa
) else (
    docker image inspect ai-orchestrator-codex:latest >nul 2>&1 || set MISSING_CORE=!MISSING_CORE! codex
    docker image inspect ai-orchestrator-antigravity:latest >nul 2>&1 || set MISSING_CORE=!MISSING_CORE! antigravity
    docker image inspect ai-orchestrator-claude:latest >nul 2>&1 || set MISSING_CORE=!MISSING_CORE! claude
    docker image inspect ai-orchestrator-sandbox:latest >nul 2>&1 || set MISSING_CORE=!MISSING_CORE! sandbox
    docker image inspect ai-orchestrator-sandbox-node:latest >nul 2>&1 || set MISSING_CORE=!MISSING_CORE! sandbox-node
    docker image inspect ai-orchestrator-sandbox-qa:latest >nul 2>&1 || set MISSING_CORE=!MISSING_CORE! sandbox-qa
)

if defined MISSING_CORE (
    echo [0/3] Lan chay dau / Rebuild: dang build anh CLI Worker, Web ^& QA Sandbox:!MISSING_CORE!...
    docker compose --profile images build !MISSING_CORE!
    if errorlevel 1 (
        echo.
        echo [LOI] Khong the build anh Worker/Web/QA Sandbox. Kiem tra ket noi mang va chay lai.
        echo Cua so nay KHONG tu dong tat. Nhan phim bat ky hoac nut X de dong.
        pause
        exit /b 1
    )
) else (
    echo [0/3] Da co san anh Worker, Web ^& QA Sandbox cuc bo ^(bo qua buoc tai/build^).
)

set MISSING_MOBILE=
if "!FORCE_REBUILD!"=="1" (
    set MISSING_MOBILE=sandbox-flutter
) else (
    docker image inspect ai-orchestrator-sandbox-flutter:latest >nul 2>&1 || set MISSING_MOBILE=sandbox-flutter
)

if defined MISSING_MOBILE (
    echo [0b/3] Lan chay dau / Rebuild: dang build anh Sandbox Mobile/App ^(Flutter + Android SDK^)...
    docker compose --profile mobile build !MISSING_MOBILE!
    if errorlevel 1 (
        echo.
        echo [LOI] Khong the build anh Sandbox Mobile/App ^(sandbox-flutter^). Kiem tra ket noi mang va chay lai.
        echo Cua so nay KHONG tu dong tat. Nhan phim bat ky hoac nut X de dong.
        pause
        exit /b 1
    )
) else (
    echo [0b/3] Da co san anh Sandbox Mobile/App ^(sandbox-flutter^) cuc bo ^(bo qua buoc tai/build^).
)

set NEED_SVC_BUILD=!FORCE_REBUILD!
if "!NEED_SVC_BUILD!"=="0" (
    set HAS_WEB=
    set HAS_MGR=
    set HAS_PRX=
    for /f "tokens=*" %%i in ('docker compose images -q web 2^>nul') do set HAS_WEB=%%i
    for /f "tokens=*" %%i in ('docker compose images -q manager 2^>nul') do set HAS_MGR=%%i
    for /f "tokens=*" %%i in ('docker compose images -q docker-proxy 2^>nul') do set HAS_PRX=%%i
    if "!HAS_WEB!"=="" set NEED_SVC_BUILD=1
    if "!HAS_MGR!"=="" set NEED_SVC_BUILD=1
    if "!HAS_PRX!"=="" set NEED_SVC_BUILD=1
)

if "!NEED_SVC_BUILD!"=="1" (
    echo [1/3] Lan chay dau / Rebuild: dang build va khoi dong cac dich vu nen tang...
    docker compose up -d --build
) else (
    echo [1/3] Da co san image da luu cuc bo -^> khoi dong nhanh ^(khong tai/build lai^)...
    docker compose up -d
)

if errorlevel 1 (
    echo.
    echo [LOI] Khong the khoi dong Docker Compose. Kiem tra lai port %WEB_PORT% / 8060 hoac xem log tren.
    echo Cua so nay KHONG tu dong tat. Nhan phim bat ky hoac nut X de dong.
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
    echo ============================================================
    echo   BUILD SUCCESS^^! AI ORCHESTRATOR DA SAN SANG^^!
    echo ============================================================
    echo   - AI Orchestrator : http://127.0.0.1:%WEB_PORT%
    echo   - Worker Manager  : http://127.0.0.1:8060
    echo   - Tai lieu ^(/docs^): http://127.0.0.1:%WEB_PORT%/docs
    echo   - Lan sau bat lai : nhap dup start-windows.bat ^(~3 giay, khong tai lai^)
    echo   - Khi muon tat    : nhap dup stop-windows.bat ^(giu nguyen du lieu^)
    echo   - Khi cap nhat git: chay start-windows.bat --rebuild
    echo.
    echo Dang tu dong mo trinh duyet...
    start "" "http://127.0.0.1:%WEB_PORT%"
) else (
    echo [CANH BAO] Dich vu khoi dong hoi cham. Hay mo trinh duyet vao:
    echo   http://127.0.0.1:%WEB_PORT%
)
echo.
echo Cua so nay KHONG tu dong tat. Ban co the dong bang nut X hoac nhan phim bat ky.
pause
