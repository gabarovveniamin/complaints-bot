import os
import sqlite3
from pathlib import Path
from datetime import datetime

# На Vercel доступен для записи только /tmp
if os.getenv("VERCEL"):
    DB_PATH = Path("/tmp/appeals.db")
else:
    DB_PATH = Path(__file__).resolve().parent / "appeals.db"


def init_db():
    """Инициализация базы данных и создание таблиц."""
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS appeals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                created_at TEXT NOT NULL,
                content_type TEXT NOT NULL,
                preview_text TEXT,
                status TEXT DEFAULT 'new'
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS user_states (
                user_id INTEGER PRIMARY KEY,
                state TEXT NOT NULL
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS pending_appeals (
                user_id INTEGER PRIMARY KEY,
                created_at TEXT NOT NULL
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS pending_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                content_type TEXT NOT NULL,
                preview_text TEXT
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                created_at TEXT NOT NULL
            )
        """)
        cursor.execute("""
            INSERT OR IGNORE INTO users (user_id, created_at)
            SELECT user_id, MIN(created_at)
            FROM appeals
            WHERE user_id IS NOT NULL
            GROUP BY user_id
        """)
        cursor.execute("""
            INSERT OR IGNORE INTO users (user_id, created_at)
            SELECT user_id, datetime('now')
            FROM user_states
        """)
        conn.commit()


def create_appeal(user_id: int, content_type: str, preview_text: str | None = None) -> int:
    """Создает запись о новой жалобе и возвращает её порядковый номер."""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO appeals (user_id, created_at, content_type, preview_text)
            VALUES (?, ?, ?, ?)
            """,
            (user_id, now_str, content_type, preview_text)
        )
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS anonymous_chats (
                token TEXT PRIMARY KEY, appeal_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
                created_at TEXT NOT NULL, operator_id INTEGER, status TEXT NOT NULL DEFAULT 'new',
                rating INTEGER, report_sent INTEGER NOT NULL DEFAULT 0
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS anonymous_chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT, token TEXT NOT NULL, sender_role TEXT NOT NULL,
                content_type TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS vk_users (
                vk_user_id INTEGER PRIMARY KEY, token TEXT NOT NULL, created_at TEXT NOT NULL
            )
        """)
        chat_columns = {row[1] for row in cursor.execute("PRAGMA table_info(anonymous_chats)")}
        if "operator_id" not in chat_columns:
            cursor.execute("ALTER TABLE anonymous_chats ADD COLUMN operator_id INTEGER")
        if "status" not in chat_columns:
            cursor.execute("ALTER TABLE anonymous_chats ADD COLUMN status TEXT NOT NULL DEFAULT 'new'")
        if "rating" not in chat_columns:
            cursor.execute("ALTER TABLE anonymous_chats ADD COLUMN rating INTEGER")
        if "report_sent" not in chat_columns:
            cursor.execute("ALTER TABLE anonymous_chats ADD COLUMN report_sent INTEGER NOT NULL DEFAULT 0")
        conn.commit()


def set_user_state(user_id: int, state: str | None):
    """Устанавливает или сбрасывает текущее состояние пользователя."""
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        if state is None:
            cursor.execute("DELETE FROM user_states WHERE user_id = ?", (user_id,))
        else:
            cursor.execute("""
                INSERT INTO user_states (user_id, state) VALUES (?, ?)
                ON CONFLICT(user_id) DO UPDATE SET state = excluded.state
            """, (user_id, state))
        conn.commit()


def get_user_state(user_id: int) -> str | None:
    """Возвращает текущее состояние пользователя."""
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT state FROM user_states WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
        return row[0] if row else None


def start_pending_appeal(user_id: int):
    """Начинает новый черновик жалобы и удаляет старый."""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM pending_messages WHERE user_id = ?", (user_id,))
        cursor.execute(
            """
            INSERT INTO pending_appeals (user_id, created_at) VALUES (?, ?)
            ON CONFLICT(user_id) DO UPDATE SET created_at = excluded.created_at
            """,
            (user_id, now_str)
        )
        conn.commit()


def add_pending_message(
    user_id: int,
    message_id: int,
    content_type: str,
    preview_text: str | None = None
):
    """Добавляет сообщение в текущий черновик жалобы."""
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO pending_messages (user_id, message_id, content_type, preview_text)
            VALUES (?, ?, ?, ?)
            """,
            (user_id, message_id, content_type, preview_text)
        )
        conn.commit()


def get_pending_messages(user_id: int) -> list[dict]:
    """Возвращает сообщения текущего черновика в порядке добавления."""
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT message_id, content_type, preview_text
            FROM pending_messages
            WHERE user_id = ?
            ORDER BY id
            """,
            (user_id,)
        )
        return [dict(row) for row in cursor.fetchall()]


def delete_pending_appeal(user_id: int):
    """Удаляет черновик жалобы и все прикрепленные сообщения."""
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM pending_messages WHERE user_id = ?", (user_id,))
        cursor.execute("DELETE FROM pending_appeals WHERE user_id = ?", (user_id,))
        conn.commit()


def register_user(user_id: int):
    """Добавляет пользователя в список для рассылки."""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO users (user_id, created_at) VALUES (?, ?)
            ON CONFLICT(user_id) DO NOTHING
            """,
            (user_id, now_str)
        )
        conn.commit()


def get_all_users() -> list[int]:
    """Возвращает Telegram ID всех известных пользователей."""
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT user_id FROM users ORDER BY user_id")
        return [row[0] for row in cursor.fetchall()]


def create_anonymous_chat(token: str, appeal_id: int, user_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT INTO anonymous_chats (token, appeal_id, user_id, created_at) VALUES (?, ?, ?, ?)",
            (token, appeal_id, user_id, datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        )
        conn.commit()


def create_vk_anonymous_chat(token: str, appeal_id: int, vk_user_id: int, operator_id: int):
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT INTO anonymous_chats (token, appeal_id, user_id, created_at, operator_id, status) VALUES (?, ?, ?, ?, ?, 'active')",
            (token, appeal_id, -abs(vk_user_id), now, operator_id)
        )
        conn.execute(
            "INSERT INTO vk_users (vk_user_id, token, created_at) VALUES (?, ?, ?) "
            "ON CONFLICT(vk_user_id) DO UPDATE SET token = excluded.token",
            (vk_user_id, token, now)
        )
        conn.commit()


def get_vk_chat(vk_user_id: int) -> dict | None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT c.token, c.appeal_id, c.status, c.operator_id, c.rating "
            "FROM vk_users v JOIN anonymous_chats c ON c.token = v.token WHERE v.vk_user_id = ?",
            (vk_user_id,)
        ).fetchone()
        return dict(row) if row else None


def get_vk_user_for_token(token: str) -> int | None:
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute("SELECT vk_user_id FROM vk_users WHERE token = ?", (token,)).fetchone()
        return row[0] if row else None


def get_vk_user_for_appeal(appeal_id: int) -> int | None:
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            "SELECT v.vk_user_id FROM vk_users v JOIN anonymous_chats c ON c.token = v.token WHERE c.appeal_id = ?",
            (appeal_id,)
        ).fetchone()
        return row[0] if row else None


def create_vk_appeal(vk_user_id: int, preview_text: str) -> int:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.execute(
            "INSERT INTO appeals (user_id, created_at, content_type, preview_text) VALUES (?, ?, 'text', ?)",
            (-abs(vk_user_id), now, preview_text[:500])
        )
        conn.commit()
        return cursor.lastrowid


def close_vk_chat(token: str):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("UPDATE anonymous_chats SET status = 'closed' WHERE token = ?", (token,))
        conn.commit()


def get_anonymous_chat(token: str) -> dict | None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT token, appeal_id, user_id, operator_id, status, rating, report_sent FROM anonymous_chats WHERE token = ?", (token,)
        ).fetchone()
        return dict(row) if row else None


def activate_anonymous_chat(token: str, operator_id: int) -> bool:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.execute(
            "UPDATE anonymous_chats SET operator_id = ?, status = 'active' WHERE token = ? AND status = 'new'",
            (operator_id, token)
        )
        conn.commit()
        return cursor.rowcount > 0


def finish_anonymous_chat(token: str):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("UPDATE anonymous_chats SET status = 'closed' WHERE token = ?", (token,))
        conn.commit()


def save_chat_message(token: str, sender_role: str, content_type: str, content: str):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT INTO anonymous_chat_messages (token, sender_role, content_type, content, created_at) VALUES (?, ?, ?, ?, ?)",
            (token, sender_role, content_type, content, datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        )
        conn.commit()


def get_chat_messages(token: str) -> list[dict]:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT sender_role, content_type, content, created_at FROM anonymous_chat_messages WHERE token = ? ORDER BY id",
            (token,)
        ).fetchall()
        return [dict(row) for row in rows]


def set_chat_rating(token: str, rating: int):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "UPDATE anonymous_chats SET rating = ? WHERE token = ? AND rating IS NULL",
            (rating, token)
        )
        conn.commit()


def claim_chat_report(token: str) -> bool:
    """Атомарно помечает отчёт отправленным, чтобы не было дублей таймера и оценки."""
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.execute(
            "UPDATE anonymous_chats SET report_sent = 1 WHERE token = ? AND report_sent = 0",
            (token,)
        )
        conn.commit()
        return cursor.rowcount > 0
