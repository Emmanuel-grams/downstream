@echo off
rem Starts Downstream without a console window. Extra arguments (links) are passed through.
where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw "%~dp0Downstream.pyw" %*
) else (
    start "" pyw -3 "%~dp0Downstream.pyw" %*
)
