@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [HATA] .venv ortamı bulunamadı. Lütfen önce README.md içindeki kurulum adımlarını uygulayın.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -m app.main %*
endlocal
