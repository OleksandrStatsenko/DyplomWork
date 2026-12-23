import asyncio
import csv
import os
import re
import tempfile
from datetime import date
from decimal import Decimal, InvalidOperation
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
        "Вітаю! Голосові та текстові команди для обліку постачань.\n"
        "/addsupplier, /addproduct, /adddelivery — додати записи;\n"
        "/viewsuppliers, /viewproducts, /viewdeliveries — перегляд;\n"
        "/deletesupplier ID, /deleteproduct ID, /deletedelivery ID — видалення з підтвердженням;\n"
        "/editsupplier ID, /editproduct ID, /editdelivery ID — редагування;\n"
        "/ask запитання — Gemini; /exportdeliveries — експорт CSV; /cancel — скасувати; /help."
        if uk else
        "Hello! Use voice or text commands. /addsupplier, /addproduct, /adddelivery; "
        "/viewsuppliers, /viewproducts, /viewdeliveries; /delete... ID; /edit... ID; "
        "/ask question; /exportdeliveries; /cancel; /help."
    )
    await update.message.reply_text(message)


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uk = get_lang(update.effective_user.id) == "uk"
    message = (
        "Команди: /addsupplier, /addproduct, /adddelivery; /viewsuppliers, /viewproducts, /viewdeliveries; "
        "/deletesupplier ID, /deleteproduct ID, /deletedelivery ID; /editsupplier ID, /editproduct ID, "
        "/editdelivery ID; /ask запитання; /exportdeliveries; /cancel. "
        "Також можна надсилати звичайний текст або голосові запити: покажи, знайди, додай, редагуй, видали."
        if uk else
        "Commands: /addsupplier, /addproduct, /adddelivery; /viewsuppliers, /viewproducts, /viewdeliveries; "
        "/deletesupplier ID, /deleteproduct ID, /deletedelivery ID; /editsupplier ID, /editproduct ID, "
        "/editdelivery ID; /ask question; /exportdeliveries; /cancel."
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
            data={"model": "whisper-large-v3-turbo", "response_format": "json", "language": "uk"},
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
            reply = process_voice_command(recognized, lang, f"telegram:{update.effective_user.id}")
        await status.edit_text(("Розпізнано: " if lang == "uk" else "Recognized: ") + (recognized or "—"))
        await update.message.reply_text(reply)
        await send_spoken_reply(update, reply, lang)
    except Exception:
        await status.edit_text(
            "Не вдалося обробити аудіо. Перевірте ключ Groq та спробуйте ще раз."
            if lang == "uk" else
            "Audio processing failed. Check the Groq key and try again."
        )



def export_deliveries_csv():
    """Return all deliveries as a UTF-8 CSV file."""
    output = BytesIO()
    import csv as csv_module
    import io
    text_buffer = io.StringIO(newline="")
    writer = csv_module.writer(text_buffer)
    writer.writerow(["id", "supplier_id", "product_id", "quantity", "delivery_date", "notes"])
    with SessionLocal() as db:
        rows = db.scalars(select(Delivery).order_by(Delivery.delivery_date.desc(), Delivery.id)).all()
        for row in rows:
            writer.writerow([row.id, row.supplier_id, row.product_id, row.quantity, row.delivery_date, row.notes or ""])
    output.write(text_buffer.getvalue().encode("utf-8-sig"))
    output.seek(0)
    return output


async def export_deliveries_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    file_data = export_deliveries_csv()
    await update.message.reply_document(
        document=file_data,
        filename="deliveries_export.csv",
        caption="Експорт поставок у CSV."
    )


async def legacy_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    command = update.message.text.split()[0].split("@")[0].lower()
    args = context.args
    aliases = {
        "/addsupplier": "додай постачальника",
        "/addproduct": "додай продукт",
        "/adddelivery": "додай поставку",
        "/viewsuppliers": "покажи постачальників",
        "/viewproducts": "покажи продукти",
        "/viewdeliveries": "покажи поставки",
        "/deletesupplier": "видали постачальника",
        "/deleteproduct": "видали продукт",
        "/deletedelivery": "видали поставку",
        "/editsupplier": "редагуй постачальника",
        "/editproduct": "редагуй продукт",
        "/editdelivery": "редагуй поставку",
        "/cancel": "скасувати",
    }
    if command == "/ask":
        phrase = "запитай " + " ".join(args)
    else:
        phrase = aliases.get(command, "")
        if args:
            phrase += " " + " ".join(args)
    if not phrase:
        await update.message.reply_text("Невідома команда. Надішліть /help для списку.")
        return
    lang = get_lang(update.effective_user.id)
    reply = process_voice_command(phrase, lang, f"telegram:{update.effective_user.id}")
    await update.message.reply_text(reply)


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return
    lang = get_lang(update.effective_user.id)
    reply = process_voice_command(update.message.text, lang, f"telegram:{update.effective_user.id}")
    await update.message.reply_text(reply)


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
    application.add_handler(CommandHandler("exportdeliveries", export_deliveries_command))
    application.add_handler(CommandHandler(
        ["addsupplier", "addproduct", "adddelivery", "viewsuppliers", "viewproducts",
         "viewdeliveries", "deletesupplier", "deleteproduct", "deletedelivery",
         "editsupplier", "editproduct", "editdelivery", "ask", "cancel"],
        legacy_command
    ))
    application.add_handler(MessageHandler(filters.VOICE, handle_voice))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    application.run_polling()


if __name__ == "__main__":
    main()


_UK_NUMBER_WORDS = {
    "нуль": 0, "один": 1, "одна": 1, "одне": 1, "одного": 1,
    "два": 2, "дві": 2, "три": 3, "трьох": 3, "чотири": 4,
    "п'ять": 5, "пять": 5, "шість": 6, "сім": 7, "вісім": 8,
    "дев'ять": 9, "девять": 9, "десять": 10, "одинадцять": 11,
    "дванадцять": 12, "тринадцять": 13, "чотирнадцять": 14,
    "п'ятнадцять": 15, "пятнадцять": 15, "шістнадцять": 16,
    "сімнадцять": 17, "вісімнадцять": 18, "дев'ятнадцять": 19,
    "девятнадцять": 19, "двадцять": 20, "тридцять": 30,
    "сорок": 40, "п'ятдесят": 50, "пятдесят": 50, "шістдесят": 60,
    "сімдесят": 70, "вісімдесят": 80, "дев'яносто": 90,
    "девяносто": 90, "сто": 100, "двісті": 200, "триста": 300,
    "чотириста": 400, "п'ятсот": 500, "пятсот": 500,
    "шістсот": 600, "сімсот": 700, "вісімсот": 800, "дев'ятсот": 900,
}

def _spoken_integer(text: str):
    cleaned = _norm(text).replace("-", " ")
    if cleaned.isdigit():
        return int(cleaned)
    tokens = cleaned.split()
    if not tokens or any(token not in _UK_NUMBER_WORDS for token in tokens):
        return None
    total = current = 0
    for token in tokens:
        number = _UK_NUMBER_WORDS[token]
        if number >= 1000:
            total += current * number
            current = 0
        else:
            current += number
    return total + current

def _voice_id(text: str):
    # Accept numeric IDs and Ukrainian number words at the end of a spoken command.
    cleaned = text.strip().rstrip(" .,!?:;")
    match = re.search(r"(?:\\b(?:номер|id|ідентифікатор)\\s*)?(\\d+)\\s*$", cleaned, re.I)
    if match:
        return int(match.group(1))
    words = re.findall(r"[а-яіїєґ']+", cleaned.lower())
    for start in range(len(words)):
        candidate = _spoken_integer(" ".join(words[start:]))
        if candidate is not None:
            return candidate
    return None


def _field(text: str, *labels):
    # Extract a field value until the next recognized field label or separator.
    all_labels = (
        "телефон", "phone", "email", "пошта", "ціна", "price",
        "одиниця", "одиниці", "unit", "кількість", "quantity",
        "дата", "date", "постачальник", "supplier", "товар", "product",
        "назва", "name"
    )
    label_pattern = "|".join(re.escape(label) for label in all_labels)
    requested = "|".join(re.escape(label) for label in labels)
    pattern = rf"(?:^|[,;]\s*|\s)(?:{requested})\s*[:=]?\s*(.+?)(?=\s+(?:{label_pattern})\s*[:=]?|[,;]|$)"
    match = re.search(pattern, text, re.I)
    return match.group(1).strip() if match else None


# Per-user conversational state. Pending destructive actions are never committed
# until the user explicitly confirms them.
VOICE_SESSIONS = {}

def _norm(text):
    # Speech recognition may add punctuation, e.g. "Так." instead of "так".
    normalized = text.lower().strip()
    normalized = re.sub(r"[.,!?;:]+", "", normalized)
    return " ".join(normalized.split())

def process_voice_command(text: str, lang: str = "uk", session_id: str = "default"):
    value = text.strip()
    low = _norm(value)
    state = VOICE_SESSIONS.get(session_id)

    # Help is always available, including while a multi-step dialog is active.
    help_phrases = ("покажи список команд", "список команд", "які команди", "які є команди", "допомога", "що ти вмієш", "покажи можливості", "help", "show commands", "list commands", "what can you do")
    if any(phrase in low for phrase in help_phrases):
        return (
            "Ось що я вмію.\n\n"
            "ПЕРЕГЛЯД: «Покажи постачальників», «Покажи товари», «Покажи поставки».\n"
            "ДОДАВАННЯ: «Додай постачальника», «Додай продукт», «Додай поставку». Я поставлю уточнювальні запитання.\n"
            "ПОШУК: «Знайди поставку 2026-12-22» або «Знайди поставку молоко».\n"
            "ВИДАЛЕННЯ: «Видали продукт 12», «Видали постачальника 3», «Видали поставку 5» — підтвердіть словами «так» або «ні».\n"
            "РЕДАГУВАННЯ: «Редагуй продукт 12 назва Сир ціна 90»; для поставки — ID, постачальник, продукт, кількість або дата.\n"
            "ЕКСПОРТ: /exportdeliveries у Telegram або /api/deliveries/export.csv через API.\n"
            "ІНШЕ: «Скасувати»; «Запитай ...» або «Поясни ...» — поставити запитання.\n\n"
            "Можеш сказати: «Покажи список команд» у будь-який момент."
            if lang == "uk" else
            "Here is what I can do.\n\n"
            "LISTS: “Show suppliers”, “Show products”, “Show deliveries”.\n"
            "ADD: “Add supplier”, “Add product”, “Add delivery” — I will ask for missing details.\n"
            "DELETE: “Delete product 12”, “Delete supplier 3”, “Delete delivery 5” — deletion requires yes/no confirmation.\n"
            "EDIT: “Edit product 12 name Cheese price 90”.\n"
            "OTHER: “Cancel” to stop the current action; “Ask ...” to ask a question."
        )

    if low in ("скасуй", "скасувати", "відміна", "cancel", "stop"):
        VOICE_SESSIONS.pop(session_id, None)
        return "Дію скасовано. Нічого не змінено."

    if state and state.get("step") == "confirm_delete":
        if low in ("так", "підтверджую", "підтвердити", "yes", "confirm"):
            model = state["model"]
            item_id = state["id"]
            with SessionLocal() as db:
                item = db.get(model, item_id)
                if not item:
                    VOICE_SESSIONS.pop(session_id, None)
                    return "Запис уже не існує."
                db.delete(item)
                try:
                    db.commit()
                    VOICE_SESSIONS.pop(session_id, None)
                    return f"Підтверджено. Запис з ID {item_id} видалено."
                except Exception:
                    db.rollback()
                    VOICE_SESSIONS.pop(session_id, None)
                    return "Не вдалося видалити запис: він може використовуватися в інших поставках."
        if low in ("ні", "ні дякую", "не треба", "не видаляй", "скасуй", "скасувати", "відміна", "no", "nope", "cancel"):
            VOICE_SESSIONS.pop(session_id, None)
            return "Видалення скасовано. Запис залишився без змін."
        return "Будь ласка, скажіть «так» для підтвердження або «ні» для скасування видалення."

    # Guided multi-turn creation and editing.
    if state and state.get("step", "").startswith("collect_"):
        step = state["step"]
        data = state.setdefault("data", {})

        if step == "collect_edit_field":
            model = state["model"]
            allowed = {
                Supplier: {"назва": "name", "ім'я": "name", "телефон": "phone", "номер телефону": "phone", "email": "email", "пошта": "email"},
                Product: {"назва": "name", "ціна": "price", "одиниця": "unit", "одиниця виміру": "unit"},
                Delivery: {"кількість": "quantity", "постачальник": "supplier_id", "товар": "product_id", "продукт": "product_id", "дата": "delivery_date"},
            }
            field = allowed.get(model, {}).get(low)
            if not field:
                choices = "назву, телефон або email" if model is Supplier else ("назву, ціну або одиницю виміру" if model is Product else "кількість, ID постачальника, ID продукту або дату (РРРР-ММ-ДД)")
                return f"Для цього запису можна змінити {choices}. Назвіть поле."
            VOICE_SESSIONS[session_id] = {
                "step": "collect_edit_value", "model": model,
                "id": state["id"], "field": field
            }
            return "Назвіть нове значення."
        if step == "collect_edit_value":
            model, item_id, field = state["model"], state["id"], state["field"]
            with SessionLocal() as db:
                item = db.get(model, item_id)
                if not item:
                    VOICE_SESSIONS.pop(session_id, None)
                    return f"Запис з ID {item_id} не знайдено."
                try:
                    if field == "name":
                        item.name = value[:200]
                    elif field == "phone":
                        item.phone = value[:50]
                    elif field == "email":
                        item.email = value[:254]
                    elif field == "unit":
                        item.unit = value[:40]
                    elif field == "price":
                        parsed = Decimal(value.replace(",", "."))
                        if parsed < 0:
                            raise InvalidOperation
                        item.price = parsed
                    elif field == "quantity":
                        parsed = Decimal(value.replace(",", "."))
                        if parsed <= 0:
                            raise InvalidOperation
                        item.quantity = parsed
                    elif field == "supplier_id":
                        sid = _spoken_integer(value)
                        if sid is None or not db.get(Supplier, sid):
                            return "Постачальника з таким ID не знайдено. Повторіть."
                        item.supplier_id = sid
                    elif field == "product_id":
                        pid = _spoken_integer(value)
                        if pid is None or not db.get(Product, pid):
                            return "Продукт з таким ID не знайдено. Повторіть."
                        item.product_id = pid
                    elif field == "delivery_date":
                        item.delivery_date = date.fromisoformat(value)
                    db.commit()
                except (InvalidOperation, ValueError):
                    return "Некоректне значення. Повторіть ще раз."
            VOICE_SESSIONS.pop(session_id, None)
            return f"Запис з ID {item_id} успішно оновлено."
        if step == "collect_supplier_name":
            data["name"] = value
            VOICE_SESSIONS[session_id] = {"step":"collect_supplier_phone","data":data}
            return "Назву записано. Назвіть телефон постачальника або скажіть «пропустити»."
        if step == "collect_supplier_phone":
            data["phone"] = None if low == "пропустити" else value
            VOICE_SESSIONS[session_id] = {"step":"collect_supplier_email","data":data}
            return "Тепер назвіть email або скажіть «пропустити»."
        if step == "collect_supplier_email":
            data["email"] = None if low == "пропустити" else value
            with SessionLocal() as db:
                item = Supplier(name=data["name"][:200], phone=data.get("phone"), email=data.get("email"))
                db.add(item); db.commit(); db.refresh(item)
            VOICE_SESSIONS.pop(session_id, None)
            return f"Постачальника додано. ID: {item.id}."
        if step == "collect_product_name":
            data["name"] = value
            VOICE_SESSIONS[session_id] = {"step":"collect_product_price","data":data}
            return "Назву записано. Назвіть ціну числом або скажіть «пропустити»."
        if step == "collect_product_price":
            try:
                price = None if low == "пропустити" else Decimal(value.replace(",", "."))
                if price is not None and price < 0: raise InvalidOperation
            except InvalidOperation:
                return "Ціна має бути невід'ємним числом. Повторіть або скажіть «пропустити»."
            data["price"] = price
            VOICE_SESSIONS[session_id] = {"step":"collect_product_unit","data":data}
            return "Назвіть одиницю виміру або скажіть «пропустити»."
        if step == "collect_product_unit":
            data["unit"] = None if low == "пропустити" else value
            with SessionLocal() as db:
                item = Product(name=data["name"][:200], price=data.get("price"), unit=data.get("unit"))
                db.add(item); db.commit(); db.refresh(item)
            VOICE_SESSIONS.pop(session_id, None)
            return f"Продукт додано. ID: {item.id}."
        if step == "collect_delivery_supplier":
            sid = _spoken_integer(value)
            if sid is None: return "Назвіть ID постачальника цифрами або словами."
            with SessionLocal() as db:
                if not db.get(Supplier, sid): return "Такого постачальника не знайдено. Назвіть ID ще раз."
            data["supplier_id"] = sid
            VOICE_SESSIONS[session_id] = {"step":"collect_delivery_product","data":data}
            return "Назвіть ID продукту."
        if step == "collect_delivery_product":
            pid = _spoken_integer(value)
            if pid is None: return "Назвіть ID продукту цифрами або словами."
            with SessionLocal() as db:
                if not db.get(Product, pid): return "Такого продукту не знайдено. Назвіть ID ще раз."
            data["product_id"] = pid
            VOICE_SESSIONS[session_id] = {"step":"collect_delivery_quantity","data":data}
            return "Назвіть кількість."
        if step == "collect_delivery_quantity":
            try:
                qty = Decimal(value.replace(",", "."))
                if qty <= 0: raise InvalidOperation
            except InvalidOperation: return "Кількість має бути додатним числом. Повторіть."
            data["quantity"] = qty
            VOICE_SESSIONS[session_id] = {"step":"collect_delivery_date","data":data}
            return "Назвіть дату поставки у форматі РРРР-ММ-ДД або скажіть «сьогодні»."
        if step == "collect_delivery_date":
            try:
                delivery_day = date.today() if low in ("сьогодні", "today") else date.fromisoformat(value)
            except ValueError:
                return "Дату вкажіть у форматі РРРР-ММ-ДД або скажіть «сьогодні»."
            with SessionLocal() as db:
                item = Delivery(supplier_id=data["supplier_id"], product_id=data["product_id"],
                                quantity=data["quantity"], delivery_date=delivery_day)
                db.add(item); db.commit(); db.refresh(item)
            VOICE_SESSIONS.pop(session_id, None)
            return f"Поставку додано. ID: {item.id}. Дата: {delivery_day.isoformat()}."

    # Search deliveries by ISO date or product name (bachelor project feature).
    if any(p in low for p in ("знайди поставку", "знайти поставку", "пошук поставки", "search delivery")):
        query = re.sub(r"(?i)^.*?(?:знайди|знайти|пошук|search)\s+поставк(?:у|и)?\s*", "", value).strip(" .,!?:;")
        if not query:
            return "Назвіть дату у форматі РРРР-ММ-ДД або назву продукту."
        try:
            search_date = date.fromisoformat(query)
        except ValueError:
            search_date = None
        with SessionLocal() as db:
            stmt = select(Delivery).order_by(Delivery.delivery_date.desc(), Delivery.id)
            if search_date:
                stmt = stmt.where(Delivery.delivery_date == search_date)
            else:
                product_ids = db.scalars(select(Product.id).where(Product.name.ilike(f"%{query}%"))).all()
                if not product_ids:
                    return f"Продукт «{query}» не знайдено."
                stmt = stmt.where(Delivery.product_id.in_(product_ids))
            rows = db.scalars(stmt.limit(30)).all()
            if not rows:
                return "Поставок за заданим критерієм не знайдено."
            return "Знайдені поставки:\n" + "\n".join(
                f"ID {row.id}: постачальник {row.supplier_id}, продукт {row.product_id}, "
                f"кількість {row.quantity}, дата {row.delivery_date}" for row in rows
            )

    if any(p in low for p in ("експортуй поставки", "експортувати поставки", "export deliveries")):
        return "Для завантаження CSV скористайтеся командою Telegram /exportdeliveries або API: /api/deliveries/export.csv."

    # Start guided flows.
    if any(x in low for x in ("додай постачальника", "додати постачальника", "add supplier")):
        VOICE_SESSIONS[session_id] = {"step":"collect_supplier_name","data":{}}
        return "Починаємо додавання постачальника. Назвіть його назву."
    if any(x in low for x in ("додай продукт", "додати продукт", "додай товар", "додати товар", "add product")):
        VOICE_SESSIONS[session_id] = {"step":"collect_product_name","data":{}}
        return "Починаємо додавання продукту. Назвіть його назву."
    if any(x in low for x in ("додай поставку", "додати поставку", "add delivery")):
        VOICE_SESSIONS[session_id] = {"step":"collect_delivery_supplier","data":{}}
        return "Починаємо оформлення поставки. Назвіть ID постачальника."

    delete_targets = [
        (("видали постачальника", "видалити постачальника", "delete supplier"), Supplier, "постачальника"),
        (("видали продукт", "видалити продукт", "видали товар", "видалити товар", "delete product"), Product, "продукт"),
        (("видали поставку", "видалити поставку", "delete delivery"), Delivery, "поставку"),
    ]
    for phrases, model, label in delete_targets:
        if any(p in low for p in phrases):
            match = re.search(r"(\d+)", value)
            if not match: return f"Назвіть ID {label}."
            item_id = int(match.group(1))
            with SessionLocal() as db:
                item = db.get(model, item_id)
                if not item: return f"Запис з ID {item_id} не знайдено."
                details = getattr(item, "name", None) or f"ID {item_id}"
            VOICE_SESSIONS[session_id] = {"step":"confirm_delete","model":model,"id":item_id}
            return f"Увага! Ви хочете видалити {label} «{details}» (ID {item_id}). Це незворотна дія. Скажіть «так» для підтвердження або «ні» для скасування."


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
            name = _field(value, "назва", "name") or re.sub(r"(?i)^.*?(?:додай|додати|add)\s+постачальника?\s*", "", value).strip()
            phone = _field(value, "телефон", "phone")
            email = _field(value, "email", "пошта")
            name = re.split(r"(?i)\s+(?:телефон|phone|email|пошта)\b", name)[0].strip(" ,.;")
            if not name:
                return "Назвіть постачальника. Наприклад: «Додай постачальника назва ТОВ Альфа телефон 0501234567»."
            item = Supplier(name=name[:200], phone=phone[:50] if phone else None, email=email[:254] if email else None)
            db.add(item); db.commit(); db.refresh(item)
            return f"Постачальника «{item.name}» додано. ID: {item.id}."

        # Add product
        if any(p in low for p in ("додай продукт", "додати продукт", "додай товар", "додати товар", "add product")):
            name = _field(value, "назва", "name") or re.sub(r"(?i)^.*?(?:додай|додати|add)\s+(?:продукт|товар)\s*", "", value).strip()
            name = re.split(r"(?i)\s+(?:ціна|price|одиниц|unit)\b", name)[0].strip(" ,.;")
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
                supplier_id = _field(value, "постачальник", "supplier")
                product_id = _field(value, "товар", "продукт", "product")
                delivery_date = _field(value, "дата", "date")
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
                    try:
                        item.quantity = Decimal(quantity.replace(",", "."))
                        if item.quantity <= 0: return "Кількість має бути додатною."
                        changed = True
                    except InvalidOperation: return "Некоректна кількість."
                if isinstance(item, Delivery) and supplier_id:
                    try: sid = int(supplier_id)
                    except ValueError: return "ID постачальника має бути числом."
                    if not db.get(Supplier, sid): return "Постачальника з таким ID не знайдено."
                    item.supplier_id = sid; changed = True
                if isinstance(item, Delivery) and product_id:
                    try: pid = int(product_id)
                    except ValueError: return "ID продукту має бути числом."
                    if not db.get(Product, pid): return "Продукт з таким ID не знайдено."
                    item.product_id = pid; changed = True
                if isinstance(item, Delivery) and delivery_date:
                    try: item.delivery_date = date.fromisoformat(delivery_date); changed = True
                    except ValueError: return "Дату вкажіть у форматі РРРР-ММ-ДД."
                if not changed:
                    choices = "назву, телефон або email" if model is Supplier else ("назву, ціну або одиницю виміру" if model is Product else "кількість, ID постачальника, ID продукту або дату (РРРР-ММ-ДД)")
                    VOICE_SESSIONS[session_id] = {"step": "collect_edit_field", "model": model, "id": item_id}
                    return f"Запис з ID {item_id} знайдено. Що саме змінити: {choices}?"
                db.commit()
                return f"Запис з ID {item_id} оновлено."

    if any(p in low for p in ("скасуй", "скасувати", "cancel")):
        return "Активної голосової операції немає."
    if any(p in low for p in ("питання", "запитай", "ask", "поясни", "що таке")):
        if not settings.gemini_api_key:
            return "Gemini недоступний: GEMINI_API_KEY не налаштовано в Render."
        try:
            import httpx
            endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.gemini_model}:generateContent"
            request_body = {
                "systemInstruction": {
                    "parts": [{"text": "Відповідай коротко українською. Ти голосовий помічник системи обліку постачальників, продуктів і поставок."}]
                },
                "contents": [{"role": "user", "parts": [{"text": value}]}],
                "generationConfig": {"temperature": 0.4, "maxOutputTokens": 700}
            }
            # Retry transient provider overloads with bounded exponential backoff.
            response = None
            for attempt in range(3):
                response = httpx.post(
                    endpoint,
                    headers={"x-goog-api-key": settings.gemini_api_key, "Content-Type": "application/json"},
                    json=request_body,
                    timeout=60
                )
                if response.status_code not in (429, 500, 502, 503, 504):
                    break
                if attempt < 2:
                    import time
                    time.sleep(2 ** attempt)
            response.raise_for_status()
            payload = response.json()
            parts = payload.get("candidates", [{}])[0].get("content", {}).get("parts", [])
            answer = " ".join(part.get("text", "") for part in parts if part.get("text"))
            return answer.strip() or "Gemini не повернув текстової відповіді."
        except Exception as exc:
            return f"Не вдалося отримати відповідь Gemini. Перевірте GEMINI_API_KEY та доступність моделі. Деталі: {str(exc)[:180]}"
    return ("Команду не розпізнано. Спробуйте: покажи постачальників; додай постачальника; "
            "додай продукт; додай поставку; видали постачальника ID; редагуй продукт ID; запитай GPT.")
