@echo off
chcp 65001 >nul
cd /d %~dp0
set PYTHONUTF8=1
set MODE=%1
set "PYTHON=py"
%PYTHON% --version >nul 2>&1 || set "PYTHON=python"

echo [1/4] 安装依赖...
%PYTHON% -m pip install -r requirements-dev.txt --quiet || goto :fail

if not exist "vendor\chrome-headless-shell\chrome-headless-shell.exe" (
  echo [1.5/4] 获取随包 Chromium...
  powershell -NoProfile -ExecutionPolicy Bypass -File tools\fetch_browser_runtime.ps1 || goto :fail
)

echo [2/4] 生成图标...
if not exist app.ico %PYTHON% tools\make_icon.py || goto :fail

if /i "%MODE%"=="onedir" goto :onedir

echo [3/4] 打包单文件 exe...
set CX_RT=.
%PYTHON% -m PyInstaller --noconfirm --clean CxStudy.spec || goto :fail
set TARGET=dist\CxStudy.exe
set RUN_DIR=dist
set EXE_NAME=CxStudy.exe
goto :verify

:onedir
echo [3/4] 打包目录版...
set CX_ONEDIR=1
%PYTHON% -m PyInstaller --noconfirm --clean --workpath build-dir CxStudy.spec || goto :fail
set TARGET=dist\CxStudy\CxStudy.exe
set RUN_DIR=dist\CxStudy
set EXE_NAME=CxStudy.exe
powershell -NoProfile -Command "Compress-Archive -Path 'dist\CxStudy\*' -DestinationPath 'dist\CxStudy-目录版.zip' -Force"

:verify
if not exist "%TARGET%" goto :fail

echo [4/4] 自检（会闪过一个窗口并自动退出）...
pushd "%RUN_DIR%"
if exist smoke_report.json del /q smoke_report.json
if exist smoke_trace.txt del /q smoke_trace.txt
start "" /wait "%EXE_NAME%" --smoke
if errorlevel 1 goto :smoke_fail
if not exist smoke_report.json goto :smoke_fail
type smoke_report.json
popd

echo.
echo 构建完成：%TARGET%
echo 数据目录会生成在 exe 同级的 data\ 下。
goto :eof

:smoke_fail
if exist smoke_trace.txt type smoke_trace.txt
popd
echo.
echo 打包产物启动自检失败。
goto :fail

:fail
echo.
echo 构建失败，请查看上方日志。
pause
