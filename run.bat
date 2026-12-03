@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo First run: setting up Python...
  node scripts\setup-python.cjs || goto :error
)
if not exist "node_modules\electron\dist\electron.exe" (
  echo Installing Electron...
  call npm install || goto :error
  node node_modules\electron\install.js || goto :error
)
call npm start
goto :eof
:error
echo.
echo Setup failed. See the messages above.
pause
