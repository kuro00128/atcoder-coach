@echo off
set "REPO_DIR=%~dp0.."
for %%I in ("%REPO_DIR%") do set "REPO_DIR=%%~fI"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$repo = $env:REPO_DIR; $vbs = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup\AtCoderCoachServer.vbs'; $body = @'\r\nSet shell = CreateObject(\"WScript.Shell\")\r\nshell.CurrentDirectory = \"__REPO__\"\r\nshell.Run \"py scripts\server.py --port 8000\", 0, False\r\n'@.Replace('__REPO__', $repo); Set-Content -Path $vbs -Value $body -Encoding Unicode; Write-Host ('[OK] Startup registered: ' + $vbs) -ForegroundColor Green; Start-Process wscript.exe -ArgumentList ('//nologo', $vbs)"
pause
