@echo off
where pyw.exe >nul 2>nul
if not errorlevel 1 (
    start "" pyw.exe -3 "%~dp0collector_app.pyw"
) else (
    start "" pythonw.exe "%~dp0collector_app.pyw"
)
