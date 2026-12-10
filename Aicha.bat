@echo off
title Aicha
cd /d "%~dp0"
python aicha.py %*
if errorlevel 1 pause
