import logging
import sys
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from database import init_db
from bot import process_vk_event

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
app = FastAPI(title="VK Community Callback")


@app.post("/")
async def vk_callback(request: Request):
    try:
        init_db()
        event = await request.json()
        result = await process_vk_event(event)
        return PlainTextResponse(result)
    except Exception:
        logger.exception("VK callback failed")
        return PlainTextResponse("ok")
