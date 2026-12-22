@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================================
echo   AI ORCHESTRATOR - DUNG TOAN BO HE THONG (WINDOWS)
echo ============================================================

for /f "tokens=*" %%i in ('docker ps -q --filter "label=ai-orchestrator.managed"') do docker stop %%i >nul 2>&1
for /f "tokens=*" %%i in ('docker ps -q --filter "label=ai-orchestrator.sandbox"') do docker stop %%i >nul 2>&1
docker compose --profile images stop

echo.
echo Da dung sach toan bo container AI Orchestrator, Worker va Preview.
pause
