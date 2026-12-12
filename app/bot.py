import httpx
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes
from sqlalchemy import select
from app.config import settings
from app.database import SessionLocal
from app.models import Supplier, Product, Delivery, UserPreference

def get_lang(uid):
    with SessionLocal() as db:
        p=db.scalar(select(UserPreference).where(UserPreference.platform=='telegram',UserPreference.external_user_id==str(uid)))
        return p.language if p else 'uk'
def set_lang(uid, lang):
    with SessionLocal() as db:
        p=db.scalar(select(UserPreference).where(UserPreference.platform=='telegram',UserPreference.external_user_id==str(uid)))
        if p: p.language=lang
        else: db.add(UserPreference(platform='telegram',external_user_id=str(uid),language=lang))
        db.commit()
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uk=get_lang(update.effective_user.id)=='uk'
    await update.message.reply_text(('Вітаю! Команди: /language uk|en, /suppliers, /products, /deliveries, /ask запитання' if uk else 'Hello! Commands: /language uk|en, /suppliers, /products, /deliveries, /ask question'))
async def language(update: Update, context: ContextTypes.DEFAULT_TYPE):
    lang=context.args[0].lower() if context.args else ''
    if lang not in ('uk','en'):
        await update.message.reply_text('Використання: /language uk або /language en'); return
    set_lang(update.effective_user.id,lang)
    await update.message.reply_text('Мову збережено.' if lang=='uk' else 'Language saved.')
async def listing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    kind=update.message.text.split()[0].lstrip('/')
    model, fields={'suppliers':(Supplier,['id','name','phone','email']),'products':(Product,['id','name','unit','price']),'deliveries':(Delivery,['id','supplier_id','product_id','quantity','delivery_date'])}[kind]
    with SessionLocal() as db: rows=db.scalars(select(model).order_by(model.id).limit(20)).all(); lines=[' | '.join(str(getattr(r,f)) for f in fields) for r in rows]
    lang=get_lang(update.effective_user.id)
    await update.message.reply_text('\n'.join(lines) if lines else ('Записів поки немає.' if lang=='uk' else 'No records yet.'))
async def ask(update: Update, context: ContextTypes.DEFAULT_TYPE):
    lang=get_lang(update.effective_user.id); prompt=' '.join(context.args).strip()
    if not prompt: await update.message.reply_text('Додайте запит після /ask' if lang=='uk' else 'Add a question after /ask'); return
    if not settings.openrouter_api_key: await update.message.reply_text('AI API key is not configured.'); return
    try:
        async with httpx.AsyncClient(timeout=45) as client:
            r=await client.post('https://openrouter.ai/api/v1/chat/completions',headers={'Authorization':f'Bearer {settings.openrouter_api_key}'},json={'model':settings.openrouter_model,'messages':[{'role':'system','content':'Reply in Ukrainian.' if lang=='uk' else 'Reply in English.'},{'role':'user','content':prompt}]}); r.raise_for_status(); answer=r.json()['choices'][0]['message']['content']
        await update.message.reply_text(answer)
    except Exception: await update.message.reply_text('Не вдалося отримати відповідь ШІ.' if lang=='uk' else 'AI service request failed.')
def main():
    if not settings.telegram_bot_token: raise RuntimeError('TELEGRAM_BOT_TOKEN is not configured')
    if not SessionLocal: raise RuntimeError('DATABASE_URL is not configured')
    bot=Application.builder().token(settings.telegram_bot_token).build(); bot.add_handler(CommandHandler('start',start)); bot.add_handler(CommandHandler('language',language)); bot.add_handler(CommandHandler(['suppliers','products','deliveries'],listing)); bot.add_handler(CommandHandler('ask',ask)); bot.run_polling()
if __name__=='__main__': main()
