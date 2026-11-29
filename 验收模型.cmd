@echo off
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
cd /d "%~dp0"
if not exist ".venv314\Scripts\python.exe" (
  echo 请先双击“打开圆桌.cmd”完成本机安装。
  pause
  exit /b 1
)
echo 1. 当前主连接
echo 2. DeepSeek
echo 3. Kimi
echo 4. 千问
set "verify_provider="
choice /C 1234 /N /M "选择要验收的模型连接 [1-4]："
if errorlevel 5 exit /b 1
if not errorlevel 1 exit /b 1
if errorlevel 4 (set "verify_provider=--provider qwen") else if errorlevel 3 (set "verify_provider=--provider kimi") else if errorlevel 2 (set "verify_provider=--provider deepseek")
".venv314\Scripts\python.exe" -u manage.py verify_model %verify_provider% --interactive
echo.
pause
