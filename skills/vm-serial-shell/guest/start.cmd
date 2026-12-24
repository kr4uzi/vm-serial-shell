@echo off
rem Starts pesh.exe (next to this file) in the background and returns at once: the winpeshl.ini entry for it,
rem e.g. X:\pesh\start.cmd (port COM1) or X:\pesh\start.cmd, COM2. Works in every WinPE; WinPE 3.x (Windows 7)
rem passes only the first word of an entry's parameters, so "cmd.exe, /c start "" X:\pesh\pesh.exe" does not work there.
start "" "%~dp0pesh.exe" %*
