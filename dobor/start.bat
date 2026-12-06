@echo off
rem Запуск бота «Добор» на компьютере с Windows. Окно не закрывайте, пока бот нужен.
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"

if exist .venv\Scripts\python.exe goto install
echo Готовлю окружение Python (только при первом запуске)...
py -3 -m venv .venv 2>nul
if exist .venv\Scripts\python.exe goto install
python -m venv .venv 2>nul
if exist .venv\Scripts\python.exe goto install
echo.
echo Не найден Python. Установите Python 3.12 с сайта python.org
echo и при установке отметьте галочку "Add python.exe to PATH". Затем запустите этот файл снова.
pause
exit /b 1

:install
echo Проверяю библиотеки (первый раз — пара минут)...
.venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed
.venv\Scripts\python.exe local\make_env.py
if errorlevel 1 goto failed

echo.
echo Бот запускается. Когда появится строка "Бот запущен" — откройте его в Telegram.
echo Чтобы остановить — закройте это окно или нажмите Ctrl+C.
echo.
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
pause
exit /b 0

:failed
echo.
echo Что-то пошло не так — пришлите Claude текст ошибки выше (без токена!).
pause
exit /b 1
