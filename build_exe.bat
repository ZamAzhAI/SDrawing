@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Tao THDraft.exe (can Python 3.9+ tren may nay, chi can de build) ===
py -3 -m pip install --upgrade pyinstaller || goto :err
py -3 -m PyInstaller --noconfirm --clean --onefile --windowed --name THDraft main.py || goto :err
echo.
echo Xong! File: %~dp0dist\THDraft.exe
echo Co the chep THDraft.exe sang may khac - may do KHONG can cai Python.
pause
exit /b 0
:err
echo Co loi khi build. Hay chup man hinh gui lai.
pause
exit /b 1
