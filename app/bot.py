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
            reply = process_voice_command(recognized, lang)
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


import re
from datetime import date
from decimal import Decimal, InvalidOperation


def _voice_id(text: str):
    match = re.search(r"(?:номер|id|ідентифікатор)?\\s*(\\d+)\\s*$", text.strip(), re.I)
    return int(match.group(1)) if match else None


def _field(text: str, *labels):
    for label in labels:
        m = re.search(r"(?:^|[,;]\\s*|\\s+)" + label + r"\\s*[:=]?\\s*(.+?)(?=\\s+(?:телефон|phone|email|пошта|ціна|price|одиниц|unit|кількість|quantity|дата|date|постачальник|supplier|товар|product)\\s*[:=]?|[,;]|$)", text, re.I)
        if m:
            return m.group(1).strip()
    return None


def process_voice_command(text: str, lang: str = "uk"):
    """Execute a deliberately limited, deterministic set of voice intents."""
    value = text.strip()
    low = value.lower()
    with SessionLocal() as db:
        # Read/list commands
        kind = detect_listing_command(value)
        if kind and any(w in low for w in ("покажи", "список", "переглянь", "show", "list", "view")):
            return get_listing(kind, lang)

        # Delete commands require an explicit numeric record ID.
        delete_map = [
            (("видали постачальника", "видалити постачальника", "delete supplier"), Supplier, "постачальника"),
            (("видали продукт", "видалити продукт", "видали товар", "видалити товар", "delete product"), Product, "продукт"),
            (("видали поставку", "видалити поставку", "delete delivery"), Delivery, "поставку"),
        ]
        for phrases, model, label in delete_map:
            if any(p in low for p in phrases):
                item_id = _voice_id(value)
                if not item_id:
                    return f"Назвіть ID {label}, наприклад: «видали {label} 12»."
                item = db.get(model, item_id)
                if not item:
                    return f"Запис з ID {item_id} не знайдено."
                db.delete(item)
                try:
                    db.commit()
                    return f"Запис {label} з ID {item_id} видалено."
                except Exception:
                    db.rollback()
                    return "Не вдалося видалити запис: він може використовуватися в інших поставках."

        # Add supplier: "додай постачальника назва Acme телефон ... email ..."
        if any(p in low for p in ("додай постачальника", "додати постачальника", "add supplier")):
            name = _field(value, "назва", "name") or re.sub(r"(?i)^.*?(?:додай|додати|add)\\s+постачальника?\\s*", "", value).strip()
            phone = _field(value, "телефон", "phone")
            email = _field(value, "email", "пошта")
            name = re.split(r"(?i)\\s+(?:телефон|phone|email|пошта)\\b", name)[0].strip(" ,.;")
            if not name:
                return "Назвіть постачальника. Наприклад: «Додай постачальника назва ТОВ Альфа телефон 0501234567»."
            item = Supplier(name=name[:200], phone=phone[:50] if phone else None, email=email[:254] if email else None)
            db.add(item); db.commit(); db.refresh(item)
            return f"Постачальника «{item.name}» додано. ID: {item.id}."

        # Add product
        if any(p in low for p in ("додай продукт", "додати продукт", "додай товар", "додати товар", "add product")):
            name = _field(value, "назва", "name") or re.sub(r"(?i)^.*?(?:додай|додати|add)\\s+(?:продукт|товар)\\s*", "", value).strip()
            name = re.split(r"(?i)\\s+(?:ціна|price|одиниц|unit)\\b", name)[0].strip(" ,.;")
            unit = _field(value, "одиниця", "одиниці", "unit")
            price_text = _field(value, "ціна", "price")
            if not name:
                return "Назвіть продукт. Наприклад: «Додай продукт назва Молоко ціна 45 одиниця літр»."
            try:
                price = Decimal(price_text.replace(",", ".")) if price_text else None
            except InvalidOperation:
                return "Не розпізнав ціну. Назвіть її числом."
            item = Product(name=name[:200], unit=unit[:40] if unit else None, price=price)
            db.add(item); db.commit(); db.refresh(item)
            return f"Продукт «{item.name}» додано. ID: {item.id}."

        # Add delivery, using existing supplier/product IDs to avoid ambiguous names.
        if any(p in low for p in ("додай поставку", "додати поставку", "add delivery")):
            supplier = _field(value, "постачальник", "supplier")
            product = _field(value, "товар", "продукт", "product")
            quantity = _field(value, "кількість", "quantity")
            delivery_date = _field(value, "дата", "date")
            try:
                sid, pid = int(supplier), int(product)
                qty = Decimal(quantity.replace(",", "."))
                ddate = date.fromisoformat(delivery_date) if delivery_date else date.today()
            except (TypeError, ValueError, InvalidOperation):
                return "Для поставки назвіть ID постачальника, ID продукту та кількість. Дату можна вказати у форматі РРРР-ММ-ДД."
            if not db.get(Supplier, sid) or not db.get(Product, pid):
                return "Не знайдено постачальника або продукт із вказаним ID."
            item = Delivery(supplier_id=sid, product_id=pid, quantity=qty, delivery_date=ddate)
            db.add(item); db.commit(); db.refresh(item)
            return f"Поставку додано. ID: {item.id}."

        # Edits are explicit and field-limited.
        edit_map = [
            (("редагуй постачальника", "зміни постачальника", "edit supplier"), Supplier, "supplier"),
            (("редагуй продукт", "зміни продукт", "редагуй товар", "edit product"), Product, "product"),
            (("редагуй поставку", "зміни поставку", "edit delivery"), Delivery, "delivery"),
        ]
        for phrases, model, label in edit_map:
            if any(p in low for p in phrases):
                item_id = _voice_id(value)
                item = db.get(model, item_id) if item_id else None
                if not item:
                    return "Назвіть ID запису наприкінці команди."
                changed = False
                name = _field(value, "назва", "name")
                phone = _field(value, "телефон", "phone")
                email = _field(value, "email", "пошта")
                price = _field(value, "ціна", "price")
                quantity = _field(value, "кількість", "quantity")
                if isinstance(item, (Supplier, Product)) and name:
                    item.name = name[:200]; changed = True
                if isinstance(item, Supplier) and phone:
                    item.phone = phone[:50]; changed = True
                if isinstance(item, Supplier) and email:
                    item.email = email[:254]; changed = True
                if isinstance(item, Product) and price:
                    try: item.price = Decimal(price.replace(",", ".")); changed = True
                    except InvalidOperation: return "Некоректне значення ціни."
                if isinstance(item, Delivery) and quantity:
                    try: item.quantity = Decimal(quantity.replace(",", ".")); changed = True
                    except InvalidOperation: return "Некоректна кількість."
                if not changed:
                    return "Не почув нових значень. Додайте назву, телефон, email, ціну або кількість до команди."
                db.commit()
                return f"Запис з ID {item_id} оновлено."

    if any(p in low for p in ("скасуй", "скасувати", "cancel")):
        return "Активної голосової операції немає."
    if any(p in low for p in ("питання", "запитай", "ask", "поясни", "що таке")):
        if not settings.openrouter_api_key:
            return "GPT недоступний: OPENROUTER_API_KEY не налаштовано."
        try:
            import httpx
            response = httpx.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={"Authorization": f"Bearer {settings.openrouter_api_key}", "Content-Type": "application/json"},
                json={"model": settings.openrouter_model, "messages":[
                    {"role":"system","content":"Відповідай коротко українською. Ти голосовий помічник системи обліку постачальників, продуктів і поставок."},
                    {"role":"user","content":value}
                ]}, timeout=45
            )
            response.raise_for_status()
            return response.json()["choices"][0]["message"]["content"].strip()
        except Exception:
            return "Не вдалося отримати відповідь GPT. Перевірте налаштування OpenRouter."
    return ("Команду не розпізнано. Спробуйте: покажи постачальників; додай постачальника; "
            "додай продукт; додай поставку; видали постачальника ID; редагуй продукт ID; запитай GPT.")
