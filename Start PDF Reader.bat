@echo off
cd /d "%~dp0"
start "" "%USERPROFILE%\.pdf-reader\env\Scripts\pythonw.exe" -m reader %*
