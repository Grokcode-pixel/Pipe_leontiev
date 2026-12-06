#!/usr/bin/env bash
# Запуск бота «Добор» на Mac или Linux. Окно Терминала не закрывайте, пока бот нужен.
set -e
cd "$(dirname "$0")"

if [ ! -x .venv/bin/python ]; then
  PY=""
  for c in python3.13 python3.12 python3.11 python3; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
      PY="$c"; break
    fi
  done
  if [ -z "$PY" ]; then
    echo "Нужен Python 3.11 или новее: установите Python 3.12 с python.org и запустите снова."
    read -r -p "Нажмите Enter, чтобы закрыть"
    exit 1
  fi
  echo "Готовлю окружение Python (только при первом запуске)..."
  "$PY" -m venv .venv
fi

echo "Проверяю библиотеки (первый раз — пара минут)..."
.venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt
.venv/bin/python local/make_env.py

echo
echo "Бот запускается. Когда появится строка «Бот запущен» — откройте его в Telegram."
echo "Чтобы остановить — нажмите Ctrl+C или закройте окно."
echo
exec .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
