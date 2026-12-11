import asyncio
import logging
from html import escape
from datetime import datetime

from aiogram import Bot, Dispatcher, F
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton

import config
from database import (
    init_db,
    create_appeal,
    set_user_state,
    get_user_state,
    start_pending_appeal,
    add_pending_message,
    get_pending_messages,
    delete_pending_appeal,
    register_user,
    get_all_users,
)

# Настройка логирования
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger(__name__)

# Инициализация бота и диспетчера
if config.BOT_TOKEN:
    bot = Bot(
        token=config.BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML)
    )
else:
    bot = None
dp = Dispatcher()


@dp.message.middleware()
async def track_private_user(handler, event: Message, data):
    """Регистрирует каждого пользователя, который написал боту."""
    if event.chat.type == "private" and event.from_user:
        await asyncio.to_thread(register_user, event.from_user.id)
    return await handler(event, data)


# ===================== КЛАВИАТУРЫ =====================

def get_main_keyboard() -> ReplyKeyboardMarkup:
    """Главная клавиатура бота."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📝 Подать жалобу")],
            [KeyboardButton(text="ℹ️ Как это работает")]
        ],
        resize_keyboard=True
    )


def get_cancel_keyboard() -> ReplyKeyboardMarkup:
    """Клавиатура завершения или отмены жалобы."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="✅ Завершить жалобу")],
            [KeyboardButton(text="❌ Отмена")]
        ],
        resize_keyboard=True
    )


# ===================== ОБРАБОТЧИКИ КОМАНД И КНОПОК =====================

@dp.message(CommandStart(), F.chat.type == "private")
async def cmd_start(message: Message):
    """Приветственное сообщение при старте бота."""
    user_id = message.from_user.id if message.from_user else 0
    await asyncio.to_thread(set_user_state, user_id, None)

    welcome_text = (
        "👋 <b>Привет! Это бот оперотряда общежития.</b>\n\n"
        "Здесь ты можешь сообщить о нарушении, проблеме или происшествии. "
        "Вместе с жалобой в группу оперотряда передаются имя, username и ID автора.\n\n"
        "👇 <b>Чтобы отправить обращение, нажми кнопку «📝 Подать жалобу» ниже.</b>"
    )
    await message.answer(welcome_text, reply_markup=get_main_keyboard())


@dp.message(Command("id", "getid"))
async def cmd_get_id(message: Message):
    """Команда для получения ID чата/группы для быстрой настройки .env."""
    chat_type = message.chat.type
    chat_id = message.chat.id
    response = (
        f"📋 <b>Информация о чате:</b>\n"
        f"• <b>Тип:</b> {chat_type}\n"
        f"• <b>ID:</b> <code>{chat_id}</code>\n\n"
    )
    if chat_type in ("group", "supergroup"):
        response += (
            f"👉 Чтобы пересылать жалобы в эту группу, укажите в <code>.env</code>:\n"
            f"<code>GROUP_CHAT_ID={chat_id}</code>"
        )
    else:
        response += (
            "Чтобы настроить отправку в группу, добавьте бота в нужную группу "
            "и отправьте туда команду <code>/id</code>."
        )

    await message.answer(response)


@dp.message(Command("broadcast"), F.chat.type == "private")
async def cmd_broadcast(message: Message):
    """Отправляет уведомление всем известным пользователям бота."""
    user_id = message.from_user.id if message.from_user else 0
    if config.ADMIN_USER_ID is None or user_id != config.ADMIN_USER_ID:
        await message.answer("❌ Эта команда доступна только администратору.")
        return

    text = message.text or ""
    parts = text.split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer(
            "Введите текст после команды, например:\n"
            "<code>/broadcast Прожмите /start, чтобы применить изменения.</code>"
        )
        return

    broadcast_text = parts[1].strip()
    user_ids = await asyncio.to_thread(get_all_users)
    sent = 0
    blocked = 0

    for target_user_id in user_ids:
        try:
            await bot.send_message(
                chat_id=target_user_id,
                text=escape(broadcast_text)
            )
            sent += 1
        except TelegramForbiddenError:
            blocked += 1
            logger.warning(
                f"Пользователь {target_user_id} заблокировал бота или удалил чат"
            )
        except TelegramAPIError as e:
            logger.error(f"Не удалось отправить уведомление пользователю {target_user_id}: {e}")
        await asyncio.sleep(0.05)

    await message.answer(
        f"✅ Рассылка завершена.\n"
        f"• Отправлено: <b>{sent}</b>\n"
        f"• Недоступно: <b>{blocked}</b>\n"
        f"• Всего пользователей: <b>{len(user_ids)}</b>"
    )


@dp.message(F.text.in_({"ℹ️ Как это работает", "Помощь"}), F.chat.type == "private")
@dp.message(Command("help"), F.chat.type == "private")
async def cmd_help(message: Message):
    """Справка по использованию бота."""
    help_text = (
        "ℹ️ <b>Как пользоваться ботом:</b>\n\n"
        "1. Нажмите кнопку <b>«📝 Подать жалобу»</b> (или команду /complaint).\n"
        "2. Отправьте описание ситуации, фото, видео или документ.\n"
        "3. Бот зарегистрирует обращение под уникальным номером и передаст оперотряду.\n"
        "4. В уведомлении будут указаны <b>ваш username, имя и Telegram ID</b>."
    )
    await message.answer(help_text, reply_markup=get_main_keyboard())


@dp.message(F.text == "❌ Отмена", F.chat.type == "private")
@dp.message(Command("cancel"), F.chat.type == "private")
async def cmd_cancel(message: Message):
    """Отмена текущего ввода жалобы."""
    user_id = message.from_user.id if message.from_user else 0
    await asyncio.to_thread(delete_pending_appeal, user_id)
    await asyncio.to_thread(set_user_state, user_id, None)

    await message.answer(
        "🚫 <b>Подача жалобы отменена.</b>\nЕсли захотите отправить обращение позже, просто нажмите кнопку ниже.",
        reply_markup=get_main_keyboard()
    )


@dp.message(F.text == "📝 Подать жалобу", F.chat.type == "private")
@dp.message(Command("complaint", "report", "appeal"), F.chat.type == "private")
async def cmd_make_complaint(message: Message):
    """Переход в режим ожидания жалобы от пользователя."""
    user_id = message.from_user.id if message.from_user else 0
    await asyncio.to_thread(start_pending_appeal, user_id)
    await asyncio.to_thread(set_user_state, user_id, "waiting_for_complaint")

    prompt_text = (
        "✍️ <b>Опишите суть вашей жалобы:</b>\n\n"
        "Укажите важные детали (номер комнаты, этаж, что произошло).\n"
        "Вы также можете отправить <b>фото, видео, голосовое сообщение или файл</b>.\n\n"
        "<i>Прикрепляйте текст, фото, видео или файл. Когда всё готово — нажмите "
        "«✅ Завершить жалобу».</i>\n"
        "<i>(Если передумали — нажмите кнопку «❌ Отмена» ниже)</i>"
    )
    await message.answer(prompt_text, reply_markup=get_cancel_keyboard())


# ================== ПРИЕМ И ОБРАБОТКА ОБРАЩЕНИЙ ==================

@dp.message(F.text == "✅ Завершить жалобу", F.chat.type == "private")
@dp.message(Command("finish", "done"), F.chat.type == "private")
async def finish_complaint(message: Message):
    """Завершает черновик жалобы и отправляет все сообщения в группу."""
    user_id = message.from_user.id if message.from_user else 0
    state = await asyncio.to_thread(get_user_state, user_id)

    if state != "waiting_for_complaint":
        await message.answer(
            "Нет незавершенной жалобы. Нажмите «📝 Подать жалобу», чтобы начать.",
            reply_markup=get_main_keyboard()
        )
        return

    pending_messages = await asyncio.to_thread(get_pending_messages, user_id)
    if not pending_messages:
        await message.answer(
            "Сначала прикрепите хотя бы одно сообщение к жалобе.",
            reply_markup=get_cancel_keyboard()
        )
        return

    first_message = pending_messages[0]
    appeal_id = await asyncio.to_thread(
        create_appeal,
        user_id,
        first_message["content_type"],
        first_message["preview_text"]
    )
    await asyncio.to_thread(delete_pending_appeal, user_id)
    await asyncio.to_thread(set_user_state, user_id, None)

    now_str = datetime.now().strftime("%d.%m.%Y в %H:%M")
    logger.info(
        f"Получено новое обращение #{appeal_id:04d} "
        f"(сообщений: {len(pending_messages)})"
    )

    if config.GROUP_CHAT_ID:
        try:
            from_user = message.from_user
            if from_user:
                username = f"@{from_user.username}" if from_user.username else "не указан"
                full_name = " ".join(
                    part for part in (from_user.first_name, from_user.last_name) if part
                )
                author_link = (
                    f'<a href="tg://user?id={from_user.id}">'
                    f"{escape(username)}</a>"
                )
                author_name = escape(full_name or "не указано")
                author_id = from_user.id
            else:
                author_link = "неизвестен"
                author_name = "неизвестно"
                author_id = "неизвестен"

            header = (
                f"🚨 <b>Новое обращение #{appeal_id:04d}</b>\n"
                f"👤 <b>Автор:</b> {author_link}\n"
                f"🏷 <b>Имя:</b> {author_name}\n"
                f"🆔 <b>Telegram ID:</b> <code>{author_id}</code>\n"
                f"📅 <i>{now_str}</i>\n"
                f"🔓 <i>Статус: Неанонимно</i>\n"
                f"────────────────────────"
            )
            await bot.send_message(chat_id=config.GROUP_CHAT_ID, text=header)
            for pending_message in pending_messages:
                await bot.copy_message(
                    chat_id=config.GROUP_CHAT_ID,
                    from_chat_id=message.chat.id,
                    message_id=pending_message["message_id"]
                )
            logger.info(
                f"Обращение #{appeal_id:04d} переслано в группу "
                f"{config.GROUP_CHAT_ID}"
            )
        except Exception as e:
            logger.error(f"Ошибка при пересылке обращения в группу: {e}")
    else:
        logger.warning(
            f"GROUP_CHAT_ID не настроен! Обращение #{appeal_id:04d} "
            "сохранено в базу данных."
        )

    confirmation_text = (
        "🛡️ <b>Обращение принято!</b>\n\n"
        f"Ваша жалоба зарегистрирована под номером <b>#{appeal_id:04d}</b> "
        "и передана оперативному отряду.\n\n"
        "🤝 <i>Спасибо за неравнодушие! Обращение передано вместе с данными "
        "вашего профиля. Ситуация будет проверена.</i>"
    )
    await message.answer(confirmation_text, reply_markup=get_main_keyboard())

@dp.message(F.chat.type == "private")
async def handle_private_message(message: Message):
    """
    Обрабатывает входящие сообщения в личном чате.
    Если пользователь нажал «Подать жалобу» — принимает обращение.
    Иначе — предлагает воспользоваться кнопкой.
    """
    user_id = message.from_user.id if message.from_user else 0
    state = await asyncio.to_thread(get_user_state, user_id)

    # Если пользователь НЕ нажимал "Подать жалобу"
    if state != "waiting_for_complaint":
        await message.answer(
            "👋 Чтобы отправить обращение оперативному отряду, "
            "нажмите кнопку <b>«📝 Подать жалобу»</b> ниже 👇",
            reply_markup=get_main_keyboard()
        )
        return

    # Пользователь находится в режиме подачи жалобы:
    content_type = message.content_type
    preview_text = message.text or message.caption or f"[{content_type}]"

    await asyncio.to_thread(
        add_pending_message,
        user_id,
        message.message_id,
        str(content_type),
        preview_text[:200]
    )

    await message.answer(
        "📎 <b>Сообщение прикреплено.</b>\n"
        "Можно добавить ещё одно сообщение или нажать «✅ Завершить жалобу».",
        reply_markup=get_cancel_keyboard()
    )


# ===================== ТОЧКА ВХОДА (ЛОКАЛЬНЫЙ ЗАПУСК) =====================

async def main():
    await asyncio.to_thread(init_db)
    logger.info("База данных инициализирована.")
    await bot.delete_webhook(drop_pending_updates=True)
    logger.info("Бот оперотряда запущен и ожидает обращений...")
    await dp.start_polling(bot)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Бот остановлен.")
