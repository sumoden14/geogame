import sqlite3
from contextlib import contextmanager
from config import DATABASE_FILE

@contextmanager
def get_db_connection():
    """Контекстный менеджер для подключения к SQLite"""
    conn = sqlite3.connect(DATABASE_FILE)
    conn.row_factory = sqlite3.Row  # Чтобы обращаться к колонкам по имени
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()

def init_db():
    """Создание таблиц при первом запуске (если их нет)"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        # Таблица пользователей
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER UNIQUE NOT NULL,
                username TEXT,
                wins INTEGER DEFAULT 0,
                losses INTEGER DEFAULT 0
            )
        """)
        
        # Таблица активных игр
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS games (
                game_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                current_city TEXT,
                last_letter TEXT,
                status TEXT DEFAULT 'active',
                started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
            )
        """)
        
        # Таблица использованных городов в игре
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS used_cities (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                game_id INTEGER NOT NULL,
                city_name TEXT NOT NULL,
                FOREIGN KEY (game_id) REFERENCES games (game_id) ON DELETE CASCADE
            )
        """)
        
        print("✅ База данных SQLite инициализирована (файл: {})".format(DATABASE_FILE))

def get_or_create_user(telegram_id, username):
    """Возвращает user_id из БД, при необходимости создаёт пользователя"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        # Пытаемся найти пользователя
        cursor.execute(
            "SELECT user_id, wins, losses FROM users WHERE telegram_id = ?",
            (telegram_id,)
        )
        user = cursor.fetchone()
        
        if user:
            return dict(user)
        
        # Создаём нового пользователя
        cursor.execute(
            "INSERT INTO users (telegram_id, username) VALUES (?, ?)",
            (telegram_id, username)
        )
        user_id = cursor.lastrowid
        
        return {
            'user_id': user_id,
            'wins': 0,
            'losses': 0
        }

def create_new_game(user_id):
    """Создаёт новую игру, возвращает game_id"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO games (user_id) VALUES (?)",
            (user_id,)
        )
        game_id = cursor.lastrowid
        return game_id

def get_active_game(user_id):
    """Возвращает активную игру пользователя"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        # Получаем игру
        cursor.execute("""
            SELECT game_id, current_city, last_letter
            FROM games
            WHERE user_id = ? AND status = 'active'
            ORDER BY game_id DESC
            LIMIT 1
        """, (user_id,))
        game = cursor.fetchone()
        
        if not game:
            return None
        
        # Получаем использованные города
        cursor.execute("""
            SELECT city_name FROM used_cities WHERE game_id = ?
        """, (game['game_id'],))
        used_cities = [row['city_name'] for row in cursor.fetchall()]
        
        return {
            'game_id': game['game_id'],
            'current_city': game['current_city'],
            'last_letter': game['last_letter'],
            'used_cities': used_cities
        }

def update_game_after_move(game_id, last_city, last_letter, used_city_name):
    """Обновляет игру после хода (пользователя или бота)"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        # Обновляем текущий город и последнюю букву
        cursor.execute("""
            UPDATE games 
            SET current_city = ?, last_letter = ? 
            WHERE game_id = ?
        """, (last_city, last_letter, game_id))
        
        # Добавляем город в список использованных
        cursor.execute("""
            INSERT INTO used_cities (game_id, city_name) VALUES (?, ?)
        """, (game_id, used_city_name))

def finish_game(game_id, winner):
    """
    Завершает игру, обновляет статистику
    winner: 'user' or 'bot'
    """
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        # Получаем user_id
        cursor.execute("SELECT user_id FROM games WHERE game_id = ?", (game_id,))
        user_id = cursor.fetchone()['user_id']
        
        # Обновляем статус игры
        cursor.execute("UPDATE games SET status = 'finished' WHERE game_id = ?", (game_id,))
        
        # Обновляем статистику пользователя
        if winner == 'user':
            cursor.execute("UPDATE users SET wins = wins + 1 WHERE user_id = ?", (user_id,))
        else:
            cursor.execute("UPDATE users SET losses = losses + 1 WHERE user_id = ?", (user_id,))

def get_stats(telegram_id):
    """Возвращает статистику побед/поражений"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT wins, losses FROM users WHERE telegram_id = ?",
            (telegram_id,)
        )
        result = cursor.fetchone()
        return dict(result) if result else None

def get_all_active_games():
    """Возвращает все активные игры (для отладки)"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT game_id, user_id FROM games WHERE status = 'active'")
        return [dict(row) for row in cursor.fetchall()]

def close_all_games_for_user(user_id):
    """Закрывает все активные игры пользователя (принудительно)"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("UPDATE games SET status = 'finished' WHERE user_id = ? AND status = 'active'", (user_id,))
