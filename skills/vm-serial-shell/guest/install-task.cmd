@echo off
rem Installs pesh in a full Windows (not WinPE) as a scheduled task that starts at every boot as SYSTEM,
rem before anyone logs on. Run it as administrator inside the guest.
rem   install-task.cmd [folder with pesh.exe] [port]      defaults: this script's folder, COM1
rem Remove: schtasks /end /tn pesh & schtasks /delete /tn pesh /f & del "%ProgramData%\pesh\pesh.exe"
setlocal
set "SRC=%~1"
if "%SRC%"=="" set "SRC=%~dp0."
set "PORT=%~2"
if "%PORT%"=="" set "PORT=COM1"
set "DEST=%ProgramData%\pesh"

if not exist "%DEST%" mkdir "%DEST%"
copy /y "%SRC%\pesh.exe" "%DEST%\pesh.exe" >nul || (echo cannot copy "%SRC%\pesh.exe" & exit /b 1)
schtasks /create /f /tn pesh /ru SYSTEM /rl HIGHEST /sc ONSTART /tr "\"%DEST%\pesh.exe\" %PORT%" >nul || exit /b 1
rem schtasks gives every task a 72-hour run limit and stops it on battery: lift both through the Task Scheduler's
rem COM interface (PowerShell 2.0 and later: Windows 7 through 11)
powershell -NoProfile -Command "$s = New-Object -ComObject Schedule.Service; $s.Connect(); $f = $s.GetFolder('\'); $d = $f.GetTask('pesh').Definition; $d.Settings.ExecutionTimeLimit = 'PT0S'; $d.Settings.DisallowStartIfOnBatteries = $false; $d.Settings.StopIfGoingOnBatteries = $false; [void]$f.RegisterTaskDefinition('pesh', $d, 4, 'SYSTEM', $null, 5)" >nul 2>&1
schtasks /run /tn pesh >nul
echo pesh installed: scheduled task "pesh" runs "%DEST%\pesh.exe" %PORT% at boot as SYSTEM (started now too)
