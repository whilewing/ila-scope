@echo off
rem Start the packaged ILA Scope. The customer configures Vivado on first run.
setlocal EnableExtensions
cd /d "%~dp0"

set "CONFIG_DIR=%~dp0config"
set "VIVADO_CONFIG=%CONFIG_DIR%\vivado_path.txt"
set "VIVADO_BAT="
if exist "%VIVADO_CONFIG%" (
  for /f "usebackq delims=" %%V in ("%VIVADO_CONFIG%") do if not defined VIVADO_BAT set "VIVADO_BAT=%%~V"
)

:CHECK_VIVADO
if not defined VIVADO_BAT (
  echo Configure Vivado for this computer.
  echo Enter the full path to Vivado's vivado.bat. It is usually in the installation's bin folder.
  set /p "VIVADO_BAT=vivado.bat path: "
)
if not defined VIVADO_BAT (
  echo [ERROR] A Vivado path is required to capture from the ILA.
  pause
  exit /b 1
)
set "VIVADO_BAT=%VIVADO_BAT:"=%"
for %%I in ("%VIVADO_BAT%") do set "VIVADO_BAT_NAME=%%~nxI"
if /I not "%VIVADO_BAT_NAME%"=="vivado.bat" (
  echo [ERROR] Select the file vivado.bat, not just the Vivado folder.
  set "VIVADO_BAT="
  goto CHECK_VIVADO
)
if not exist "%VIVADO_BAT%" (
  echo [ERROR] File not found: "%VIVADO_BAT%"
  set "VIVADO_BAT="
  goto CHECK_VIVADO
)

if not exist "%CONFIG_DIR%" mkdir "%CONFIG_DIR%"
> "%VIVADO_CONFIG%" echo "%VIVADO_BAT%"
if errorlevel 1 (
  echo [ERROR] Cannot save the Vivado path. Extract this package to a writable folder.
  pause
  exit /b 1
)

echo [INFO] Using Vivado: "%VIVADO_BAT%"
if not exist "%~dp0work" mkdir "%~dp0work"
start "ILA Scope" "%~dp0ILA_Scope.exe" --profile "%~dp0profiles\ila_profile.yaml" --csv "%~dp0work\live.csv" --workdir "%~dp0work" --remember-profile --vivado-bat "%VIVADO_BAT%" --port 8791
endlocal
