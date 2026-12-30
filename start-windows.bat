@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"

set FORCE_REBUILD=0
set DOCKER_BUILDKIT=1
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

set MEM_BYTES=
for /f "tokens=*" %%m in ('docker info --format "{{.MemTotal}}" 2^>nul') do set MEM_BYTES=%%m
if defined MEM_BYTES (
    set MEM_MB=!MEM_BYTES:~0,-6!
    if defined MEM_MB if !MEM_MB! LSS 3800 (
        echo [CANH BAO] Docker/WSL2 chi duoc cap ~!MEM_MB! MB RAM ^(nen dat toi thieu 6GB^).
        echo           Neu build Flutter/Android bi cham hoac treo, hay them vao "%USERPROFILE%\.wslconfig":
        echo             [wsl2]
        echo             memory=6GB
        echo             processors=4
        echo           Sau do Restart Docker Desktop roi chay lai start-windows.bat.
        echo.
    )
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

set MISSING_ALL=
if "!FORCE_REBUILD!"=="1" (
    set MISSING_ALL=codex antigravity claude sandbox sandbox-node sandbox-qa sandbox-flutter
) else (
    docker image inspect ai-orchestrator-codex:latest >nul 2>&1 || set MISSING_ALL=!MISSING_ALL! codex
    docker image inspect ai-orchestrator-antigravity:latest >nul 2>&1 || set MISSING_ALL=!MISSING_ALL! antigravity
    docker image inspect ai-orchestrator-claude:latest >nul 2>&1 || set MISSING_ALL=!MISSING_ALL! claude
    docker image inspect ai-orchestrator-sandbox:latest >nul 2>&1 || set MISSING_ALL=!MISSING_ALL! sandbox
    docker image inspect ai-orchestrator-sandbox-node:latest >nul 2>&1 || set MISSING_ALL=!MISSING_ALL! sandbox-node
    docker image inspect ai-orchestrator-sandbox-qa:latest >nul 2>&1 || set MISSING_ALL=!MISSING_ALL! sandbox-qa
    docker image inspect ai-orchestrator-sandbox-flutter:latest >nul 2>&1 || set MISSING_ALL=!MISSING_ALL! sandbox-flutter
)

if defined MISSING_ALL (
    echo [0/3] Lan chay dau / Rebuild: dang build song song cac anh Worker, Web, QA ^& Mobile:!MISSING_ALL!...
    docker compose --profile images --profile mobile build !MISSING_ALL!
    if errorlevel 1 (
        echo.
        echo [LOI] Khong the build anh Worker/Web/QA/Mobile Sandbox. Kiem tra ket noi mang va chay lai.
        echo Cua so nay KHONG tu dong tat. Nhan phim bat ky hoac nut X de dong.
        pause
        exit /b 1
    )
) else (
    echo [0/3] Da co san du 7 anh Worker, Web, QA ^& Mobile Sandbox cuc bo ^(bo qua buoc tai/build^).
)

docker image inspect ai-orchestrator-sandbox-flutter:latest >nul 2>&1
if not errorlevel 1 (
    echo [0b/3] Dong bo Flutter SDK volume dung chung cho tat ca Worker ^(nhanh, chi seed 1 lan^)...
    docker volume create ai-orchestrator-flutter-sdk >nul 2>&1
    docker volume create ai-orchestrator-flutter-cache >nul 2>&1
    docker run --rm --network none --user 1000 -v ai-orchestrator-flutter-sdk:/dst-sdk -v ai-orchestrator-flutter-cache:/dst-cache ai-orchestrator-sandbox-flutter:latest /bin/sh -lc "if [ ! -x /dst-sdk/bin/flutter ]; then cp -a /sdks/flutter/. /dst-sdk/; fi; if [ ! -d /dst-cache/pub-cache ]; then cp -an /opt/flutter_seed_cache/. /dst-cache/ 2>/dev/null || true; fi"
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
