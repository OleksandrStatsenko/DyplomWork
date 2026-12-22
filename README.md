# Cloud Voice Assistant

Bilingual Ukrainian/English cloud assistant for supplier, product and delivery management.

## Architecture
- FastAPI REST API and bilingual dashboard.
- PostgreSQL on Neon through SQLAlchemy.
- Telegram bot with voice-message transcription through Groq Whisper and spoken audio replies through gTTS.
- Browser voice interface: MediaRecorder captures microphone audio, FastAPI sends it to Groq Whisper, then executes a supported listing command and reads the response using browser speech synthesis.
- Ukrainian and English voice commands to list suppliers, products and deliveries.
- Per-user Telegram language preference (uk/en).

## Local setup
1. Install dependencies: `pip install -r requirements.txt`.
2. Configure `DATABASE_URL`, `TELEGRAM_BOT_TOKEN` and `GROQ_API_KEY` in `.env`.
3. Run API and integrated Telegram polling in one process: `uvicorn app.main:app --reload`.
4. Open the dashboard at `http://127.0.0.1:8000`, allow microphone access and press the voice button.
5. Send `/start` to the Telegram bot, then send a voice message such as “Покажи постачальників” or “Show products”.

## Render
The API and Telegram polling are started in the same FastAPI web process, so a separate background worker is not required for this demo. Configure `DATABASE_URL`, `TELEGRAM_BOT_TOKEN` and `GROQ_API_KEY` as environment variables in the Render web service.
Important: Render Free web services can sleep after inactivity. During a live demonstration, open the dashboard first and keep it active; its periodic health/data requests help keep the web service awake. This does not guarantee uninterrupted Telegram availability while the free service is asleep. A continuously available bot requires an always-on paid process or another always-on host.

## Voice processing
Telegram voice notes and browser recordings are sent to Groq Whisper using `whisper-large-v3-turbo`. The transcription helper accepts OGG and browser WebM audio. Supported intents are listing suppliers, products and deliveries in Ukrainian or English. Telegram replies include text and generated MP3 audio; the website displays the transcript and result and uses browser speech synthesis for spoken output. The assistant does not execute arbitrary SQL from recognized speech.

## API
- `GET /health`
- `GET /api/voice/status`
- `POST /api/voice` (multipart form field: `file`)
- `GET/POST /api/suppliers`
- `GET/POST /api/products`
- `GET/POST /api/deliveries`

## Database
Neon PostgreSQL tables: `suppliers`, `products`, `deliveries`, `user_preferences`.
