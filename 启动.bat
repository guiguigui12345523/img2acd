@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ============================================
echo   图片 - AutoCAD 操作步骤 - DWG/DWT
echo ============================================
echo.

set "PY="
for %%P in (py.exe) do if exist "%%~$PATH:P" set "PY=py -3"
if not defined PY (
  for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
    if exist "%%~D\python.exe" set "PY=%%~D\python.exe"
  )
)
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo [错误] 没找到 Python 3.10+，请先安装：https://www.python.org/downloads/
  pause & exit /b 1
)

echo 使用 Python: !PY!
"!PY!" -c "import sys;print('版本',sys.version.split()[0])"

echo.
echo 检查依赖…
"!PY!" -c "import PIL, numpy" 2>nul
if errorlevel 1 (
  echo   正在安装 Pillow / numpy …
  "!PY!" -m pip install --quiet --disable-pip-version-check pillow numpy
  if errorlevel 1 (
    echo   [错误] 依赖安装失败，请手动执行：!PY! -m pip install pillow numpy
    pause & exit /b 1
  )
)
"!PY!" -c "import win32com.client" 2>nul
if errorlevel 1 (
  echo   提示：没装 pywin32（只影响 COM 通道，不影响主流程）
)

echo.
echo 自检环境…
"!PY!" -m img2acd.cli doctor
echo.

if "%~1"=="" (
  echo 打开界面…
  "!PY!" run_app.py
) else (
  echo 打开界面并载入：%~1
  "!PY!" run_app.py "%~1"
)

if errorlevel 1 pause
endlocal
