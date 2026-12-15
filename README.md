# Cloud Voice Assistant

Bilingual Ukrainian/English cloud assistant for supplier, product and delivery management.

## Architecture
- FastAPI REST API and bilingual dashboard.
- PostgreSQL on Neon through SQLAlchemy.
- Telegram bot with voice-message transcription (Groq Whisper) and spoken audio replies (gTTS).
- Ukrainian and English voice commands to list suppliers, products and deliveries.
- Per-user Telegram language preference (uk/en).

## Local setup
1. Install dependencies: `pip install -r requirements.txt`.
2. Configure `DATABASE_URL`, `TELEGRAM_BOT_TOKEN` and `GROQ_API_KEY` in `.env`.
3. Run API: `uvicorn app.main:app --reload`.
4. In a second terminal run the Telegram bot: `python -m app.bot`.
5. Send `/start` to your Telegram bot, then send a voice message such as “Покажи постачальників” or “Show products”.

## Render
The API web service is defined in `render.yaml`. Configure `DATABASE_URL`, `TELEGRAM_BOT_TOKEN` and `GROQ_API_KEY` as environment variables. The Telegram bot is a separate long-running process and requires a background worker or another always-on host. Render free web services do not provide a continuously running background worker; the API deployment alone does not start the bot.

## Voice processing
Telegram voice messages are sent to Groq Whisper for speech-to-text. Supported list intents are suppliers, products and deliveries in Ukrainian and English. The response is returned as text and generated MP3 audio. The bot does not execute arbitrary SQL from recognized speech.

## API
- `GET/POST /api/suppliers`
- `GET/POST /api/products`
- `GET/POST /api/deliveries`
- `GET /health`

## Database
Neon PostgreSQL tables: `suppliers`, `products`, `deliveries`, `user_preferences`.
