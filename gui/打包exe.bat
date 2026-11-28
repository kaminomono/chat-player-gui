@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title chatplayer操作面板 打包

REM 用法：
REM   - 直接雙擊：打包同資料夾的 gui.py
REM   - 或把其他 .py 拖到本檔上，打包該檔 (輸出檔名不變) 
REM 本檔以 Big5 (ANSI，code page 950) 儲存，繁中 Windows 的 cmd.exe 才能正確顯示中文。
REM 不要加 chcp 65001，也不要另存成 UTF-8；修改後請用記事本「另存新檔 > 編碼：ANSI」。
REM
REM 為了在不同電腦執行：
REM   - 虛擬環境與暫存檔放在各電腦本機的 %LOCALAPPDATA%\chatplayer_build，
REM     不放在 Y: 同步資料夾，避免 A 電腦建的 venv 被 B 電腦拿來用而失效，也不再同步大量暫存檔。
REM   - 記錄建立 venv 時的 Python 版本與安裝位置，換了 Python 就自動重建。
REM   - --icon / --add-data 一律用絕對位置，因為 --specpath 改到別處後相對位置就失效。

set "SRC=%~dp0gui.py"
if not "%~1"=="" set "SRC=%~f1"

set "EXE_NAME=chatplayer操作面板"
set "ICO=%~dp0neko33suki.ico"
set "OUTDIR=%~dp0"
REM pillow：修復分頁將過大的補圖縮小成 YouTube 原尺寸
REM tkinterdnd2：拖曳加入檔案，--collect-all 帶入它的 tkdnd 函式庫
set "DEPS=pyinstaller certifi pillow tkinterdnd2"

set "WORK=%LOCALAPPDATA%\chatplayer_build"
set "VENV=%WORK%\venv"
set "VPY=%VENV%\Scripts\python.exe"
set "STAMP=%VENV%\py_stamp.txt"
set "TMPB=%WORK%\tmp"

if not exist "%SRC%" goto :err_nofile
for %%A in ("%SRC%") do set "SRC_NAME=%%~nxA"
if /i not "%~x1"=="" if /i not "%~x1"==".py" goto :err_ext
if not exist "%ICO%" goto :err_ico

REM ---- 找 Python (優先用 py 啟動器，再試 python；Microsoft Store 的假 python 自動排除) ----
set "PY="
for %%C in ("py -3" python) do if not defined PY %%~C -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul && set "PY=%%~C"
if not defined PY goto :err_python

REM ---- 檢查 venv 是否可用，且與目前的 Python 相符 ----
set "CUR="
for /f "delims=" %%V in ('%PY% -c "import sys; print(sys.version.split()[0], sys.base_prefix)"') do set "CUR=%%V"
set "OLD="
if exist "%STAMP%" set /p "OLD=" < "%STAMP%"
"%VPY%" -c "import sys" >nul 2>nul
if errorlevel 1 goto :need_venv
if not "%OLD%"=="%CUR%" goto :need_venv
goto :venv_ok

:need_venv
call :make_venv
if errorlevel 1 goto :err_venv

:venv_ok
REM GUI 需要 tkinter，必須是安裝 Python 時有勾選 tcl/tk 的版本。
"%VPY%" -c "import tkinter" >nul 2>nul
if errorlevel 1 goto :err_tk

echo.
echo 正在安裝打包所需的套件...
"%VPY%" -m pip install --disable-pip-version-check --upgrade %DEPS% && goto :build
echo [警告] 安裝失敗，改為不使用快取再試一次...
"%VPY%" -m pip install --disable-pip-version-check --no-cache-dir --upgrade %DEPS% || goto :err_pip

:build
echo.
echo 正在將 %SRC_NAME% 打包成 %EXE_NAME%.exe，第一次需要較久時間...
if exist "%TMPB%" rmdir /s /q "%TMPB%" >nul 2>&1
"%VPY%" -m PyInstaller --onefile --noconsole --clean --noconfirm ^
  --icon "%ICO%" --add-data "%ICO%;." --collect-data certifi --collect-all tkinterdnd2 ^
  --name "%EXE_NAME%" ^
  --distpath "%TMPB%\dist" --workpath "%TMPB%\work" --specpath "%TMPB%" ^
  "%SRC%"
if errorlevel 1 goto :err_build
if not exist "%TMPB%\dist\%EXE_NAME%.exe" goto :err_build
move /Y "%TMPB%\dist\%EXE_NAME%.exe" "%OUTDIR%%EXE_NAME%.exe" >nul
if errorlevel 1 goto :err_move
rmdir /s /q "%TMPB%" >nul 2>&1
if exist "%OUTDIR%__pycache__" rmdir /s /q "%OUTDIR%__pycache__" >nul 2>&1
REM 清掉舊版 bat 留在原地的 build / dist / spec
if exist "%OUTDIR%build" rmdir /s /q "%OUTDIR%build" >nul 2>&1
if exist "%OUTDIR%dist" rmdir /s /q "%OUTDIR%dist" >nul 2>&1
if exist "%OUTDIR%%EXE_NAME%.spec" del "%OUTDIR%%EXE_NAME%.spec" >nul 2>&1
echo.
echo 打包完成：%OUTDIR%%EXE_NAME%.exe
echo 執行時同資料夾需要 chatplayer.exe，缺少時可在程式內按「下載最新版」。
goto :end

:make_venv
if exist "%VENV%" rmdir /s /q "%VENV%" >nul 2>&1
echo 正在建立打包用的虛擬環境：%VENV%，每台電腦只需要第一次...
if not exist "%WORK%" mkdir "%WORK%" >nul 2>&1
%PY% -m venv "%VENV%"
if errorlevel 1 exit /b 1
"%VPY%" -m pip install --disable-pip-version-check --upgrade pip setuptools wheel >nul 2>&1
> "%STAMP%" echo %CUR%
exit /b 0

:err_nofile
echo [錯誤] 找不到檔案：%SRC%
goto :fail
:err_ext
echo [錯誤] 這不是 .py 檔案：%SRC_NAME%
goto :fail
:err_ico
echo [錯誤] 找不到圖示檔：%ICO%
goto :fail
:err_python
echo [錯誤] 找不到 Python 3.10 以上的版本。
echo 請到 https://www.python.org/downloads/ 安裝，並勾選 "Add python.exe to PATH"。
goto :fail
:err_venv
echo [錯誤] 無法建立虛擬環境：%VENV%
echo 請刪除該資料夾後再試一次。
goto :fail
:err_tk
echo [錯誤] 目前的 Python 沒有 tkinter，無法打包圖形介面程式。
echo 請重新執行 Python 安裝程式，選擇 Modify，勾選 "tcl/tk and IDLE" 後完成安裝，
echo 再刪除 %VENV% 資料夾並重新執行本檔案。
goto :fail
:err_pip
echo [錯誤] 套件安裝失敗，請檢查網路連線。
goto :fail
:err_build
echo [錯誤] PyInstaller 打包失敗，請往上捲動查看錯誤訊息。
goto :fail
:err_move
echo [錯誤] 無法寫入 %OUTDIR%%EXE_NAME%.exe。如果程式正在執行，請先關閉再試一次。
goto :fail

:fail
echo.
echo 打包失敗。
pause
exit /b 1

:end
echo.
pause
