import asyncio
import logging
import secrets
from datetime import timedelta
from io import BytesIO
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
    create_anonymous_chat,
    get_anonymous_chat,
    activate_anonymous_chat,
    finish_anonymous_chat,
    save_chat_message,
    get_chat_messages,
    set_chat_rating,
    claim_chat_report,
    get_vk_chat,
    create_vk_appeal,
    create_vk_anonymous_chat,
    get_vk_user_for_token,
    close_vk_chat,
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


def get_chat_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="🔒 Завершить чат")]],
        resize_keyboard=True
    )


def build_chat_pdf(appeal_id: int, messages: list[dict], rating: int) -> BytesIO:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas
    from reportlab.lib.utils import simpleSplit
    from pathlib import Path

    pdf = BytesIO()
    page = canvas.Canvas(pdf, pagesize=A4)
    width, height = A4
    font_name = "Helvetica"
    font_bold = "Helvetica-Bold"
    font_candidates = [
        Path("C:/Windows/Fonts/arial.ttf"), Path("C:/Windows/Fonts/arialbd.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ]
    regular_path, bold_path = next(((a, b) for a, b in zip(font_candidates[::2], font_candidates[1::2]) if a.exists() and b.exists()), (None, None))
    if regular_path:
        pdfmetrics.registerFont(TTFont("ChatFont", str(regular_path)))
        pdfmetrics.registerFont(TTFont("ChatFontBold", str(bold_path)))
        font_name, font_bold = "ChatFont", "ChatFontBold"

    y = height - 48
    page.setFont(font_bold, 15)
    page.drawString(48, y, f"Анонимный чат по обращению #{appeal_id:04d}")
    y -= 24
    page.setFont(font_name, 10)
    page.drawString(48, y, f"Оценка оператора: {rating}/5")
    y -= 28
    for item in messages:
        label = "Автор" if item["sender_role"] == "author" else "Оператор"
        stamp = f"{label} · {item['created_at']}"
        text = item["content"] or f"[{item['content_type']}]"
        page.setFont(font_bold, 10)
        page.drawString(48, y, stamp)
        y -= 15
        page.setFont(font_name, 10)
        for line in simpleSplit(text, font_name, 10, width - 96):
            if y < 48:
                page.showPage()
                y = height - 48
                page.setFont(font_name, 10)
            page.drawString(48, y, line)
            y -= 14
        y -= 10
        if y < 48:
            page.showPage()
            y = height - 48
    page.save()
    pdf.seek(0)
    return pdf


# ===================== ОБРАБОТЧИКИ КОМАНД И КНОПОК =====================

@dp.message(CommandStart(deep_link=True), F.chat.type == "private")
async def cmd_anonymous_chat_start(message: Message):
    """Открывает анонимный чат оператору по deep link из группы."""
    args = (message.text or "").split(maxsplit=1)
    payload = args[1] if len(args) > 1 else ""
    token = payload[len("chat_"):] if payload.startswith("chat_") else ""
    session = await asyncio.to_thread(get_anonymous_chat, token) if token else None
    if not session:
        await message.answer("Ссылка на анонимный чат недействительна или устарела.")
        return

    if session["status"] == "closed":
        await message.answer("Этот анонимный чат уже завершён.")
        return
    if session["status"] == "active" and session["operator_id"] != message.from_user.id:
        await message.answer("С этим обращением уже работает другой оператор.")
        return
    if session["status"] == "new":
        claimed = await asyncio.to_thread(activate_anonymous_chat, token, message.from_user.id)
        if not claimed:
            await message.answer("Не удалось открыть чат. Обновите ссылку в группе и попробуйте ещё раз.")
            return

    await asyncio.to_thread(set_user_state, message.from_user.id, f"operator:{token}")
    await asyncio.to_thread(set_user_state, session["user_id"], f"waiting_for_operator:{token}")
    await message.answer(
        f"💬 Анонимный чат по обращению #{session['appeal_id']:04d} открыт.\n"
        "Пишите сюда — сообщения пойдут только автору. Завершите чат кнопкой ниже.",
        reply_markup=get_chat_keyboard()
    )
    if session["status"] == "active":
        await bot.send_message(
            chat_id=session["user_id"],
            text=f"💬 Оператор начал анонимный чат по обращению #{session['appeal_id']:04d}.\n"
                 "Пишите сюда, чтобы ответить. Завершить переписку можно кнопкой ниже.",
            reply_markup=get_chat_keyboard()
        )


async def send_chat_report(session: dict, token: str, score: int | None):
    if not config.GROUP_CHAT_ID:
        logger.error("GROUP_CHAT_ID не настроен: отчёт по чату не отправлен")
        return
    if not await asyncio.to_thread(claim_chat_report, token):
        logger.info("Отчёт по чату %s уже отправлялся", token)
        return
    rating_text = f"{score}/5" if score is not None else "не оценено"
    caption = f"📋 Чат по обращению #{session['appeal_id']:04d} завершён. Оценка оператора: {rating_text}"
    try:
        # Сначала гарантированно отправляем группе сам результат оценки.
        await bot.send_message(chat_id=config.GROUP_CHAT_ID, text=caption)
        logger.info("Оценка по обращению #%04d отправлена в группу %s", session["appeal_id"], config.GROUP_CHAT_ID)
    except Exception:
        logger.exception("Не удалось отправить оценку в группу %s", config.GROUP_CHAT_ID)
        return

    try:
        messages = await asyncio.to_thread(get_chat_messages, token)
        if not messages:
            messages = [{
                "sender_role": "author", "content_type": "info",
                "content": "История переписки недоступна в хранилище Vercel.",
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            }]
        pdf = await asyncio.to_thread(build_chat_pdf, session["appeal_id"], messages, score or 0)
        await bot.send_document(
            chat_id=config.GROUP_CHAT_ID,
            document=(f"chat_{session['appeal_id']:04d}.pdf", pdf),
            caption=f"📄 История анонимной переписки · #{session['appeal_id']:04d}"
        )
    except Exception:
        logger.exception("Оценка отправлена, но не удалось сформировать или отправить PDF чата")
        try:
            messages = await asyncio.to_thread(get_chat_messages, token)
            report = [f"Текстовая история чата #{session['appeal_id']:04d}:"]
            for item in messages:
                label = "Автор" if item["sender_role"] == "author" else "Оператор"
                report.append(f"{label} · {item['created_at']}: {item['content'] or '[' + item['content_type'] + ']'}")
            if len(report) == 1:
                report.append("История переписки недоступна в хранилище Vercel.")
            await bot.send_message(chat_id=config.GROUP_CHAT_ID, text="\n".join(report)[:4000])
        except Exception:
            logger.exception("Не удалось отправить и текстовый отчёт в группу")


async def delayed_unrated_report(token: str):
    await asyncio.sleep(120)
    session = await asyncio.to_thread(get_anonymous_chat, token)
    if session and session["status"] == "closed" and session.get("rating") is None:
        await send_chat_report(session, token, None)


async def send_vk_message(vk_user_id: int, text: str):
    import aiohttp
    if not config.VK_GROUP_TOKEN:
        raise RuntimeError("VK_GROUP_TOKEN не настроен")
    async with aiohttp.ClientSession() as client:
        async with client.post(
            "https://api.vk.com/method/messages.send",
            data={
                "user_id": vk_user_id,
                "random_id": secrets.randbelow(2_000_000_000),
                "message": text,
                "access_token": config.VK_GROUP_TOKEN,
                "v": "5.199",
            },
        ) as response:
            result = await response.json()
            if "error" in result:
                raise RuntimeError(f"VK API error: {result['error']}")


async def process_vk_event(event: dict) -> str:
    if event.get("type") == "confirmation":
        return config.VK_CONFIRMATION_CODE
    if config.VK_SECRET_KEY and event.get("secret") != config.VK_SECRET_KEY:
        logger.warning("VK callback rejected: invalid secret")
        return "ok"
    if event.get("type") != "message_new":
        return "ok"

    obj = event.get("object", {})
    message = obj.get("message", obj)
    vk_user_id = message.get("from_id")
    text = (message.get("text") or "").strip()
    if not vk_user_id or vk_user_id <= 0:
        return "ok"

    session = await asyncio.to_thread(get_vk_chat, vk_user_id)
    if session and session["status"] == "closed":
        score_text = text.strip()
        if score_text in {"1", "2", "3", "4", "5"}:
            score = int(score_text)
            await asyncio.to_thread(set_chat_rating, session["token"], score)
            await send_vk_message(vk_user_id, f"Спасибо за оценку: {score}/5 ⭐")
            await send_chat_report(session, session["token"], score)
        else:
            await send_vk_message(vk_user_id, "Чат завершён. Чтобы оценить оператора, отправьте цифру от 1 до 5.")
        return "ok"
    if session and session["status"] == "active":
        token = session["token"]
        if text == "🔒 Завершить чат":
            await asyncio.to_thread(close_vk_chat, token)
            await asyncio.to_thread(set_user_state, session["operator_id"], None)
            await send_vk_message(vk_user_id, "🔒 Анонимный чат завершён. Напишите оценку работы оператора цифрой от 1 до 5.")
            return "ok"
        await asyncio.to_thread(save_chat_message, token, "author", "text", text or "[вложение]")
        await bot.send_message(session["operator_id"], f"💬 Анонимный ответ по обращению #{session['appeal_id']:04d}:")
        await bot.send_message(session["operator_id"], text or "[Пользователь прислал вложение в VK]")
        return "ok"

    token = secrets.token_urlsafe(24)
    if not config.ADMIN_USER_ID:
        logger.error("ADMIN_USER_ID должен быть задан, чтобы VK обращения получили оператора")
        return "ok"
    appeal_id = await asyncio.to_thread(create_vk_appeal, vk_user_id, text or "[вложение]")
    await asyncio.to_thread(create_vk_anonymous_chat, token, appeal_id, vk_user_id, config.ADMIN_USER_ID)
    await asyncio.to_thread(save_chat_message, token, "author", "text", text or "[вложение]")
    await send_vk_message(vk_user_id, "🛡️ Обращение принято анонимно. Оператор ответит сюда. Напишите «🔒 Завершить чат», чтобы закрыть чат.")
    if config.GROUP_CHAT_ID:
        await bot.send_message(
            config.GROUP_CHAT_ID,
            f"🚨 Новое VK обращение #{appeal_id:04d}\n🛡 Анонимное обращение\n"
            f"Оператор: ответьте командой /vkответ {appeal_id} текст"
        )
    return "ok"


def schedule_unrated_report(token: str):
    """Один таймер для обычного polling и serverless webhook вызовов."""
    try:
        loop = asyncio.get_running_loop()
        loop.call_later(120, lambda: asyncio.create_task(delayed_unrated_report(token)))
    except RuntimeError:
        logger.exception("Не удалось запланировать отложенный отчёт")


@dp.message(CommandStart(), F.chat.type == "private")
async def cmd_start(message: Message):
    """Приветственное сообщение при старте бота."""
    user_id = message.from_user.id if message.from_user else 0
    await asyncio.to_thread(set_user_state, user_id, None)

    welcome_text = (
        "👋 <b>Привет! Это бот оперотряда общежития.</b>\n\n"
        "Здесь ты можешь сообщить о нарушении, проблеме или происшествии. "
        "Жалоба и переписка передаются операторам анонимно: ник и Telegram ID в группу не отправляются.\n\n"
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


@dp.message(Command("vkответ"), F.chat.type.in_({"group", "supergroup"}))
async def cmd_vk_reply(message: Message):
    parts = (message.text or "").split(maxsplit=2)
    if len(parts) < 3 or not parts[1].isdigit():
        await message.answer("Формат: /vkответ НОМЕР текст ответа")
        return
    appeal_id, reply_text = int(parts[1]), parts[2]
    from database import get_vk_user_for_appeal
    vk_user_id = await asyncio.to_thread(get_vk_user_for_appeal, appeal_id)
    if not vk_user_id:
        await message.answer("Для этого обращения VK-чат не найден.")
        return
    await send_vk_message(vk_user_id, reply_text)
    session = await asyncio.to_thread(get_vk_chat, vk_user_id)
    if session:
        await asyncio.to_thread(save_chat_message, session["token"], "operator", "text", reply_text)
    await message.answer("Ответ отправлен автору анонимно.")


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
        "3. Бот зарегистрирует обращение под уникальным номером и передаст его без вашего профиля.\n"
        "4. Операторы смогут написать вам анонимно через специальную ссылку, а вы — ответить здесь."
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
            token = secrets.token_urlsafe(24)
            await asyncio.to_thread(create_anonymous_chat, token, appeal_id, user_id)
            bot_info = await bot.get_me()
            chat_url = f"https://t.me/{bot_info.username}?start=chat_{token}"
            header = (
                f"🚨 <b>Новое обращение #{appeal_id:04d}</b>\n"
                f"📅 <i>{now_str}</i>\n"
                f"🛡 <b>Анонимное обращение</b>\n"
                f"💬 <a href=\"{chat_url}\">Открыть анонимный чат с автором</a>\n"
                "────────────────────────"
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
        "🛡️ <b>Обращение принято анонимно!</b>\n\n"
        f"Ваша жалоба зарегистрирована под номером <b>#{appeal_id:04d}</b> "
        "и передана оперативному отряду.\n\n"
        "🤝 <i>Операторы не увидят ваш username и имя. Если потребуется уточнение, "
        "они напишут вам через анонимный чат.</i>"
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

    if message.text == "🔒 Завершить чат" and state and (
        state.startswith("operator:") or state.startswith("waiting_for_operator:")
    ):
        token = state.split(":", 1)[1]
        session = await asyncio.to_thread(get_anonymous_chat, token)
        if session and session["status"] == "active":
            await asyncio.to_thread(finish_anonymous_chat, token)
            await asyncio.to_thread(set_user_state, session["user_id"], f"rating:{token}")
            if session["operator_id"]:
                await asyncio.to_thread(set_user_state, session["operator_id"], None)
            await message.answer("🔒 Анонимный чат завершён.", reply_markup=get_main_keyboard())
            schedule_unrated_report(token)
            if user_id == session["user_id"]:
                try:
                    await bot.send_message(
                        session["operator_id"], "🔒 Автор завершил анонимный чат.",
                        reply_markup=get_main_keyboard()
                    )
                except TelegramAPIError:
                    logger.info("Собеседник недоступен при закрытии анонимного чата")
                await message.answer("Оцените работу оператора: напишите цифру от 1 до 5.")
            else:
                try:
                    await bot.send_message(
                        session["user_id"],
                        "🔒 Анонимный чат завершён. Оцените работу оператора: напишите цифру от 1 до 5."
                    )
                except TelegramAPIError:
                    logger.info("Автор недоступен для оценки чата")
        return

    if state and state.startswith("rating:"):
        token = state.split(":", 1)[1]
        session = await asyncio.to_thread(get_anonymous_chat, token)
        if message.text and message.text.strip() in {"1", "2", "3", "4", "5"} and session:
            score = int(message.text.strip())
            if session.get("rating") is not None:
                await message.answer("Оценка уже сохранена. Спасибо!")
                await asyncio.to_thread(set_user_state, user_id, None)
                return
            await asyncio.to_thread(set_chat_rating, token, score)
            await asyncio.to_thread(set_user_state, user_id, None)
            await message.answer(f"Спасибо за оценку: {score}/5 ⭐", reply_markup=get_main_keyboard())
            await send_chat_report(session, token, score)
        else:
            await message.answer("Пожалуйста, отправьте оценку цифрой от 1 до 5.")
        return

    if state and state.startswith("waiting_for_operator:"):
        token = state.split(":", 1)[1]
        session = await asyncio.to_thread(get_anonymous_chat, token)
        if session and session["status"] == "active":
            await asyncio.to_thread(save_chat_message, token, "author", str(message.content_type), message.text or message.caption or "")
            await bot.copy_message(
                chat_id=session["operator_id"], from_chat_id=message.chat.id,
                message_id=message.message_id
            )
            return
        await asyncio.to_thread(set_user_state, user_id, None)
        await message.answer("Этот чат уже завершён. Если нужна помощь, подайте новое обращение.", reply_markup=get_main_keyboard())
        return

    if state and state.startswith("operator:"):
        token = state.split(":", 1)[1]
        session = await asyncio.to_thread(get_anonymous_chat, token)
        if session and session["status"] == "active" and session["operator_id"] == user_id:
            await asyncio.to_thread(save_chat_message, token, "operator", str(message.content_type), message.text or message.caption or "")
            await bot.copy_message(
                chat_id=session["user_id"], from_chat_id=message.chat.id,
                message_id=message.message_id
            )
            return
        await asyncio.to_thread(set_user_state, user_id, None)
        await message.answer("Этот чат уже завершён.", reply_markup=get_main_keyboard())
        return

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
