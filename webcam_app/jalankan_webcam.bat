@echo off
title VIP Webcam Monitor - EO System
color 0A

echo ============================================
echo    VIP FACE RECOGNITION - WEBCAM MONITOR
echo ============================================
echo.
echo [INFO] Memulai sistem monitoring webcam...
echo [INFO] Pastikan main_app.py (server) sudah berjalan!
echo.

:: Ganti path ini sesuai lokasi folder project kamu
cd /d "%~dp0"

:: Jalankan webcam
python webcam_app.py

echo.
echo [INFO] Webcam monitor dihentikan.
pause
