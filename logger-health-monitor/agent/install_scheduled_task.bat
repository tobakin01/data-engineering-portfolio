@echo off
REM ------------------------------------------------------------------
REM  Creates a Windows Scheduled Task that runs the logger agent every
REM  15 minutes, silently (pythonw = no console window popping up).
REM
REM  Expected folder layout (keep the path free of spaces, e.g. C:\LoggerAgent):
REM    C:\LoggerAgent\logger_agent.py
REM    C:\LoggerAgent\agent_config.json
REM    C:\LoggerAgent\python\pythonw.exe   (Python "embeddable" zip, unzipped)
REM
REM  Run this file once, as the Windows user that is logged in to run Dewesoft.
REM ------------------------------------------------------------------
set "HERE=%~dp0"
set "PY=%HERE%python\pythonw.exe"
if not exist "%PY%" set "PY=pythonw.exe"

echo Test run first (output below should be a JSON report)...
"%PY:pythonw=python%" "%HERE%logger_agent.py" --print
if errorlevel 1 (
  echo.
  echo Test run FAILED - fix agent_config.json and try again. See agent.log.
  pause
  exit /b 1
)

schtasks /Create /F /SC MINUTE /MO 15 /TN "LoggerHealthAgent" /TR "\"%PY%\" \"%HERE%logger_agent.py\""
if errorlevel 1 (
  echo Could not create the scheduled task.
) else (
  echo Scheduled task "LoggerHealthAgent" created - runs every 15 minutes.
)
pause
