@echo off
chcp 65001 >nul
set "REPO_DIR=%~dp0.."
for %%I in ("%REPO_DIR%") do set "REPO_DIR=%%~fI"
set "STARTUP_VBS=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\AtCoderCoachServer.vbs"

(
echo Set shell = CreateObject^("WScript.Shell"^)
echo shell.CurrentDirectory = "%REPO_DIR%"
echo shell.Run "py scripts\server.py --port 8000", 0, False
) > "%STARTUP_VBS%"

echo [OK] Windows スタートアップへ登録しました:
echo      %STARTUP_VBS%
echo.
echo 今すぐバックグラウンドでサーバーを起動します...
wscript //nologo "%STARTUP_VBS%"
echo [OK] 完了しました（次回PC起動時からは自動で常駐します）。
pause
