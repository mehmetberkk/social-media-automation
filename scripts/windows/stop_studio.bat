@echo off
setlocal
for %%I in ("%~dp0..\..") do set "PROJECT_ROOT=%%~fI"
cd /d "%PROJECT_ROOT%"

if not exist "%PROJECT_ROOT%\.venv\Scripts\python.exe" (
    echo [HATA] .venv ortami bulunamadi: "%PROJECT_ROOT%"
    pause
    exit /b 1
)

"%PROJECT_ROOT%\.venv\Scripts\python.exe" -m app.launcher stop %*
endlocal
