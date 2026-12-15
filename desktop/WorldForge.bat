@echo off
title WorldForge Desktop
cd /d "%~dp0"
where py >nul 2>nul || (echo Python isn't installed. Get it from https://www.python.org/downloads/ and tick "Add python.exe to PATH". & pause & exit /b 1)
rem  WorldForge.bat --dump "name"  (several: "chain+rope+joint") : dump everything with that name (models, textures, script settings) to cache\dump_<name>.zip
if /i "%~1"=="--dump" (
  py -c "import UnityPy" 2>nul || py -m pip install UnityPy
  py dump_assets.py "--find=%~2" %3
  echo.
  echo Results are in cache\dump, zipped in cache\dump_*.zip
  pause
  exit /b 0
)
rem  WorldForge.bat --meshpack "Greater Gotera" : write that prefab's meshes, skinning and materials to cache\meshpack (for TalesUntold on Quest)
if /i "%~1"=="--meshpack" (
  py -c "import UnityPy" 2>nul || py -m pip install UnityPy
  py export_meshpack.py "--root=%~2" %3
  echo.
  echo Results are in cache\meshpack
  pause
  exit /b 0
)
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
py -c "import numpy" 2>nul || py -m pip install numpy
py serve.py
pause
