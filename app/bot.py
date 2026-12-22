import asyncio
import os
import tempfile
from io import BytesIO

import httpx
from gtts import gTTS
from sqlalchemy import select
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from app.config import settings
from app.database import SessionLocal
from app.models import Supplier, Product, Delivery, UserPreference


def get_lang(uid):
    with SessionLocal() as db:
        p = db.scalar(select(UserPreference).where(
            UserPreference.channel == "telegram",
            UserPreference.external_user_id == str(uid)
        ))
        return p.language if p else "uk"


def set_lang(uid, lang):
    with SessionLocal() as db:
        p = db.scalar(select(UserPreference).where(
            UserPreference.channel == "telegram",
            UserPreference.external_user_id == str(uid)
        ))
        if p:
            p.language = lang
        else:
            db.add(UserPreference(channel="telegram", external_user_id=str(uid), language=lang))
        db.commit()


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uk = get_lang(update.effective_user.id) == "uk"
    message = (
        "Вітаю! Надішліть голосове повідомлення або скористайтеся командами: "
        "/language uk|en, /suppliers, /products, /deliveries, /help"
        if uk else
        "Hello! Send a voice message or use: /language uk|en, "
        "/suppliers, /products, /deliveries, /help"
    )
    await update.message.reply_text(message)


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uk = get_lang(update.effective_user.id) == "uk"
    message = (
        "Голосові команди: «Покажи постачальників», «Покажи товари», "
        "«Покажи поставки». Можна говорити українською або англійською. "
        "Після розпізнавання я надішлю текстову та голосову відповідь."
        if uk else
        "Voice commands: “Show suppliers”, “Show products”, “Show deliveries”. "
        "Speak Ukrainian or English. I will reply with text and audio."
    )
    await update.message.reply_text(message)


async def language(update: Update, context: ContextTypes.DEFAULT_TYPE):
    lang = context.args[0].lower() if context.args else ""
    if lang not in ("uk", "en"):
        await update.message.reply_text("Використання: /language uk або /language en")
        return
    set_lang(update.effective_user.id, lang)
    await update.message.reply_text("Мову збережено." if lang == "uk" else "Language saved.")


def get_listing(kind, lang):
    models = {
        "suppliers": (Supplier, ["id", "name", "phone", "email"]),
        "products": (Product, ["id", "name", "unit", "price"]),
        "deliveries": (Delivery, ["id", "supplier_id", "product_id", "quantity", "delivery_date"]),
    }
    model, fields = models[kind]
    with SessionLocal() as db:
        rows = db.scalars(select(model).order_by(model.id).limit(20)).all()
        lines = [" | ".join(str(getattr(row, field)) for field in fields) for row in rows]
    if lines:
        return ("Ось записи:" if lang == "uk" else "Here are the records:") + "\n" + "\n".join(lines)
    return "Записів поки немає." if lang == "uk" else "There are no records yet."


async def listing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    kind = update.message.text.split()[0].lstrip("/")
    await update.message.reply_text(get_listing(kind, get_lang(update.effective_user.id)))


async def transcribe_voice(audio_bytes: bytes, filename: str = "voice.ogg", content_type: str = "audio/ogg"):
    if not settings.groq_api_key:
        raise RuntimeError("GROQ_API_KEY is not configured")
    async with httpx.AsyncClient(timeout=90) as client:
        response = await client.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {settings.groq_api_key}"},
            files={"file": (filename, audio_bytes, content_type)},
            data={"model": "whisper-large-v3-turbo", "response_format": "json"},
        )
        response.raise_for_status()
        return response.json().get("text", "").strip()


def detect_listing_command(text: str):
    value = text.lower()
    if any(word in value for word in ("постачальник", "постачальники", "поставщик", "поставщики", "supplier", "suppliers")):
        return "suppliers"
    if any(word in value for word in ("товар", "товари", "продукт", "продукти", "product", "products")):
        return "products"
    if any(word in value for word in ("поставк", "доставк", "delivery", "deliveries")):
        return "deliveries"
    return None


async def send_spoken_reply(update: Update, text: str, lang: str):
    path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as temp:
            path = temp.name
        await asyncio.to_thread(gTTS(text=text[:3000], lang="uk" if lang == "uk" else "en").save, path)
        with open(path, "rb") as audio_file:
            await update.message.reply_audio(audio=audio_file, title="Voice Assistant")
    finally:
        if path and os.path.exists(path):
            os.remove(path)


async def handle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    lang = get_lang(update.effective_user.id)
    if not settings.groq_api_key:
        await update.message.reply_text(
            "Для розпізнавання голосу ще не налаштовано GROQ_API_KEY."
            if lang == "uk" else
            "Voice recognition is not configured yet: GROQ_API_KEY is missing."
        )
        return
    status = await update.message.reply_text(
        "Розпізнаю голосове повідомлення..." if lang == "uk" else "Transcribing your voice message..."
    )
    try:
        telegram_file = await update.message.voice.get_file()
        audio = BytesIO()
        await telegram_file.download_to_memory(out=audio)
        recognized = await transcribe_voice(audio.getvalue())
        if not recognized:
            reply = "Не вдалося розпізнати мовлення. Спробуйте ще раз." if lang == "uk" else "I couldn't recognize the speech. Please try again."
        else:
            kind = detect_listing_command(recognized)
            if kind:
                reply = get_listing(kind, lang)
            else:
                reply = (
                    f"Я розпізнав: «{recognized}». Поки що доступні голосові команди для перегляду постачальників, товарів і поставок."
                    if lang == "uk" else
                    f"I heard: “{recognized}”. For now, voice commands can list suppliers, products and deliveries."
                )
        await status.edit_text(("Розпізнано: " if lang == "uk" else "Recognized: ") + (recognized or "—"))
        await update.message.reply_text(reply)
        await send_spoken_reply(update, reply, lang)
    except Exception:
        await status.edit_text(
            "Не вдалося обробити аудіо. Перевірте ключ Groq та спробуйте ще раз."
            if lang == "uk" else
            "Audio processing failed. Check the Groq key and try again."
        )


def main():
    if not settings.telegram_bot_token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not configured")
    if not SessionLocal:
        raise RuntimeError("DATABASE_URL is not configured")
    application = Application.builder().token(settings.telegram_bot_token).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("language", language))
    application.add_handler(CommandHandler(["suppliers", "products", "deliveries"], listing))
    application.add_handler(MessageHandler(filters.VOICE, handle_voice))
    application.run_polling()


if __name__ == "__main__":
    main()
