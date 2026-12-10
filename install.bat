@echo off
title Aicha - install
cd /d "%~dp0"
echo ==========================================================
echo   Installing Aicha v4
echo   Each part installs separately, so one failure will not
echo   stop the others. Ollama must be installed: https://ollama.com
echo ==========================================================
echo.
echo [1/7] Brain connector + microphone
python -m pip install --upgrade ollama sounddevice numpy SpeechRecognition
echo.
echo [2/7] Her offline voice engine
python -m pip install --upgrade sherpa-onnx==1.13.5
echo.
echo [3/7] Gmail + Google Classroom + Google Calendar (optional)
python -m pip install --upgrade google-api-python-client google-auth-oauthlib google-auth-httplib2
echo.
echo [4/7] Offline speech recognition (her private ears)
python -m pip install --upgrade faster-whisper
echo.
echo [5/7] Window and tray icon
python -m pip install --upgrade pystray pillow
echo.
echo [6/7] Reading PDF course files
python -m pip install --upgrade pypdf
echo.
echo [7/7] Phone notifications (optional)
python -m pip install --upgrade pywebpush
echo.
echo ==========================================================
echo   Done. Double-click Aicha.bat. The first start downloads
echo   her model (about 3.3 GB) and her voice.
echo ==========================================================
pause
