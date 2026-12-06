#!/usr/bin/env bash
# Первичная настройка сервера Ubuntu 22.04/24.04 и запуск «Добора».
# Запуск на сервере:  bash deploy/setup.sh
set -euo pipefail
cd "$(dirname "$0")/.."

# На серверах с 1 ГБ памяти добавляем 2 ГБ swap, чтобы сборка и база не падали от нехватки памяти
if [ ! -f /swapfile ] && [ "$(awk '/MemTotal/ {print $2}' /proc/meminfo)" -lt 1900000 ]; then
  echo "== Добавляю swap 2 ГБ"
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

if ! command -v docker >/dev/null; then
  echo "== Устанавливаю Docker"
  curl -fsSL https://get.docker.com | sh
fi

if [ ! -f .env ]; then
  IP=$(curl -fsS https://ifconfig.me || hostname -I | awk '{print $1}')
  DOMAIN_DEFAULT="$(echo "$IP" | tr . -).sslip.io"
  read -rp "Домен (Enter — бесплатный $DOMAIN_DEFAULT): " DOMAIN
  DOMAIN=${DOMAIN:-$DOMAIN_DEFAULT}
  read -rsp "Токен бота от @BotFather (ввод скрыт): " BOT_TOKEN; echo
  cp .env.example .env
  sed -i "s|^PUBLIC_URL=.*|PUBLIC_URL=https://$DOMAIN|; s|^DATABASE_URL=.*||; s|^BOT_TOKEN=.*|BOT_TOKEN=$BOT_TOKEN|" .env
  sed -i "s|^WEBHOOK_SECRET=.*|WEBHOOK_SECRET=$(openssl rand -hex 24)|; s|^TRIAL_DAYS=.*|TRIAL_DAYS=30|" .env
  echo "DOMAIN=$DOMAIN" >> .env
  chmod 600 .env
  echo "== .env создан. Бета-режим: пробный период 30 дней (TRIAL_DAYS)."
fi

# Мало памяти — облегчённый вариант без PostgreSQL (база в файле SQLite)
if [ "$(awk '/MemTotal/ {print $2}' /proc/meminfo)" -lt 1900000 ]; then
  grep -q '^COMPOSE_FILE=' .env || echo "COMPOSE_FILE=docker-compose.lite.yml" >> .env
fi
grep -q '^POSTGRES_PASSWORD=' .env || echo "POSTGRES_PASSWORD=$(openssl rand -hex 16)" >> .env

echo "== Собираю и запускаю"
docker compose up -d --build
sleep 8
DOMAIN=$(grep ^DOMAIN= .env | cut -d= -f2)
echo
echo "Готово. Проверка: https://$DOMAIN/health"
echo "Логи: docker compose logs -f app"
echo "Откройте бота в Telegram и нажмите /start"
