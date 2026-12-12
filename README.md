# Cloud Voice Assistant

Bilingual Ukrainian/English cloud assistant for supplier, product and delivery management.

## Architecture
- FastAPI REST API and bilingual dashboard.
- PostgreSQL on Neon through SQLAlchemy.
- Telegram bot as a separate process.
- OpenRouter integration for AI chat.
- Per-user Telegram language preference (uk/en).

## Local setup
1. Install dependencies: `pip install -r requirements.txt`.
2. Copy `.env.example` to `.env` and configure `DATABASE_URL`.
3. Run API: `uvicorn app.main:app --reload`.
4. Open `http://127.0.0.1:8000` or `/docs`.
5. Run bot separately: `python -m app.bot` (requires `TELEGRAM_BOT_TOKEN`).

## Render
The `render.yaml` Blueprint defines the API web service. Configure `DATABASE_URL` and optional AI/Telegram secrets in Render. Deploy the Telegram bot as a separate worker only on a plan that supports background workers.

## API
- `GET/POST /api/suppliers`
- `GET/POST /api/products`
- `GET/POST /api/deliveries`
- `GET /health`

## Database
Neon development database: `voice_assistant`. Tables: `suppliers`, `products`, `deliveries`, `user_preferences`.

## Migration note
The original desktop microphone loop relied on a local microphone, Windows audio drivers and SQL Server Express, so it cannot run unchanged on a cloud host. This migration centralizes data in PostgreSQL/FastAPI. Hosted speech-to-text and Telegram voice-message transcription are follow-up implementation tasks, not completed features.
