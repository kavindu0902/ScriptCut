@echo off
title Setting up ScriptCut
cd /d "%~dp0"
echo This sets up ScriptCut in this folder. It needs internet and about 1.5 GB of space.
echo.

set "PYEXE="
py -3.13 -c "import sys" >nul 2>nul && set "PYEXE=py -3.13"
if not defined PYEXE py -3.12 -c "import sys" >nul 2>nul && set "PYEXE=py -3.12"
if not defined PYEXE py -3.11 -c "import sys" >nul 2>nul && set "PYEXE=py -3.11"

if defined PYEXE goto havepython

py -3.14 -c "import sys" >nul 2>nul && goto only314
python -c "import sys; raise SystemExit(0 if (3,11) <= sys.version_info[:2] <= (3,13) else 1)" >nul 2>nul && set "PYEXE=python"
if defined PYEXE goto havepython

python -c "import sys; raise SystemExit(0 if sys.version_info[:2] == (3,14) else 1)" >nul 2>nul && goto only314

echo Python 3.11, 3.12, or 3.13 is missing.
echo Install one of those from python.org, then open this file again.
echo faster-whisper 1.2.1 and its native packages target Python 3.13 and older.
pause
exit /b 1

:only314
echo Found Python 3.14, but ScriptCut needs Python 3.11, 3.12, or 3.13.
echo faster-whisper 1.2.1 PyPI wheels and native dependencies target 3.13 and older.
echo Install Python 3.13 from python.org, then open this file again.
pause
exit /b 1

:havepython
if exist ".venv\Scripts\python.exe" goto install
%PYEXE% -m venv .venv
if not exist ".venv\Scripts\python.exe" goto nopython

:install
".venv\Scripts\python.exe" -m ensurepip >nul 2>nul
".venv\Scripts\python.exe" -m pip install --no-cache-dir --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed
powershell -NoProfile -Command "$d=(Get-Location).Path; $s=(New-Object -ComObject WScript.Shell).CreateShortcut(\"$d\ScriptCut.lnk\"); $s.TargetPath=\"$d\.venv\Scripts\pythonw.exe\"; $s.Arguments='\"'+$d+'\app.pyw\"'; $s.WorkingDirectory=$d; $s.Save()"
echo.
echo All done. Open ScriptCut with the new shortcut in this folder.
echo The first transcription downloads a Whisper model (tiny by default). After that it works offline.
pause
exit /b 0

:nopython
echo Python is missing. Install Python 3.11 to 3.13 from python.org, then open this file again.
pause
exit /b 1

:failed
echo The setup did not finish. Check your internet and free space, then open this file again.
pause
exit /b 1
