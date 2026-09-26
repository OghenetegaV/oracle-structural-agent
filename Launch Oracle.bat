@echo off
title Oracle Studio
cd /d "%~dp0"
python -m oracle.studio
if errorlevel 1 pause
