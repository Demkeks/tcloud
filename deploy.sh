#!/bin/bash
set -euo pipefail

# =============================================================================
# TCloud Deploy Script
#
# Запуск в две строки, без sudo и без многострочных продолжений:
#   cd /home/<user>/tcloud
#   bash deploy.sh
#
# Скрипт сам запросит домен, токен и (необязательно) email, затем сам поднимет
# права через sudo. Всё можно передать и переменными окружения:
#   DOMAIN=... BOT_TOKEN=... EMAIL=... bash deploy.sh
#   WEBAPP_PATH=/opt/tcloud SERVICE_USER=myuser bash deploy.sh
# =============================================================================

DOMAIN="${DOMAIN:-}"
BOT_TOKEN="${BOT_TOKEN:-}"
ALLOWED_USER_IDS="${ALLOWED_USER_IDS:-}"
EMAIL="${EMAIL:-}"

# Каталог с проектом = каталог, где лежит этот скрипт.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WEBAPP_PATH="${WEBAPP_PATH:-$SCRIPT_DIR}"

# Не хватает обязательного — спрашиваем (только в интерактивном терминале).
if [[ -z "$DOMAIN" && -t 0 ]]; then
    read -r -p "Домен (например tcloud.example.org): " DOMAIN
fi
if [[ -z "$BOT_TOKEN" && -t 0 ]]; then
    read -r -p "Токен бота от @BotFather: " BOT_TOKEN
fi
if [[ -z "$EMAIL" && -t 0 ]]; then
    read -r -p "Email для Let's Encrypt (Enter — пропустить): " EMAIL || true
fi

if [[ -z "$DOMAIN" || -z "$BOT_TOKEN" ]]; then
    echo "❌ Нужны DOMAIN и BOT_TOKEN"
    echo "   DOMAIN=ваш-домен.freedns.org BOT_TOKEN=123456:ABC... bash deploy.sh"
    exit 1
fi

# Дальше нужен root: перезапускаем себя через sudo, передав только свои
# переменные (никаких многострочных команд в терминале).
if [[ "$EUID" -ne 0 ]]; then
    echo "🔑 Требуются права root — перезапуск через sudo..."
    exec sudo env \
        DOMAIN="$DOMAIN" \
        BOT_TOKEN="$BOT_TOKEN" \
        ALLOWED_USER_IDS="$ALLOWED_USER_IDS" \
        EMAIL="$EMAIL" \
        WEBAPP_PATH="$WEBAPP_PATH" \
        bash "$SCRIPT_DIR/deploy.sh"
fi

# Пользователь, от чьего имени работает сервис. Под sudo — тот, кто вызвал sudo.
SERVICE_USER="${SERVICE_USER:-${SUDO_USER:-$(id -un)}}"

if [[ "$SERVICE_USER" == "root" ]]; then
    echo "❌ Не удалось определить пользователя для сервиса."
    echo "   Передайте его явно: sudo SERVICE_USER=myuser bash deploy.sh"
    exit 1
fi

echo "🚀 Начинаем деплой TCloud на $DOMAIN"

# 1. Обновление системы
echo "📦 Обновление системы..."
apt-get update -y
apt-get upgrade -y

# 2. Установка пакетов
echo "📦 Установка пакетов..."
apt-get install -y python3 python3-venv python3-pip nginx certbot python3-certbot-nginx curl ufw

# 3. Swap-файл (для 1 ГБ RAM)
echo "💾 Создание swap-файла 2 ГБ..."
if ! swapon --show | grep -q /swapfile; then
    fallocate -l 2G /swapfile
    chmod 600 /swapfile
    mkswap /swapfile
    swapon /swapfile
    echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

# 4. Firewall
echo "🔥 Настройка UFW..."
ufw allow OpenSSH || true
ufw allow 80/tcp || true
ufw allow 443/tcp || true
echo "y" | ufw enable || true

# 5. Проект уже на месте (скрипт запускается из каталога проекта)
echo "📁 Проект: $WEBAPP_PATH"
if [[ ! -f "$WEBAPP_PATH/main.py" ]]; then
    echo "❌ В $WEBAPP_PATH нет main.py. Запустите скрипт из каталога проекта."
    exit 1
fi

# 6. Виртуальное окружение
echo "🐍 Создание виртуального окружения..."
cd "$WEBAPP_PATH"
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

# 7. .env файл
echo "⚙️  Создание .env..."
cat > "$WEBAPP_PATH/.env" << ENVEOF
BOT_TOKEN=${BOT_TOKEN}
WEBAPP_URL=https://${DOMAIN}
ALLOWED_USER_IDS=${ALLOWED_USER_IDS}
ENVEOF

chown -R "$SERVICE_USER:$SERVICE_USER" "$WEBAPP_PATH"
chmod 600 "$WEBAPP_PATH/.env"

# 8. systemd-сервис
echo "🔧 Создание systemd-сервиса..."
cat > /etc/systemd/system/tcloud.service << SVCEOF
[Unit]
Description=TCloud Telegram Bot & WebApp
After=network.target

[Service]
Type=simple
User=${SERVICE_USER}
WorkingDirectory=${WEBAPP_PATH}
Environment="PATH=${WEBAPP_PATH}/venv/bin"
ExecStart=${WEBAPP_PATH}/venv/bin/python ${WEBAPP_PATH}/main.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
SVCEOF

systemctl daemon-reload
systemctl enable tcloud

# 9. Nginx конфигурация
# ВАЖНО: сначала только HTTP. Сертификата ещё нет, поэтому конфиг с
# ssl_certificate_* уронил бы `nginx -t`. TLS дописывает certbot на шаге 10.
echo "🌐 Настройка Nginx..."
cat > /etc/nginx/sites-available/tcloud << NGINXEOF
server {
    listen 80;
    server_name ${DOMAIN};

    location /.well-known/acme-challenge/ {
        root /var/www/html;
    }

    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        client_max_body_size 0;
    }
}
NGINXEOF

mkdir -p /var/www/html
ln -sf /etc/nginx/sites-available/tcloud /etc/nginx/sites-enabled/tcloud
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl enable nginx
systemctl start nginx

# 10. SSL-сертификат Let's Encrypt (дописывает ssl + redirect сам)
# В non-interactive режиме certbot требует email либо явный отказ от него.
echo "🔐 Получение SSL-сертификата..."
if [[ -n "$EMAIL" ]]; then
    certbot --nginx -d "$DOMAIN" -m "$EMAIL" --non-interactive --agree-tos --redirect
else
    certbot --nginx -d "$DOMAIN" --non-interactive --agree-tos \
        --register-unsafely-without-email --redirect
fi
nginx -t

# 11. Запуск бота
echo "🤖 Запуск TCloud..."
systemctl start tcloud
systemctl status tcloud --no-pager || true

echo ""
echo "✅ Деплой завершён!"
echo "🌐 WebApp: https://${DOMAIN}/webapp"
echo "🤖 Бот запущен (systemd: tcloud)"
echo "📋 Логи: journalctl -u tcloud -f"
