@echo off
rem Run the pipeline on the laptop. Extra args are passed through, e.g. run.bat --since 2026-01-01
cd /d %~dp0
if not exist data mkdir data
set PYTHONUTF8=1
C:\Users\sanja\.local\bin\uv.exe run -q pipeline\update.py %* >> data\run.log 2>&1
