@echo off
title Sistema de Boliche - Lanzador de Carriles (EXE)
echo ============================================
echo   Sistema de Deteccion de Pinos de Boliche
echo   Iniciando 2 carriles...
echo ============================================
echo.

start "Carril 1 - Puerto 8000" cmd /k "cd /d %~dp0 && BolicheCDV.exe --port 8000 --lane 1"
timeout /t 2 >nul
start "Carril 2 - Puerto 8001" cmd /k "cd /d %~dp0 && BolicheCDV.exe --port 8001 --lane 2"

echo.
echo Carril 1: http://localhost:8000
echo Carril 2: http://localhost:8001
echo.
echo Abre ambas URLs en pestanas separadas del navegador.
echo Para cerrar, cierra las ventanas de consola.
pause
