@echo off
title WorldForge Desktop
cd /d "%~dp0"
where py >nul 2>nul || (echo Python isn't installed. Get it from https://www.python.org/downloads/ and tick "Add to PATH". & pause & exit /b 1)
if not exist cache\terrain.bin (
  echo First run: reading your game files into the cache. This takes a while.
  py -c "import UnityPy" 2>nul || py -m pip install UnityPy
  py build_cache.py %*
)
py serve.py
pause
