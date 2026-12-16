@echo off
setlocal
cd /d "%~dp0"
chcp 936 >nul
set "PY=C:\Users\22674\AppData\Local\Programs\Python\Python313\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" run.py record
echo.
echo 记录完成，结果在 docs\每日记录.csv
pause