@echo off
rem OilBook - IP-kamerani tabloga ulash. Shu faylni ikki marta bosing - boshqa hech narsa kerak emas.
rem Birinchi marta: Python (shu papkaga, kompyuterga o'rnatilmaydi) va kerakli
rem komponentlar avtomatik yuklanadi (5-10 daqiqa), keyin dastur kamerani o'zi qidiradi.
chcp 65001 >nul
cd /d "%~dp0"
title OilBook kamera - oynani yopmang
set "PY=%~dp0python\python.exe"

if exist "%PY%" goto check
echo.
echo  Birinchi ishga tushirish: Python yuklanmoqda (internet kerak, bir necha daqiqa)...
echo  Первый запуск: загружаю Python (нужен интернет, несколько минут)...
echo.
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol='Tls12'; Invoke-WebRequest 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip' -OutFile 'python.zip'; Expand-Archive 'python.zip' 'python' -Force; Remove-Item 'python.zip'; $p='python\python312._pth'; (Get-Content $p) -replace '^#\s*import site','import site' | Set-Content $p; Invoke-WebRequest 'https://bootstrap.pypa.io/get-pip.py' -OutFile 'python\get-pip.py'"
if errorlevel 1 goto fail
"%PY%" python\get-pip.py --no-warn-script-location
if errorlevel 1 goto fail

:check
"%PY%" -c "import cv2, onnxruntime, numpy, requests" >nul 2>nul
if not errorlevel 1 goto loop
echo.
echo  Komponentlar o'rnatilmoqda (bir marta, 3-5 daqiqa)...
echo  Устанавливаю компоненты (один раз, 3-5 минут)...
echo.
"%PY%" -m pip install --no-warn-script-location --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto fail

:loop
"%PY%" plate_agent.py
echo.
echo  Dastur to'xtadi. 10 soniyadan keyin qayta ishga tushadi (chiqish uchun oynani yoping)...
echo  Программа остановилась. Перезапуск через 10 секунд...
timeout /t 10 >nul
goto loop

:fail
echo.
echo  XATO: yuklab bo'lmadi. Internetni tekshiring va shu faylni qayta ishga tushiring.
echo  ОШИБКА загрузки. Проверьте интернет и запустите этот файл ещё раз.
if exist "python.zip" del "python.zip"
if exist "%PY%" goto failwait
if exist "python" rmdir /s /q "python"
:failwait
pause
