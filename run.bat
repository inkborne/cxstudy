@echo off
chcp 65001 >nul
cd /d %~dp0
set PYTHONUTF8=1
set "PYTHON=py"
%PYTHON% --version >nul 2>&1 || set "PYTHON=python"
%PYTHON% main.py
if errorlevel 1 pause
