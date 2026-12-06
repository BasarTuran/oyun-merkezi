@echo off
setlocal
cd /d "%~dp0"
if exist "%LOCALAPPDATA%\Python\bin\python.exe" (
    "%LOCALAPPDATA%\Python\bin\python.exe" -c "import tkinter, sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
    if not errorlevel 1 goto localpython
)
py -3 -c "import tkinter, sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 goto py
python -c "import tkinter, sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 goto python
echo Python 3.10+ ve Tkinter gerekli. https://www.python.org/downloads/windows/
pause
exit /b 1

:localpython
start "" /b "%LOCALAPPDATA%\Python\bin\pythonw.exe" "%~dp0oyun_merkezi.py" %*
exit /b %errorlevel%

:py
start "" /b pyw -3 "%~dp0oyun_merkezi.py" %*
exit /b %errorlevel%

:python
start "" /b pythonw "%~dp0oyun_merkezi.py" %*
exit /b %errorlevel%
