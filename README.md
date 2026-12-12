# TCloud

Каталог-навигатор над Telegram: файлы живут в чате с ботом, приложение —
индекс с превью, тегами и папками.

## Что умеет

- приём картинок и небольших документов через бота (дедупликация по
  `file_unique_id`);
- превью изображений в сетке и полноэкранный просмотр;
- дерево папок, создание, перемещение файлов;
- теги: ставит пользователь в приложении, фильтр по тегу;
- поиск по имени файла;
- переименование и удаление из каталога;
- отправка любого файла обратно в чат;
- закрытый доступ через `ALLOWED_USER_IDS`.

## Запуск

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # вписать BOT_TOKEN, WEBAPP_URL, ALLOWED_USER_IDS
python main.py
```

Сервис слушает `0.0.0.0:8080`. Для Telegram WebApp нужен HTTPS — nginx
настраивается в `deploy.sh`.

```bash
DOMAIN=мой-домен.freedns.org BOT_TOKEN=123:ABC ALLOWED_USER_IDS=111,222 sudo bash deploy.sh
```

## Структура

| файл | назначение |
|---|---|
| `main.py` | запуск polling + aiohttp в одном event loop |
| `app/config.py` | все настройки из окружения, `DATA_DIR`, whitelist |
| `app/models.py` | `User`, `Folder`, `File`, `Tag`, `FileTag` |
| `app/db_migrate.py` | идемпотентные `ALTER TABLE` / индексы |
| `app/bot.py` | приём файлов, дедуп, `/start` |
| `app/web.py` | REST API + отдача статики |
| `app/thumbs.py` | `get_file` → ресайз → дисковый кэш |
| `webapp/` | SPA на Tailwind (CDN) без сборки |

## Ограничения

- Хранятся только ссылки `file_id`: если удалить сообщение в чате, файл не
  восстановить. Это каталог, а не бэкап.
- Превью строятся только для картинок до 20 МБ (лимит Bot API на скачивание).
- Один бот-токен на все аккаунты; изоляция данных — по `user_id` в БД.
