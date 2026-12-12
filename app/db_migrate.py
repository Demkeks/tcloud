"""Идемпотентные миграции для SQLite.

Alembic на проект такого размера — оверкилл: нужны только добавления
колонок и индексов, а `create_all` уже создаёт новые таблицы.
"""

import logging

from app.database import engine, init_db

log = logging.getLogger(__name__)

# Колонки, которых не было в первой версии схемы.
FILES_COLUMNS = {
    "unique_key": "VARCHAR(255)",
    "message_id": "INTEGER",
    "status": "VARCHAR(20) NOT NULL DEFAULT 'ok'",
    "last_checked_at": "DATETIME",
}

INDEXES = (
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_file_user_unique "
    "ON files (user_id, unique_key)",
    "CREATE INDEX IF NOT EXISTS ix_files_user_folder "
    "ON files (user_id, folder_id)",
    "CREATE INDEX IF NOT EXISTS ix_file_tags_tag ON file_tags (tag_id)",
)


async def _migrate_tags(conn) -> None:
    """tags.name_key появился позже: у старых баз колонки нет."""
    result = await conn.exec_driver_sql("PRAGMA table_info(tags)")
    columns = {row[1] for row in result.fetchall()}
    if not columns:
        return  # таблицы нет, create_all уже создал всё правильно

    if "name_key" not in columns:
        log.info("migration: adding tags.name_key")
        await conn.exec_driver_sql(
            "ALTER TABLE tags ADD COLUMN name_key VARCHAR(64) NOT NULL DEFAULT ''"
        )
        rows = await conn.exec_driver_sql("SELECT id, name FROM tags")
        for tag_id, name in rows.fetchall():
            await conn.exec_driver_sql(
                "UPDATE tags SET name_key = ? WHERE id = ?",
                (str(name).lower(), tag_id),
            )

    try:
        await conn.exec_driver_sql(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_tag_user_name_key "
            "ON tags (user_id, name_key)"
        )
    except Exception as exc:  # noqa: BLE001 - дубли в старых данных
        log.warning("migration: cannot create tag unique index: %s", exc)


async def migrate() -> None:
    await init_db()

    async with engine.begin() as conn:
        if conn.dialect.name != "sqlite":
            return

        result = await conn.exec_driver_sql("PRAGMA table_info(files)")
        existing = {row[1] for row in result.fetchall()}
        if not existing:
            return

        for column, ddl in FILES_COLUMNS.items():
            if column not in existing:
                log.info("migration: adding files.%s", column)
                await conn.exec_driver_sql(
                    f"ALTER TABLE files ADD COLUMN {column} {ddl}"
                )

        for statement in INDEXES:
            await conn.exec_driver_sql(statement)

        await _migrate_tags(conn)
