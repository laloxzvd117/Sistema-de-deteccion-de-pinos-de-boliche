@echo off
title Compilar Sistema de Boliche (.exe)
echo ============================================
echo   Compilando Sistema de Boliche
echo ============================================
echo.

echo [1/3] Verificando dependencias...
pip install pyinstaller --quiet
pip install -r requirements.txt --quiet
echo OK
echo.

echo [2/3] Verificando modelo ONNX...
if not exist "models\boliche.onnx" (
    echo ERROR: No se encontro models\boliche.onnx
    echo Ejecuta primero: python export_onnx.py
    pause
    exit /b 1
)
echo OK - boliche.onnx encontrado
echo.

echo [3/3] Compilando con PyInstaller...
pyinstaller boliche.spec --noconfirm --clean
echo.

if exist "dist\BolicheCDV\BolicheCDV.exe" (
    echo ============================================
    echo   Compilacion exitosa!
    echo   Ejecutable: dist\BolicheCDV\BolicheCDV.exe
    echo ============================================
    echo.
    echo Para ejecutar 2 carriles, copia lanzar_carriles.bat
    echo dentro de dist\BolicheCDV\ y ejecutalo desde ahi.
) else (
    echo ERROR: La compilacion fallo.
    echo Revisa los errores arriba.
)
echo.
pause
