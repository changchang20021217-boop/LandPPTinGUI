@echo off
chcp 65001 >nul
cd /d "%~dp0shell"
echo [Build] Syncing shell build environment with uv...
uv sync --group build --python 3.12
if errorlevel 1 goto :err

echo [Build] Packaging LandPPT.exe with PyInstaller...
uv run --group build pyinstaller --onefile --windowed --clean ^
  --icon "%~dp0shell\landppt.ico" ^
  --add-data "%~dp0shell\landppt.ico;." ^
  --name LandPPT ^
  --distpath "%~dp0." ^
  --workpath "%~dp0shell\build" ^
  --specpath "%~dp0shell\build" ^
  "%~dp0shell\landppt_launcher.py"
if errorlevel 1 goto :err

echo.
echo [Build] Done: %~dp0LandPPT.exe
pause
exit /b 0

:err
echo.
echo [Build] Failed!
pause
exit /b 1
