@echo off
rem 18.12: bot-check for cmd and PowerShell: the checks themselves run in Docker, the launcher is the bash shim.
"C:\Program Files\Git\bin\bash.exe" "%USERPROFILE%\.local\bin\bot-check" %*
