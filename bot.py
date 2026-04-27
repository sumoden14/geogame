import asyncio
import logging
import aiohttp
from aiogram import Bot, Dispatcher, types
from aiogram.filters import Command
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

import config 
from database import (
    init_db, get_or_create_user, create_new_game, get_active_game,
    update_game_after_move, finish_game, get_stats, close_all_games_for_user
)
from cities_base import city_exists_local, get_cities_by_letter, normalize_city_name

# Настройка логирования
logging.basicConfig(level=logging.INFO)

bot = Bot(token=config.BOT_TOKEN)
dp = Dispatcher()

# Словарь для хранения задач таймеров
user_timers = {}

# Состояния FSM
class GameStates(StatesGroup):
    waiting_for_city = State()

# === Вспомогательные функции ===

def get_last_letter(city: str) -> str:
    """Возвращает последнюю букву города для следующего хода"""
    city = normalize_city_name(city)
    if not city:
        return ''
    # Исключения: если заканчивается на 'ь', 'ъ', 'ы', берём предпоследнюю
    last_char = city[-1]
    if last_char in ('ь', 'ъ', 'ы'):
        if len(city) > 1:
            return city[-2]
        else:
            return last_char
    return last_char

async def check_city_geonames(city_name: str) -> bool:
    """Проверяет существование города через GeoNames API (если указан username)"""
    if not config.GEONAMES_USERNAME:
        return False
    
    url = (
        "http://api.geonames.org/searchJSON"
        f"?q={city_name}&maxRows=1&username={config.GEONAMES_USERNAME}"
    )
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=5) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    if data.get('geonames'):
                        return True
    except Exception as e:
        logging.error(f"GeoNames API error: {e}")
    return False

async def validate_city(city: str, last_letter: str, used_cities: list) -> tuple:
    """
    Проверяет корректность города.
    Возвращает (is_valid, error_message)
    """
    city_norm = normalize_city_name(city)
    
    # 1. Проверка на пустоту
    if not city_norm:
        return False, "Название города не может быть пустым."

    # 2. Проверка первой буквы
    expected_letter = normalize_city_name(last_letter)
    if not city_norm or city_norm[0] != expected_letter:
        return False, f"Город должен начинаться на букву '{last_letter.upper()}'."

    # 3. Проверка на повторное использование
    used_lower = [normalize_city_name(c) for c in used_cities if c]
    if city_norm in used_lower:
        return False, f"Город '{city}' уже был использован в этой игре."

    # 4. Проверка существования (сначала локальная база, потом API)
    exists = city_exists_local(city_norm)
    if not exists:
        exists = await check_city_geonames(city_norm)
    if not exists:
        return False, f"Город '{city}' не найден. Проверьте название или попробуйте другой."

    return True, None

async def bot_move(last_letter: str, used_cities: list) -> str | None:
    """
    Бот выбирает город на заданную букву, исключая использованные.
    Возвращает название города или None, если город не найден.
    """
    letter = normalize_city_name(last_letter)
    candidates = get_cities_by_letter(letter)
    used_lower = [normalize_city_name(c) for c in used_cities if c]
    
    for city in candidates:
        city_norm = normalize_city_name(city)
        if city_norm not in used_lower:
            return city
    return None

async def start_game_for_user(user_id: int, message: Message, state: FSMContext):
    """Инициирует новую игру"""
    # Закрываем старые активные игры
    close_all_games_for_user(user_id)
    
    game_id = create_new_game(user_id)
    await message.answer(
        "🎮 *Игра «Города» началась!*\n\n"
        "Я называю первый город: *Москва*\n"
        "Вам нужно назвать город на букву *«А»*.\n\n"
        "Команды:\n"
        "🏳️ /give_up - сдаться\n"
        "💡 /hint - подсказка\n"
        "📊 /stats - статистика",
    )
    # Сохраняем первый ход
    update_game_after_move(game_id, "Москва", "а", "Москва")
    await state.set_state(GameStates.waiting_for_city)
    
    # Запускаем таймер на первый ход пользователя
    task = asyncio.create_task(handle_timeout(message.from_user.id, user_id, game_id, state))
    user_timers[message.from_user.id] = task

async def handle_timeout(telegram_id: int, user_id: int, game_id: int, state: FSMContext):
    """Обработчик истечения времени на ход (60 секунд)"""
    await asyncio.sleep(60)
    # Проверяем, не был ли таймер отменён
    if user_timers.get(telegram_id) == asyncio.current_task():
        finish_game(game_id, 'bot')
        await bot.send_message(telegram_id, "⏰ *Время вышло! Вы проиграли этот раунд.*\nНачните новую игру командой /start_game")
        await state.clear()
        if telegram_id in user_timers:
            del user_timers[telegram_id]

# === Обработчики команд ===

@dp.message(Command("start"))
async def cmd_start(message: Message):
    get_or_create_user(message.from_user.id, message.from_user.username)
    await message.answer(
        "🏙️ *Привет! Я бот для игры в «Города»!*\n\n"
        "Правила простые:\n"
        "1. Я называю город\n"
        "2. Вы называете город на последнюю букву моего города\n"
        "3. Города не должны повторяться\n\n"
        "▶️ /start_game - начать игру\n"
        "❓ /help - помощь",
    )

@dp.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer(
        "📖 *Помощь по командам:*\n\n"
        "/start_game - начать новую игру\n"
        "/give_up - сдаться в текущей игре\n"
        "/hint - получить подсказку (город, который может подойти)\n"
        "/stats - показать статистику побед и поражений\n"
        "/help - показать это сообщение\n\n"
        "Просто отправьте название города в чат во время игры.",
    )

@dp.message(Command("start_game"))
async def cmd_start_game(message: Message, state: FSMContext):
    telegram_id = message.from_user.id
    user = get_or_create_user(telegram_id, message.from_user.username)
    await start_game_for_user(user['user_id'], message, state)

@dp.message(Command("give_up"))
async def cmd_give_up(message: Message, state: FSMContext):
    telegram_id = message.from_user.id
    user = get_or_create_user(telegram_id, message.from_user.username)
    game = get_active_game(user['user_id'])
    
    if not game:
        await message.answer("❌ У вас нет активной игры. Начните новую командой /start_game")
        return
    
    finish_game(game['game_id'], 'bot')
    if telegram_id in user_timers:
        user_timers[telegram_id].cancel()
        del user_timers[telegram_id]
    await state.clear()
    await message.answer("🏳️ Вы сдались. Бот победил.\nНачните новую игру /start_game")

@dp.message(Command("stats"))
async def cmd_stats(message: Message):
    telegram_id = message.from_user.id
    stats = get_stats(telegram_id)
    if stats:
        await message.answer(
            f"📊 *Ваша статистика:*\n"
            f"🏆 Побед: {stats['wins']}\n"
            f"💔 Поражений: {stats['losses']}",
        )
    else:
        await message.answer("📊 У вас пока нет завершённых игр.")

@dp.message(Command("hint"))
async def cmd_hint(message: Message):
    telegram_id = message.from_user.id
    user = get_or_create_user(telegram_id, message.from_user.username)
    game = get_active_game(user['user_id'])
    
    if not game:
        await message.answer("❌ Нет активной игры. Начните /start_game")
        return
    
    last_letter = game['last_letter']
    used = game['used_cities'] if game['used_cities'] else []
    hint_city = await bot_move(last_letter, used)
    
    if hint_city:
        await message.answer(f"💡 *Подсказка:* Попробуйте город *{hint_city.capitalize()}* на букву '{last_letter.upper()}'")
    else:
        await message.answer("😔 Подсказок нет... Я сам не могу найти подходящий город. Возможно, вы выиграете!")

# === Обработчик текстовых сообщений (ход пользователя) ===

@dp.message(GameStates.waiting_for_city)
async def handle_user_city(message: Message, state: FSMContext):
    telegram_id = message.from_user.id
    user = get_or_create_user(telegram_id, message.from_user.username)
    game = get_active_game(user['user_id'])
    
    if not game:
        await message.answer("❌ У вас нет активной игры. Начните /start_game")
        await state.clear()
        return
    
    # Отменяем предыдущий таймер
    if telegram_id in user_timers:
        user_timers[telegram_id].cancel()
        del user_timers[telegram_id]
    
    city = message.text.strip()
    used_cities = game['used_cities'] if game['used_cities'] else []
    last_letter = game['last_letter']
    
    # Валидация
    is_valid, error_msg = await validate_city(city, last_letter, used_cities)
    if not is_valid:
        await message.answer(f"❌ {error_msg}\nПопробуйте ещё раз. Осталось ~60 секунд.")
        # Запускаем новый таймер
        task = asyncio.create_task(handle_timeout(telegram_id, user['user_id'], game['game_id'], state))
        user_timers[telegram_id] = task
        return
    
    # Ход пользователя принят
    await message.answer(f"✅ Принято! Ваш город: *{city.capitalize()}*")
    
    # Обновляем игру после хода пользователя
    new_last_letter = get_last_letter(city)
    update_game_after_move(game['game_id'], city, new_last_letter, city)
    
    # Ход бота
    bot_city = await bot_move(new_last_letter, used_cities + [city])
    
    if bot_city is None:
        # Бот не нашёл город -> пользователь победил
        finish_game(game['game_id'], 'user')
        await message.answer(
            f"🎉 *Поздравляю! Вы победили!*\n"
            f"Я не смог найти город на букву '{new_last_letter.upper()}'. Игра окончена.\n"
            f"Начните новую: /start_game",
        )
        await state.clear()
        return
    
    # Бот нашёл город
    bot_last_letter = get_last_letter(bot_city)
    await message.answer(
        f"🤖 Мой ход: *{bot_city.capitalize()}*\n"
        f"Теперь ваш ход на букву *'{bot_last_letter.upper()}'*",
    )
    update_game_after_move(game['game_id'], bot_city, bot_last_letter, bot_city)
    
    # Запускаем таймер на следующий ход пользователя
    task = asyncio.create_task(handle_timeout(telegram_id, user['user_id'], game['game_id'], state))
    user_timers[telegram_id] = task

# Обработчик неизвестных команд
@dp.message()
async def unknown_message(message: Message):
    await message.answer("🤔 Я не понимаю. Используйте /help для списка команд или /start_game для начала игры.")

# === Запуск ===

async def main():
    # Инициализируем базу данных (создаётся файл city_bot.db)
    init_db()
    print("🤖 Бот для игры в 'Города' запущен!")
    print(f"📁 База данных: {config.DATABASE_FILE}")
    print("💡 Команды: /start, /help, /start_game, /stats")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
