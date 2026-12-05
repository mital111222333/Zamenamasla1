@echo off
rem Kamerani qayta sozlash (boshqa kamera, yangi parol). / Настроить камеру заново.
chcp 65001 >nul
cd /d "%~dp0"
if not exist "python\python.exe" (
  echo Avval OilBook-kamera.bat ni ishga tushiring. / Сначала запустите OilBook-kamera.bat.
  pause
  exit /b 1
)
echo Agar OilBook-kamera oynasi ochiq bo'lsa, avval uni yoping.
echo Если открыто окно OilBook-kamera, сначала закройте его.
echo.
"python\python.exe" plate_agent.py setup
echo.
echo Endi OilBook-kamera.bat ni ishga tushiring. / Теперь запустите OilBook-kamera.bat.
pause
