import os
import json
import base64
import logging
import asyncio
import aiohttp
from aiohttp import web
from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardMarkup,
    KeyboardButton,
)
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

# Налаштування логування
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)

# Отримання змінних середовища
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID_STR = os.getenv("ADMIN_ID")
ADMIN_ID = int(ADMIN_ID_STR) if ADMIN_ID_STR and ADMIN_ID_STR.isdigit() else 0

GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
GITHUB_REPO = os.getenv("GITHUB_REPO")
GITHUB_BRANCH = os.getenv("GITHUB_BRANCH", "main")
RENDER_EXTERNAL_URL = os.getenv("RENDER_EXTERNAL_URL", "").strip()

MAX_TELEGRAM_FILE_SIZE = 50 * 1024 * 1024  # 50 МБ

BACK_BTN = "🔙 Назад"
MAIN_MENU_BTN = "🏠 Головне меню"

# Структура категорій та дисциплін
CATEGORIES = {
    "Гуманітарні та соціально-економічні дисципліни": [
        "Іноземна мова за професійним спрямуванням",
        "Історія медицини та медсестринство",
        "Історія та культура України",
        "Українська мова за професійним спрямуванням",
    ],
    "Загальноосвітні дисципліни": [
        "Англійська мова",
        "Захист України",
        "Хімія",
        "Інші підручники",
    ],
    "Клінічні дисципліни — лікувальна справа": [
        "Акушерство і гінекологія",
        "Медична та соціальна реабілітація",
        "Неврологія",
        "Інші підручники з цієї спеціальності",
    ],
    "Клінічні дисципліни — сестринська справа": [
        "Акушерство і гінекологія",
        "Медико-соціальна реабілітація",
        "Медична та соціальна реабілітація",
        "Медсестринство в геронтології та геріатрії",
        "Медсестринство в інфектології",
        "Медсестринство в неврології",
        "Медсестринство в педіатрії",
        "Основи медсестринства. Догляд за хворими",
        "Психіатрія",
        "Інші підручники з цієї спеціальності",
    ],
    "Природничо-наукові дисципліни — лікувальна справа та сестринська справа": [
        "Анатомія і фізіологія людини",
        "Медична хімія",
        "Мікробіологія з вірусологією та основами імунології",
        "Нутриціологія",
        "Основи психології міжособового спілкування",
        "Інші підручники з цієї спеціальності",
    ],
    "Фармація": [
        "Техніка лабораторних робіт",
        "Технологія ліків",
        "Фармацевтична хімія",
        "Інші підручники з цієї спеціальності",
    ],
}

# Вкладені папки/розділи всередині конкретних дисциплін
SUBDISCIPLINES = {
    ("Гуманітарні та соціально-економічні дисципліни", "Іноземна мова за професійним спрямуванням"): [
        "Іноземна мова за професійним спрямуванням",
        "Додаткова література",
    ],
}


# --- БЕЗПЕЧНЕ ОЧИЩЕННЯ СЛУЖБОВИХ ПОВІДОМЛЕНЬ БОТА ---

async def safe_delete_message(bot, chat_id: int, message_id: int):
    if not message_id:
        return
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception:
        pass


async def cleanup_nav_messages(update: Update, context: ContextTypes.DEFAULT_TYPE, delete_user_msg: bool = False):
    chat_id = update.effective_chat.id
    bot = context.bot

    last_bot_msg_id = context.user_data.pop("last_bot_msg_id", None)
    await safe_delete_message(bot, chat_id, last_bot_msg_id)

    if delete_user_msg and update.message:
        await safe_delete_message(bot, chat_id, update.message.message_id)


async def send_nav_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    text: str,
    reply_markup=None,
    parse_mode: str = "Markdown",
    delete_user_msg: bool = True,
):
    await cleanup_nav_messages(update, context, delete_user_msg=delete_user_msg)
    sent = await update.effective_message.reply_text(
        text=text,
        reply_markup=reply_markup,
        parse_mode=parse_mode,
    )
    context.user_data["last_bot_msg_id"] = sent.message_id
    return sent


# --- РОБОТА З GITHUB API ---

async def load_books_from_github() -> list:
    if not GITHUB_TOKEN or not GITHUB_REPO:
        return []
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/books.json"
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github.v3+json",
    }
    async with aiohttp.ClientSession() as session:
        try:
            async with session.get(url, headers=headers) as response:
                if response.status == 200:
                    data = await response.json()
                    file_content = base64.b64decode(data["content"]).decode("utf-8")
                    return json.loads(file_content)
        except Exception as e:
            logger.error(f"Помилка завантаження books.json з GitHub: {e}")
    return []


async def save_books_to_github(books: list, commit_message: str):
    if not GITHUB_TOKEN or not GITHUB_REPO:
        return False
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/books.json"
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github.v3+json",
    }
    async with aiohttp.ClientSession() as session:
        try:
            sha = None
            async with session.get(url, headers=headers) as resp:
                if resp.status == 200:
                    file_data = await resp.json()
                    sha = file_data.get("sha")

            updated_content = json.dumps(books, ensure_ascii=False, indent=4)
            encoded_content = base64.b64encode(updated_content.encode("utf-8")).decode("utf-8")

            payload = {
                "message": commit_message,
                "content": encoded_content,
                "branch": GITHUB_BRANCH,
            }
            if sha:
                payload["sha"] = sha

            async with session.put(url, headers=headers, json=payload) as put_resp:
                if put_resp.status in [200, 201]:
                    return True
                else:
                    logger.error(f"Помилка збереження на GitHub: {await put_resp.text()}")
        except Exception as e:
            logger.error(f"Виняток при збереженні на GitHub: {e}")
    return False


# --- ПЕРЕВІРКА НА ДУБЛІКАТИ ДОКУМЕНТА ---

def find_duplicate_book(books: list, file_unique_id: str = None, file_id: str = None):
    for b in books:
        existing_uid = b.get("file_unique_id")
        existing_fid = b.get("file_id")
        if file_unique_id and existing_uid and file_unique_id == existing_uid:
            return b
        if file_id and existing_fid and file_id == existing_fid:
            return b
    return None


def deduplicate_books(books: list) -> list:
    seen_keys = set()
    unique = []
    for b in books:
        uid = b.get("file_unique_id")
        fid = b.get("file_id")
        key = ("uid", uid) if uid else (("fid", fid) if fid else None)
        if key:
            if key in seen_keys:
                continue
            seen_keys.add(key)
        unique.append(b)
    return unique


async def auto_remove_broken_book(book: dict):
    title = book.get("title", "Без назви")
    file_id = book.get("file_id")
    file_unique_id = book.get("file_unique_id")
    books = await load_books_from_github()
    updated = [
        b for b in books
        if not (
            (file_unique_id and b.get("file_unique_id") == file_unique_id)
            or (file_id and b.get("file_id") == file_id and b.get("title") == title)
        )
    ]
    if len(updated) != len(books):
        await save_books_to_github(updated, f"Auto-remove broken book: {title}")


async def send_book_item(update: Update, book: dict, discipline_fallback: str = "") -> bool:
    title = book.get("title", "Без назви")
    disc = book.get("discipline") or discipline_fallback
    file_id = book.get("file_id")

    if not file_id:
        await auto_remove_broken_book(book)
        return False

    msg_text = f"📖 **{title}**\nДисципліна: {disc}"
    try:
        await update.effective_message.reply_document(
            document=file_id,
            caption=msg_text,
            parse_mode="Markdown",
        )
        return True
    except Exception as e:
        logger.warning(f"Тихе автовидалення проблемного файлу «{title}»: {e}")
        await auto_remove_broken_book(book)
        return False


def get_after_books_keyboard(from_subdiscipline: bool):
    context_state = "viewing_subdiscipline_books" if from_subdiscipline else "viewing_discipline_books"
    return context_state, ReplyKeyboardMarkup(
        [
            [KeyboardButton(BACK_BTN)],
            [KeyboardButton(MAIN_MENU_BTN)],
        ],
        resize_keyboard=True,
    )


async def show_books_for_topic(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    category: str,
    topic_name: str,
    display_label: str = None,
    from_subdiscipline: bool = False,
):
    label = display_label or topic_name
    books = await load_books_from_github()
    filtered_books = deduplicate_books([
        b for b in books
        if b.get("category") == category
        and b.get("discipline") == topic_name
        and b.get("approved", True)
    ])

    next_state, after_kb = get_after_books_keyboard(from_subdiscipline)
    context.user_data["nav_state"] = next_state

    await cleanup_nav_messages(update, context, delete_user_msg=True)

    if not filtered_books:
        await send_nav_message(
            update,
            context,
            f"Розділ: **{label}**\n\nНаразі тут немає завантажених підручників.",
            reply_markup=after_kb,
            delete_user_msg=False,
        )
        return

    sent_count = 0
    for book in filtered_books:
        if sent_count == 0:
            await update.effective_message.reply_text(
                f"Розділ: **{label}**",
                reply_markup=after_kb,
                parse_mode="Markdown",
            )
        ok = await send_book_item(update, book, label)
        if ok:
            sent_count += 1

    if sent_count == 0:
        await send_nav_message(
            update,
            context,
            f"Розділ: **{label}**\n\nНаразі тут немає завантажених підручників.",
            reply_markup=after_kb,
            delete_user_msg=False,
        )


# --- КЛАВІАТУРИ ---

def get_main_menu(user_id: int):
    keyboard = [
        [KeyboardButton("📚 Підручники"), KeyboardButton("🔎 Пошук матеріалів")],
        [KeyboardButton("📤 Запропонувати файл"), KeyboardButton("ℹ️ Допомога")],
    ]
    if user_id == ADMIN_ID:
        keyboard.append([KeyboardButton("⚙️ Адмін-панель")])
    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True)


def get_categories_keyboard():
    keyboard = []
    for cat in CATEGORIES.keys():
        keyboard.append([KeyboardButton(cat)])
    keyboard.append([KeyboardButton(BACK_BTN)])
    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True)


def get_disciplines_keyboard(category_name: str):
    disciplines = CATEGORIES.get(category_name, [])
    keyboard = []
    for disc in disciplines:
        keyboard.append([KeyboardButton(disc)])
    keyboard.append([KeyboardButton(BACK_BTN)])
    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True)


def get_subdisciplines_keyboard(category_name: str, discipline_name: str):
    subs = SUBDISCIPLINES.get((category_name, discipline_name), [])
    keyboard = []
    for sub in subs:
        keyboard.append([KeyboardButton(sub)])
    keyboard.append([KeyboardButton(BACK_BTN)])
    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True)


# --- ОБРОБНИКИ КОМАНД ---

async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    context.user_data.clear()
    text = (
        "Вітаємо у спільній бібліотеці підручників Бериславського медичного фахового коледжу! 📚\n\n"
        "Тут можна переглядати навчальні матеріали, шукати підручники та пропонувати власні файли.\n\n"
        "Оберіть потрібний розділ:"
    )
    await send_nav_message(update, context, text, reply_markup=get_main_menu(user.id), delete_user_msg=False)


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "ℹ️ **Довідка користувача бібліотеки:**\n\n"
        "• **📚 Підручники** — перегляд матеріалів за категоріями та дисциплінами.\n"
        "• **🔎 Пошук матеріалів** — пошук за назвою або ключовим словом.\n"
        "• **📤 Запропонувати файл** — надіслати новий матеріал на перевірку адміністратору."
    )
    await send_nav_message(update, context, text, delete_user_msg=False)


async def show_books_for_deletion(update: Update, context: ContextTypes.DEFAULT_TYPE, category: str, discipline: str):
    books = await load_books_from_github()
    matched = [
        (idx, b) for idx, b in enumerate(books)
        if b.get("category") == category and b.get("discipline") == discipline
    ]

    if not matched:
        await send_nav_message(
            update,
            context,
            f"У розділі **{discipline}** немає підручників для видалення.",
            reply_markup=get_main_menu(update.effective_user.id),
        )
        return

    await cleanup_nav_messages(update, context, delete_user_msg=True)
    await update.effective_message.reply_text(
        f"🗑 **Видалення підручників**\nКатегорія: {category}\nРозділ: {discipline}\n\nОберіть підручник, який потрібно видалити:",
        reply_markup=get_main_menu(update.effective_user.id),
        parse_mode="Markdown",
    )

    for idx, book in matched:
        title = book.get("title", "Без назви")
        status = "✅ Схвалено" if book.get("approved", True) else "⏳ На перевірці"
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton(f"🗑 Видалити: {title[:40]}", callback_data=f"admin_del_{idx}")]
        ])
        await update.effective_message.reply_text(
            f"📖 **{title}**\nСтатус: {status}",
            reply_markup=kb,
            parse_mode="Markdown",
        )


async def handle_step_back(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    ud = context.user_data

    # Видалення: з підрозділу -> у дисципліни; з дисциплін -> у категорії; з категорій -> в адмін-панель
    if ud.get("delete_state") == "choosing_subdiscipline":
        cat = ud.get("delete_category")
        ud.pop("delete_discipline", None)
        ud["delete_state"] = "choosing_discipline"
        await send_nav_message(update, context, f"🗑 Категорія: **{cat}**\nОберіть дисципліну:", reply_markup=get_disciplines_keyboard(cat))
        return
    if ud.get("delete_state") == "choosing_discipline":
        ud.pop("delete_category", None)
        ud["delete_state"] = "choosing_category"
        await send_nav_message(update, context, "🗑 **Видалення підручника**\nОберіть категорію:", reply_markup=get_categories_keyboard())
        return
    if ud.get("delete_state") == "choosing_category":
        ud.pop("delete_state", None)
        await show_admin_panel(update, context)
        return

    # Завантаження: з підрозділу -> у дисципліни; з дисциплін -> у категорії; з категорій -> у головне меню
    if ud.get("upload_state") == "waiting_for_subdiscipline_upload":
        cat = ud.get("upload_category")
        ud.pop("upload_discipline", None)
        ud["upload_state"] = "waiting_for_discipline_upload"
        await send_nav_message(update, context, f"Категорія: **{cat}**\nОберіть дисципліну:", reply_markup=get_disciplines_keyboard(cat))
        return
    if ud.get("upload_state") == "waiting_for_discipline_upload":
        ud.pop("upload_category", None)
        ud["upload_state"] = "waiting_for_category_upload"
        await send_nav_message(update, context, "📄 Оберіть категорію для файлу:", reply_markup=get_categories_keyboard())
        return
    if ud.get("upload_state") == "waiting_for_category_upload":
        ud.pop("upload_state", None)
        await send_nav_message(update, context, "Головне меню:", reply_markup=get_main_menu(user.id))
        return

    # Навігація каталогом після перегляду підручників підрозділу -> назад у підрозділи
    if ud.get("nav_state") == "viewing_subdiscipline_books":
        cat = ud.get("selected_category")
        disc = ud.get("selected_discipline")
        ud["nav_state"] = "choosing_subdiscipline"
        await send_nav_message(
            update,
            context,
            f"Дисципліна: **{disc}**\nОберіть потрібний підрозділ:",
            reply_markup=get_subdisciplines_keyboard(cat, disc),
        )
        return

    # Навігація каталогом після перегляду підручників дисципліни -> назад у дисципліни
    if ud.get("nav_state") == "viewing_discipline_books":
        cat = ud.get("selected_category")
        ud["nav_state"] = "choosing_discipline"
        await send_nav_message(
            update,
            context,
            f"Категорія: **{cat}**\nОберіть дисципліну:",
            reply_markup=get_disciplines_keyboard(cat),
        )
        return

    # Навігація каталогом: з підрозділу -> у дисципліни; з дисциплін -> у категорії; з категорій -> у головне меню
    if ud.get("nav_state") == "choosing_subdiscipline":
        cat = ud.get("selected_category")
        ud.pop("selected_discipline", None)
        ud["nav_state"] = "choosing_discipline"
        await send_nav_message(update, context, f"Категорія: **{cat}**\nОберіть дисципліну:", reply_markup=get_disciplines_keyboard(cat))
        return
    if ud.get("nav_state") == "choosing_discipline":
        ud.pop("selected_category", None)
        ud["nav_state"] = "choosing_category"
        await send_nav_message(update, context, "Оберіть категорію:", reply_markup=get_categories_keyboard())
        return

    ud.clear()
    await send_nav_message(update, context, "Головне меню:", reply_markup=get_main_menu(user.id))


async def text_router(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    user = update.effective_user

    if text == MAIN_MENU_BTN or text == "🔙 Назад у головне меню":
        last_bot_msg_id = context.user_data.get("last_bot_msg_id")
        context.user_data.clear()
        if last_bot_msg_id:
            context.user_data["last_bot_msg_id"] = last_bot_msg_id
        await send_nav_message(update, context, "Головне меню:", reply_markup=get_main_menu(user.id))
        return

    if text == BACK_BTN or text in ("🔙 Назад до дисциплін", "🔙 Назад до категорій"):
        await handle_step_back(update, context)
        return

    if text == "📚 Підручники":
        context.user_data["nav_state"] = "choosing_category"
        await send_nav_message(update, context, "Оберіть категорію:", reply_markup=get_categories_keyboard())
    elif text == "🔎 Пошук матеріалів":
        context.user_data["waiting_for_search"] = True
        await send_nav_message(
            update,
            context,
            "Введіть назву підручника, дисципліни або ключове слово для пошуку:",
            reply_markup=get_main_menu(user.id),
        )
    elif text == "📤 Запропонувати файл" or text == "⚙️ Додати підручник":
        context.user_data["upload_state"] = "waiting_for_file"
        await send_nav_message(
            update,
            context,
            "Будь ласка, надішліть **PDF-файл** (до 50 МБ), який хочете додати:",
            reply_markup=get_main_menu(user.id),
        )
    elif text == "🗑 Видалити підручник" and user.id == ADMIN_ID:
        context.user_data["delete_state"] = "choosing_category"
        await send_nav_message(
            update,
            context,
            "🗑 **Видалення підручника**\nОберіть категорію:",
            reply_markup=get_categories_keyboard(),
        )
    elif text == "⚙️ Адмін-панель" and user.id == ADMIN_ID:
        await show_admin_panel(update, context)

    # --- ВИДАЛЕННЯ (АДМІН) ---
    elif context.user_data.get("delete_state") == "choosing_category" and user.id == ADMIN_ID:
        if text in CATEGORIES:
            context.user_data["delete_category"] = text
            context.user_data["delete_state"] = "choosing_discipline"
            await send_nav_message(
                update,
                context,
                f"🗑 Категорія: **{text}**\nОберіть дисципліну:",
                reply_markup=get_disciplines_keyboard(text),
            )
        else:
            await send_nav_message(update, context, "Будь ласка, оберіть категорію з кнопок нижче.", reply_markup=get_categories_keyboard())
    elif context.user_data.get("delete_state") == "choosing_discipline" and user.id == ADMIN_ID:
        del_cat = context.user_data.get("delete_category")
        if del_cat and text in CATEGORIES.get(del_cat, []):
            if (del_cat, text) in SUBDISCIPLINES:
                context.user_data["delete_discipline"] = text
                context.user_data["delete_state"] = "choosing_subdiscipline"
                await send_nav_message(
                    update,
                    context,
                    f"🗑 Дисципліна: **{text}**\nОберіть підрозділ:",
                    reply_markup=get_subdisciplines_keyboard(del_cat, text),
                )
            else:
                context.user_data.pop("delete_state", None)
                context.user_data.pop("delete_category", None)
                await show_books_for_deletion(update, context, del_cat, text)
        else:
            await send_nav_message(
                update,
                context,
                "Будь ласка, оберіть дисципліну з кнопок нижче.",
                reply_markup=get_disciplines_keyboard(del_cat),
            )
    elif context.user_data.get("delete_state") == "choosing_subdiscipline" and user.id == ADMIN_ID:
        del_cat = context.user_data.get("delete_category")
        del_disc = context.user_data.get("delete_discipline")
        subs = SUBDISCIPLINES.get((del_cat, del_disc), [])
        if text in subs:
            context.user_data.pop("delete_state", None)
            context.user_data.pop("delete_category", None)
            context.user_data.pop("delete_discipline", None)
            await show_books_for_deletion(update, context, del_cat, text)
        else:
            await send_nav_message(
                update,
                context,
                "Будь ласка, оберіть підрозділ з кнопок нижче.",
                reply_markup=get_subdisciplines_keyboard(del_cat, del_disc),
            )

    # --- ПОШУК ---
    elif context.user_data.get("waiting_for_search"):
        context.user_data["waiting_for_search"] = False
        await perform_search(update, context, text)

    # --- ЗАВАНТАЖЕННЯ ФАЙЛУ ---
    elif context.user_data.get("upload_state") == "waiting_for_category_upload":
        if text in CATEGORIES:
            context.user_data["upload_category"] = text
            context.user_data["upload_state"] = "waiting_for_discipline_upload"
            await send_nav_message(
                update,
                context,
                f"Категорія: **{text}**\nТепер оберіть дисципліну:",
                reply_markup=get_disciplines_keyboard(text),
            )
        else:
            await send_nav_message(update, context, "Будь ласка, оберіть категорію з кнопок нижче.", reply_markup=get_categories_keyboard())
    elif context.user_data.get("upload_state") == "waiting_for_discipline_upload":
        selected_cat = context.user_data.get("upload_category")
        if selected_cat and text in CATEGORIES.get(selected_cat, []):
            if (selected_cat, text) in SUBDISCIPLINES:
                context.user_data["upload_discipline"] = text
                context.user_data["upload_state"] = "waiting_for_subdiscipline_upload"
                await send_nav_message(
                    update,
                    context,
                    f"Дисципліна: **{text}**\nОберіть підрозділ для файлу:",
                    reply_markup=get_subdisciplines_keyboard(selected_cat, text),
                )
            else:
                context.user_data["upload_discipline"] = text
                context.user_data["upload_state"] = "waiting_for_title"
                default_name = context.user_data.get("default_title", "Підручник")
                await send_nav_message(
                    update,
                    context,
                    f"Дисципліна: **{text}**\n\n"
                    f"Введіть **назву підручника** текстом (або надішліть крапку `.`, щоб використати назву файлу: *{default_name}*):",
                    reply_markup=get_main_menu(user.id),
                )
        else:
            await send_nav_message(
                update,
                context,
                "Будь ласка, оберіть дисципліну з кнопок нижче.",
                reply_markup=get_disciplines_keyboard(selected_cat),
            )
    elif context.user_data.get("upload_state") == "waiting_for_subdiscipline_upload":
        selected_cat = context.user_data.get("upload_category")
        selected_disc = context.user_data.get("upload_discipline")
        subs = SUBDISCIPLINES.get((selected_cat, selected_disc), [])
        if text in subs:
            context.user_data["upload_discipline"] = text
            context.user_data["upload_state"] = "waiting_for_title"
            default_name = context.user_data.get("default_title", "Підручник")
            await send_nav_message(
                update,
                context,
                f"Розділ: **{text}**\n\n"
                f"Введіть **назву підручника** текстом (або надішліть крапку `.`, щоб використати назву файлу: *{default_name}*):",
                reply_markup=get_main_menu(user.id),
            )
        else:
            await send_nav_message(
                update,
                context,
                "Будь ласка, оберіть підрозділ з кнопок нижче.",
                reply_markup=get_subdisciplines_keyboard(selected_cat, selected_disc),
            )
    elif context.user_data.get("upload_state") == "waiting_for_title":
        await finalize_book_upload(update, context, text)

    # --- НАВІГАЦІЯ КАТАЛОГОМ ---
    elif context.user_data.get("nav_state") == "choosing_category":
        if text in CATEGORIES:
            context.user_data["selected_category"] = text
            context.user_data["nav_state"] = "choosing_discipline"
            await send_nav_message(
                update,
                context,
                f"Категорія: **{text}**\nОберіть дисципліну:",
                reply_markup=get_disciplines_keyboard(text),
            )
        else:
            await send_nav_message(update, context, "Будь ласка, оберіть категорію за допомогою кнопок нижче.", reply_markup=get_categories_keyboard())
    elif context.user_data.get("nav_state") == "choosing_discipline":
        selected_cat = context.user_data.get("selected_category")
        if selected_cat and text in CATEGORIES.get(selected_cat, []):
            if (selected_cat, text) in SUBDISCIPLINES:
                context.user_data["selected_discipline"] = text
                context.user_data["nav_state"] = "choosing_subdiscipline"
                await send_nav_message(
                    update,
                    context,
                    f"Дисципліна: **{text}**\nОберіть потрібний підрозділ:",
                    reply_markup=get_subdisciplines_keyboard(selected_cat, text),
                )
            else:
                await show_books_for_topic(update, context, selected_cat, text, from_subdiscipline=False)
        else:
            await send_nav_message(
                update,
                context,
                "Будь ласка, оберіть дисципліну з кнопок нижче.",
                reply_markup=get_disciplines_keyboard(selected_cat),
            )
    elif context.user_data.get("nav_state") == "choosing_subdiscipline":
        selected_cat = context.user_data.get("selected_category")
        selected_disc = context.user_data.get("selected_discipline")
        subs = SUBDISCIPLINES.get((selected_cat, selected_disc), [])
        if text in subs:
            await show_books_for_topic(
                update,
                context,
                selected_cat,
                text,
                display_label=f"{selected_disc} — {text}",
                from_subdiscipline=True,
            )
        else:
            await send_nav_message(
                update,
                context,
                "Будь ласка, оберіть підрозділ з кнопок нижче.",
                reply_markup=get_subdisciplines_keyboard(selected_cat, selected_disc),
            )
    else:
        await send_nav_message(update, context, "Скористайтеся кнопками меню нижче 👇", reply_markup=get_main_menu(user.id))


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    document = update.message.document
    if not document:
        return

    if document.file_size and document.file_size > MAX_TELEGRAM_FILE_SIZE:
        await send_nav_message(
            update,
            context,
            "⚠️ Цей файл завеликий для Telegram (понад 50 МБ), тому він не прикріплений до бібліотеки.",
            reply_markup=get_main_menu(update.effective_user.id),
            delete_user_msg=False,
        )
        return

    books = await load_books_from_github()
    duplicate = find_duplicate_book(books, file_unique_id=document.file_unique_id, file_id=document.file_id)
    if duplicate:
        dup_title = duplicate.get("title", "Без назви")
        dup_disc = duplicate.get("discipline", "не вказано")
        await send_nav_message(
            update,
            context,
            f"ℹ️ Цей файл уже є в бібліотеці як **«{dup_title}»** ({dup_disc}), тому дублікат не додано.",
            reply_markup=get_main_menu(update.effective_user.id),
            delete_user_msg=False,
        )
        return

    context.user_data["file_id"] = document.file_id
    context.user_data["file_unique_id"] = document.file_unique_id
    context.user_data["default_title"] = document.file_name or "Без назви"
    context.user_data["upload_state"] = "waiting_for_category_upload"

    await send_nav_message(
        update,
        context,
        "📄 Файл отримано! Тепер оберіть категорію для цього файлу:",
        reply_markup=get_categories_keyboard(),
        delete_user_msg=False,
    )


async def finalize_book_upload(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str):
    user = update.effective_user
    file_id = context.user_data.get("file_id")
    file_unique_id = context.user_data.get("file_unique_id")
    category = context.user_data.get("upload_category")
    discipline = context.user_data.get("upload_discipline")

    if text == ".":
        title = context.user_data.get("default_title", "Без назви")
    else:
        title = text

    books = await load_books_from_github()
    duplicate = find_duplicate_book(books, file_unique_id=file_unique_id, file_id=file_id)

    last_bot_msg_id = context.user_data.get("last_bot_msg_id")
    context.user_data.clear()
    if last_bot_msg_id:
        context.user_data["last_bot_msg_id"] = last_bot_msg_id

    if duplicate:
        dup_title = duplicate.get("title", "Без назви")
        await send_nav_message(
            update,
            context,
            f"ℹ️ Такий документ уже додано до бібліотеки (**«{dup_title}»**), повторний запис не створено.",
            reply_markup=get_main_menu(user.id),
        )
        return

    is_admin = (user.id == ADMIN_ID)

    new_book = {
        "title": title,
        "category": category,
        "discipline": discipline,
        "file_id": file_id,
        "file_unique_id": file_unique_id,
        "external_link": None,
        "approved": is_admin,
        "submitted_by": user.full_name,
    }

    books.append(new_book)
    book_idx = len(books) - 1
    await save_books_to_github(books, f"Add book: {title} ({discipline})")

    if is_admin:
        await send_nav_message(
            update,
            context,
            f"✅ Підручник успішно додано!\n\n"
            f"📚 Назва: **{title}**\n"
            f"📂 Категорія: {category}\n"
            f"📖 Дисципліна: {discipline}",
            reply_markup=get_main_menu(user.id),
        )
    else:
        await send_nav_message(
            update,
            context,
            "Дякуємо! Ваша пропозиція надіслана адміністратору на перевірку.",
            reply_markup=get_main_menu(user.id),
        )
        if ADMIN_ID:
            admin_text = (
                f"📥 **Нова пропозиція матеріалу!**\n"
                f"Від: {user.full_name}\n"
                f"Назва: {title}\n"
                f"Категорія: {category}\n"
                f"Дисципліна: {discipline}"
            )
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ Схвалити", callback_data=f"admin_approve_{book_idx}")]])
            await context.bot.send_document(
                chat_id=ADMIN_ID,
                document=file_id,
                caption=admin_text,
                reply_markup=kb,
                parse_mode="Markdown",
            )


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    try:
        await query.answer()
    except Exception:
        pass

    data = query.data
    try:
        if data.startswith("admin_approve_"):
            book_index = int(data.split("_")[2])
            books = await load_books_from_github()
            if 0 <= book_index < len(books):
                books[book_index]["approved"] = True
                success = await save_books_to_github(books, f"Approve book: {books[book_index].get('title')}")
                if success:
                    await query.message.edit_text("✅ Матеріал успішно схвалено та додано до бібліотеки!")
                else:
                    await query.message.edit_text("❌ Помилка збереження на GitHub.")
        elif data.startswith("admin_del_"):
            if query.from_user.id != ADMIN_ID:
                await query.message.edit_text("⛔ Недостатньо прав.")
                return
            book_index = int(data.split("_")[2])
            books = await load_books_from_github()
            if 0 <= book_index < len(books):
                removed = books.pop(book_index)
                removed_title = removed.get("title", "Без назви")
                success = await save_books_to_github(books, f"Delete book: {removed_title}")
                if success:
                    await query.message.edit_text(f"🗑 Підручник «{removed_title}» видалено з бібліотеки.")
                else:
                    await query.message.edit_text("❌ Помилка видалення на GitHub.")
            else:
                await query.message.edit_text("ℹ️ Цей підручник уже був видалений або список змінився.")
    except Exception as e:
        logger.error(f"Помилка в callback: {e}")


# --- ПОШУК ---

async def perform_search(update: Update, context: ContextTypes.DEFAULT_TYPE, keyword: str):
    books = await load_books_from_github()
    keyword_lower = keyword.lower()
    results = deduplicate_books([
        b for b in books
        if (
            keyword_lower in b.get("title", "").lower()
            or keyword_lower in b.get("discipline", "").lower()
            or keyword_lower in b.get("category", "").lower()
        )
        and b.get("approved", True)
    ])

    await cleanup_nav_messages(update, context, delete_user_msg=True)

    if not results:
        await send_nav_message(
            update,
            context,
            f"За запитом «{keyword}» нічого не знайдено.",
            reply_markup=get_main_menu(update.effective_user.id),
            delete_user_msg=False,
        )
        return

    sent_count = 0
    for book in results:
        if sent_count == 0:
            await update.effective_message.reply_text(
                f"Результати пошуку за запитом «{keyword}»:",
                reply_markup=get_main_menu(update.effective_user.id),
            )
        ok = await send_book_item(update, book)
        if ok:
            sent_count += 1

    if sent_count == 0:
        await send_nav_message(
            update,
            context,
            f"За запитом «{keyword}» нічого не знайдено.",
            reply_markup=get_main_menu(update.effective_user.id),
            delete_user_msg=False,
        )


# --- АДМІН-ПАНЕЛЬ ---

async def show_admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [
        [KeyboardButton("⚙️ Додати підручник"), KeyboardButton("🗑 Видалити підручник")],
        [KeyboardButton(BACK_BTN)],
    ]
    await send_nav_message(
        update,
        context,
        "⚙️ **Панель адміністратора:**\nОберіть дію:",
        reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True),
    )


# --- ФОНОВИЙ KEEP-ALIVE ТА ВЕБСЕРВЕР ДЛЯ RENDER ---

async def keep_alive_loop(port: int):
    target_url = RENDER_EXTERNAL_URL or f"http://127.0.0.1:{port}/"
    async with aiohttp.ClientSession() as session:
        while True:
            await asyncio.sleep(600)  # кожні 10 хвилин
            try:
                async with session.get(target_url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    logger.debug(f"Keep-alive ping ({target_url}): {resp.status}")
            except Exception as e:
                logger.warning(f"Keep-alive ping не вдався: {e}")


async def run_bot_and_server():
    if not BOT_TOKEN:
        logger.error("Помилка: BOT_TOKEN не встановлено у змінних середовища!")
        return

    app = web.Application()
    app.router.add_get("/", lambda req: web.Response(text="BMFK Study Library Bot is running!"))
    runner = web.AppRunner(app)
    await runner.setup()

    port = int(os.getenv("PORT", "10000"))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    logger.info(f"Вебсервер запущено на порту {port}")

    ping_task = asyncio.create_task(keep_alive_loop(port))

    try:
        while True:
            application = Application.builder().token(BOT_TOKEN).build()
            application.add_handler(CommandHandler("start", start_command))
            application.add_handler(CommandHandler("help", help_command))
            application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_router))
            application.add_handler(MessageHandler(filters.Document.ALL, handle_document))
            application.add_handler(CallbackQueryHandler(handle_callback))

            try:
                await application.initialize()
                await application.start()
                await application.updater.start_polling(
                    drop_pending_updates=True,
                    allowed_updates=Update.ALL_TYPES,
                )
                logger.info("Бот запущено в режимі Polling...")

                while application.updater.running:
                    await asyncio.sleep(10)
            except Exception as e:
                err_str = str(e)
                if "Conflict" in err_str:
                    logger.warning("Конфлікт сесії Telegram (інший екземпляр ще завершується), чекаємо 15 сек...")
                    await asyncio.sleep(15)
                else:
                    logger.error(f"Збій роботи бота, перезапуск через 5 секунд: {e}")
                    await asyncio.sleep(5)
            finally:
                try:
                    if application.updater.running:
                        await application.updater.stop()
                    await application.stop()
                    await application.shutdown()
                except Exception:
                    pass
    finally:
        ping_task.cancel()
        await runner.cleanup()


def main():
    try:
        asyncio.run(run_bot_and_server())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
