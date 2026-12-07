@echo off
chcp 65001 >nul
title Xadrez ao vivo (pode minimizar, nao feche)
cd /d "%~dp0"
python -c "import cv2, mss, chess, numpy" 2>nul || (echo Instalando o que falta, aguarde... & pip install opencv-python mss chess numpy)
python xadrez_ao_vivo.py
pause
