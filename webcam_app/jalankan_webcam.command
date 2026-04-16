#!/bin/bash

echo "============================================"
echo "   VIP FACE RECOGNITION - WEBCAM MONITOR"
echo "============================================"
echo ""
echo "[INFO] Memulai sistem monitoring webcam..."
echo "[INFO] Pastikan main_app.py (server) sudah berjalan!"
echo ""

# Pindah ke folder tempat file .command ini berada
cd "$(dirname "$0")"

# Jalankan webcam
python3 webcam_app.py

echo ""
echo "[INFO] Webcam monitor dihentikan."
read -p "Tekan Enter untuk menutup..."
