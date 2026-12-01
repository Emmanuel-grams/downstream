@echo off
rem Builds dist\Downstream.exe (portable) and dist\Downstream-Setup.exe (the installer): each a single file that
rem runs on PCs without Python.
rem PyInstaller is installed into a private .build-venv folder, so your main Python stays untouched.
rem The Python it's built with goes into the .exe, with its OpenSSL: use the newest 3.13 (3.14 has Tk 9, which
rem Downstream's windows aren't made for yet). One in a .python folder here is used before the one on the PATH:
rem     py install --target=.python 3.13
setlocal
cd /d "%~dp0"
set "VENV=%~dp0.build-venv"
set "PYTHON=python"
if exist "%~dp0.python\python.exe" set "PYTHON=%~dp0.python\python.exe"

if not exist "%VENV%\Scripts\python.exe" (
    echo Creating a private build environment in .build-venv ...
    "%PYTHON%" -m venv "%VENV%" || goto :fail
)
echo Installing PyInstaller (the exact versions in build-requirements.txt, checked by SHA-256) ...
"%VENV%\Scripts\python.exe" -m pip install --disable-pip-version-check --quiet --require-hashes --only-binary=:all: -r build-requirements.txt || goto :fail
echo Building Downstream.exe ...
"%VENV%\Scripts\python.exe" -m PyInstaller --noconfirm --clean --log-level WARN --distpath dist --workpath build downstream.spec || goto :fail
echo.
echo Built: %~dp0dist\Downstream.exe and %~dp0dist\Downstream-Setup.exe
exit /b 0

:fail
echo.
echo Build failed - see the messages above.
exit /b 1
