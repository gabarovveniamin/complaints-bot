import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
VK_GROUP_TOKEN = os.getenv("VK_GROUP_TOKEN", "").strip()
VK_CONFIRMATION_CODE = os.getenv("VK_CONFIRMATION_CODE", "").strip()
VK_SECRET_KEY = os.getenv("VK_SECRET_KEY", "").strip()

# GROUP_CHAT_ID может быть числом (-100...) или строкой
_group_id_raw = os.getenv("GROUP_CHAT_ID", "").strip()
try:
    GROUP_CHAT_ID = int(_group_id_raw) if _group_id_raw else None
except ValueError:
    GROUP_CHAT_ID = None

_admin_id_raw = os.getenv("ADMIN_USER_ID", "").strip()
try:
    ADMIN_USER_ID = int(_admin_id_raw) if _admin_id_raw else None
except ValueError:
    ADMIN_USER_ID = None

if not BOT_TOKEN and not os.getenv("VERCEL"):
    raise ValueError("BOT_TOKEN не указан в файле .env!")
