@echo off
title WorldForge Desktop
cd /d "%~dp0"
where py >nul 2>nul || (echo Python isn't installed. Get it from https://www.python.org/downloads/ and tick "Add python.exe to PATH". & pause & exit /b 1)
if not exist cache\terrain.bin (
  py -c "import UnityPy" 2>nul || py -m pip install UnityPy
  echo First run: reading your game files into the cache. This takes a while.
  py build_cache.py %*
)
if not exist cache\terrain.bin (
  echo.
  echo The cache wasn't built. If the game isn't next to this folder, drag the "A Township Tale" folder onto WorldForge.bat.
  echo The details are in cache\log.txt
  pause
  exit /b 1
)
if not exist cache\prefabs\index.json (
  echo Adding full-detail models of the placeable things to the cache ^(one time^)...
  py build_cache.py --prefabs-only %*
)
if not exist cache\ground\index.json (
  echo Adding the ground's paint layers to the cache ^(one time^)...
  py build_cache.py --ground-only %*
)
py serve.py
pause
