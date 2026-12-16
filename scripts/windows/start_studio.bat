@echo off
setlocal
for %%I in ("%~dp0..\..") do set "PROJECT_ROOT=%%~fI"
cd /d "%PROJECT_ROOT%"

if not exist "%PROJECT_ROOT%\.venv\Scripts\python.exe" (
    echo [HATA] .venv ortami bulunamadi. Lutfen once README.md icindeki kurulum adimlarini uygulayin.
    pause
    exit /b 1
)

"%PROJECT_ROOT%\.venv\Scripts\python.exe" -m app.launcher start %*
endlocal
