@echo off
rem Builds dist\Downstream.exe - a single file that runs on PCs without Python.
rem PyInstaller is installed into a private .build-venv folder, so your main Python stays untouched.
setlocal
cd /d "%~dp0"
set "VENV=%~dp0.build-venv"

if not exist "%VENV%\Scripts\python.exe" (
    echo Creating a private build environment in .build-venv ...
    python -m venv "%VENV%" || goto :fail
)
echo Installing PyInstaller (the exact versions in build-requirements.txt, checked by SHA-256) ...
"%VENV%\Scripts\python.exe" -m pip install --disable-pip-version-check --quiet --require-hashes --only-binary=:all: -r build-requirements.txt || goto :fail
echo Building Downstream.exe ...
"%VENV%\Scripts\python.exe" -m PyInstaller --noconfirm --clean --log-level WARN --distpath dist --workpath build downstream.spec || goto :fail
echo.
echo Built: %~dp0dist\Downstream.exe
exit /b 0

:fail
echo.
echo Build failed - see the messages above.
exit /b 1
