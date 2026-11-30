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

# Оновлена структура категорій та дисциплін
CATEGORIES = {
    "Гуманітарні та соціально-економічні дисципліни": [
        "Історія медицини та медсестринства",
        "Історія та культура України",
        "Українська мова за професійним спрямуванням",
        "📚 Інші підручники",
    ],
    "Загальні навчальні та освітні дисципліни": [
        "Англійська мова",
        "Захист України",
        "Хімія",
        "📚 Інші підручники",
    ],
    "Клінічні дисципліни": [
        "Акушерство і гінекологія",
        "Лікувальна справа",
        "Медико-соціальна реабілітація",
        "Неврологія",
        "Педіатрія",
        "Психіатрія",
        "📚 Інші підручники",
    ],
    "Клінічні дисципліни — лікувальна справа": [
        "Акушерство і гінекологія",
        "Лікувальна справа",
        "Медико-соціальна реабілітація",
        "Медична та соціальна реабілітація",
        "Неврологія",
        "Основи медсестринства. Догляд за хворими",
        "Педіатрія",
        "Психіатрія",
        "📚 Інші підручники",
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
        "📚 Інші підручники",
    ],
    "Природничо-наукові дисципліни — лікувальна справа": [
        "Анатомія і фізіологія людини",
        "Медична хімія",
        "Мікробіологія з вірусологією та основами імунології",
        "Нутриціологія",
        "Основи психології міжособового спілкування",
        "📚 Інші підручники",
    ],
    "Природничо-наукові дисципліни — фармація": [
        "Техніка лабораторних робіт",
        "Технологія ліків",
        "Фармацевтична хімія",
        "📚 Інші підручники",
    ],
}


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


async def send_book_item(update: Update, book: dict, discipline_fallback: str = ""):
    title = book.get("title", "Без назви")
    disc = book.get("discipline") or discipline_fallback
    file_id = book.get("file_id")
    ext_link = book.get("external_link")

    msg_text = f"📖 **{title}**\
