@echo off
title Light Novel Translator - PT-BR
echo ==============================================
echo   Advanced Light Novel Translator starting...
echo ==============================================
echo.

:: Move into the inner project directory containing the code
cd /d "%~dp0NovelTranslator-PT-BR-feature-download-pdf-weasyprint"

:: Activate virtual environment
if not exist "venv" (
    echo [ERROR] Virtual environment 'venv' not found. Please run the setup commands in rodar.txt first.
    pause
    exit /b
)

echo Activating virtual environment...
call .\venv\Scripts\activate

:: Open the browser in a separate process
echo Opening browser at http://127.0.0.1:5000...
start "" http://127.0.0.1:5000

:: Start the app
echo Starting the web server...
python app.py
pause
