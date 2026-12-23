from datetime import date
from decimal import Decimal
import logging

from fastapi import Depends, FastAPI, HTTPException, UploadFile, File, Form
from fastapi.responses import HTMLResponse, Response
from io import BytesIO
from gtts import gTTS
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import Base, engine, get_db
from app.models import Supplier, Product, Delivery
from app.bot import export_deliveries_csv
from app.bot import transcribe_voice, process_voice_command, legacy_command, handle_text, export_deliveries_command

logger = logging.getLogger(__name__)
app = FastAPI(title="Cloud Voice Assistant", version="1.1.0", description="Bilingual Ukrainian/English assistant API")


@app.on_event("startup")
async def startup():
    if engine:
        Base.metadata.create_all(bind=engine)

    # Run Telegram polling in the same web process. This avoids needing a paid
    # Render background worker for the demonstration; Render Free may sleep
    # the whole process after inactivity.
    if settings.telegram_bot_token:
        try:
            from telegram.ext import Application, CommandHandler, MessageHandler, filters
            from app.bot import start, help_command, language, listing, handle_voice, legacy_command, handle_text, export_deliveries_command

            tg = Application.builder().token(settings.telegram_bot_token).build()
            tg.add_handler(CommandHandler("start", start))
            tg.add_handler(CommandHandler("help", help_command))
            tg.add_handler(CommandHandler("language", language))
            tg.add_handler(CommandHandler(["suppliers", "products", "deliveries"], listing))
            tg.add_handler(CommandHandler("exportdeliveries", export_deliveries_command))
            tg.add_handler(CommandHandler(
                ["addsupplier", "addproduct", "adddelivery", "viewsuppliers", "viewproducts",
                 "viewdeliveries", "deletesupplier", "deleteproduct", "deletedelivery",
                 "editsupplier", "editproduct", "editdelivery", "ask", "cancel"],
                legacy_command
            ))
            tg.add_handler(MessageHandler(filters.VOICE, handle_voice))
            tg.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
            await tg.initialize()
            await tg.updater.start_polling()
            await tg.start()
            app.state.telegram_application = tg
            logger.info("Telegram bot polling started")
        except Exception:
            logger.exception("Telegram bot could not be started; API remains available")


@app.on_event("shutdown")
async def shutdown():
    tg = getattr(app.state, "telegram_application", None)
    if tg:
        try:
            await tg.updater.stop()
            await tg.stop()
            await tg.shutdown()
        except Exception:
            logger.exception("Telegram bot shutdown error")


class SpeakIn(BaseModel):
    text: str = Field(min_length=1, max_length=3000)


class SupplierIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    contact: str | None = None
    phone: str | None = None
    email: str | None = None


class ProductIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    unit: str | None = None
    description: str | None = None
    price: Decimal | None = Field(default=None, ge=0)


class DeliveryIn(BaseModel):
    supplier_id: int
    product_id: int
    quantity: Decimal = Field(gt=0)
    delivery_date: date
    notes: str | None = None


@app.get("/health")
def health():
    return {"status": "ok", "service": "Cloud Voice Assistant"}


@app.get("/api/voice/status")
def voice_status():
    return {
        "speech_to_text": bool(settings.groq_api_key),
        "telegram_bot": bool(settings.telegram_bot_token),
        "telegram_polling": getattr(app.state, "telegram_application", None) is not None,
    }


@app.post("/api/voice/speak")
def speak_reply(payload: SpeakIn):
    """Generate Ukrainian speech audio for the website."""
    try:
        audio = BytesIO()
        gTTS(text=payload.text, lang="uk", slow=False).write_to_fp(audio)
        return Response(content=audio.getvalue(), media_type="audio/mpeg",
                        headers={"Cache-Control": "no-store"})
    except Exception as exc:
        logger.exception("Ukrainian text-to-speech failed")
        raise HTTPException(502, "Не вдалося створити українське озвучення.") from exc


@app.post("/api/voice")
async def web_voice_command(file: UploadFile = File(...), session_id: str = Form("browser-default"), db: Session = Depends(get_db)):
    if not settings.groq_api_key:
        raise HTTPException(503, "GROQ_API_KEY is not configured")
    audio = await file.read()
    if not audio:
        raise HTTPException(400, "Empty audio file")
    if len(audio) > 25 * 1024 * 1024:
        raise HTTPException(413, "Audio file exceeds 25 MB")
    try:
        recognized = await transcribe_voice(audio, filename=file.filename or "recording.webm",
                                            content_type=file.content_type or "audio/webm")
    except Exception as exc:
        logger.exception("Groq transcription failed")
        raise HTTPException(502, "Speech recognition failed. Check Groq API key and audio format.") from exc

    if not recognized:
        return {"recognized": "", "reply": "Не вдалося розпізнати мовлення. Спробуйте ще раз.", "command": None}

    reply = process_voice_command(recognized, "uk", f"web:{session_id[:100]}")
    return {"recognized": recognized, "reply": reply, "command": "voice_intent"}


@app.get("/api/suppliers")
def list_suppliers(db: Session = Depends(get_db)):
    return db.scalars(select(Supplier).order_by(Supplier.id)).all()


@app.post("/api/suppliers", status_code=201)
def add_supplier(payload: SupplierIn, db: Session = Depends(get_db)):
    item = Supplier(**payload.model_dump())
    db.add(item); db.commit(); db.refresh(item)
    return item


@app.get("/api/products")
def list_products(db: Session = Depends(get_db)):
    return db.scalars(select(Product).order_by(Product.id)).all()


@app.post("/api/products", status_code=201)
def add_product(payload: ProductIn, db: Session = Depends(get_db)):
    item = Product(**payload.model_dump())
    db.add(item); db.commit(); db.refresh(item)
    return item


@app.get("/api/deliveries")
def list_deliveries(db: Session = Depends(get_db)):
    return db.scalars(select(Delivery).order_by(Delivery.delivery_date.desc())).all()


@app.post("/api/deliveries", status_code=201)
def add_delivery(payload: DeliveryIn, db: Session = Depends(get_db)):
    if not db.get(Supplier, payload.supplier_id):
        raise HTTPException(404, "Supplier not found")
    if not db.get(Product, payload.product_id):
        raise HTTPException(404, "Product not found")
    item = Delivery(**payload.model_dump())
    db.add(item); db.commit(); db.refresh(item)
    return item


@app.put("/api/suppliers/{item_id}")
def update_supplier(item_id: int, payload: SupplierIn, db: Session = Depends(get_db)):
    item = db.get(Supplier, item_id)
    if not item:
        raise HTTPException(404, "Supplier not found")
    for key, value in payload.model_dump().items():
        setattr(item, key, value)
    db.commit(); db.refresh(item)
    return item


@app.delete("/api/suppliers/{item_id}", status_code=204)
def delete_supplier(item_id: int, db: Session = Depends(get_db)):
    item = db.get(Supplier, item_id)
    if not item:
        raise HTTPException(404, "Supplier not found")
    db.delete(item)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(409, "Supplier is referenced by deliveries")


@app.put("/api/products/{item_id}")
def update_product(item_id: int, payload: ProductIn, db: Session = Depends(get_db)):
    item = db.get(Product, item_id)
    if not item:
        raise HTTPException(404, "Product not found")
    for key, value in payload.model_dump().items():
        setattr(item, key, value)
    db.commit(); db.refresh(item)
    return item


@app.delete("/api/products/{item_id}", status_code=204)
def delete_product(item_id: int, db: Session = Depends(get_db)):
    item = db.get(Product, item_id)
    if not item:
        raise HTTPException(404, "Product not found")
    db.delete(item)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(409, "Product is referenced by deliveries")


@app.put("/api/deliveries/{item_id}")
def update_delivery(item_id: int, payload: DeliveryIn, db: Session = Depends(get_db)):
    item = db.get(Delivery, item_id)
    if not item:
        raise HTTPException(404, "Delivery not found")
    if not db.get(Supplier, payload.supplier_id) or not db.get(Product, payload.product_id):
        raise HTTPException(404, "Supplier or product not found")
    for key, value in payload.model_dump().items():
        setattr(item, key, value)
    db.commit(); db.refresh(item)
    return item


@app.delete("/api/deliveries/{item_id}", status_code=204)
def delete_delivery(item_id: int, db: Session = Depends(get_db)):
    item = db.get(Delivery, item_id)
    if not item:
        raise HTTPException(404, "Delivery not found")
    db.delete(item); db.commit()


@app.get("/api/deliveries/export.csv")
def export_deliveries(db: Session = Depends(get_db)):
    from io import StringIO
    import csv
    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["id", "supplier_id", "product_id", "quantity", "delivery_date", "notes"])
    rows = db.scalars(select(Delivery).order_by(Delivery.delivery_date.desc(), Delivery.id)).all()
    for row in rows:
        writer.writerow([row.id, row.supplier_id, row.product_id, row.quantity, row.delivery_date, row.notes or ""])
    return Response(
        content="\ufeff" + output.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="deliveries_export.csv"'}
    )


@app.get("/", response_class=HTMLResponse)
def dashboard():
    return HTMLResponse("""<!doctype html>
<html lang="uk"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Cloud Voice Assistant</title>
<style>
*{box-sizing:border-box}body{font:16px system-ui;margin:0;background:#f3f6fb;color:#172033}
main{max-width:950px;margin:32px auto;padding:20px}header,.card{background:white;border-radius:16px;padding:22px;margin-bottom:16px;box-shadow:0 4px 20px #15284a12}
header{display:flex;justify-content:space-between;gap:16px;align-items:center}section{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:14px}
.num{font-size:30px;font-weight:700}select,button{padding:10px 14px;border-radius:9px;border:1px solid #ccd5e2}
#record{background:#2457d6;color:white;border:0;font-weight:700;cursor:pointer;padding:14px 20px}
#record:disabled{opacity:.55;cursor:wait}#voiceStatus{white-space:pre-wrap;line-height:1.5}.muted{color:#667085}
@media(max-width:600px){main{margin:8px;padding:10px}header{align-items:flex-start;flex-direction:column}}
</style></head><body><main>
<header><div><h1 id="title">Голосовий помічник</h1><div id="subtitle">Хмарна система обліку постачальників, товарів і поставок.</div></div>
<select id="lang"><option value="uk">Українська</option><option value="en">English</option></select></header>
<section><div class="card"><span>Постачальники</span><div class="num" id="suppliers">—</div></div>
<div class="card"><span>Товари</span><div class="num" id="products">—</div></div>
<div class="card"><span>Поставки</span><div class="num" id="deliveries">—</div></div></section>
<div class="card"><h2>Голосове керування</h2>
<p class="muted">Для активації скажіть «Окей, Алекс», потім промовте команду. Щоб переглянути підказку, скажіть «Покажи список команд».</p>
<button id="record">🎙 Почати запис</button><p id="voiceStatus" role="status">Готовий до запису.</p>
<p class="muted">Приклади: «Покажи постачальників»; «Додай постачальника назва ТОВ Альфа телефон 0501234567»; «Додай продукт назва Молоко ціна 45 одиниця літр»; «Додай поставку постачальник 1 продукт 2 кількість 5 дата 2026-12-22»; «Видали продукт 2»; «Редагуй продукт 2 назва Сир»; «Запитай GPT що таке FastAPI».</p></div>
<div class="card"><b>Стан системи</b><p id="health">Перевірка...</p><a href="/docs">API documentation / Документація API</a></div>
</main>
<script>
let recorder=null, chunks=[], recording=false, wakeEnabled=false, wakeRecognition=null, wakeBusy=false;
let voiceMonitorFrame=null, voiceMaxTimer=null, voiceContext=null;
const button=document.getElementById('record'), statusEl=document.getElementById('voiceStatus');
const wakeButton=document.createElement('button');
wakeButton.id='wakeToggle';wakeButton.textContent='🎙 Увімкнути «Окей, Алекс»';
wakeButton.style.marginLeft='10px';
button.insertAdjacentElement('afterend',wakeButton);
function speechApi(){return window.SpeechRecognition||window.webkitSpeechRecognition}
function startWakeRecognition(){
 const Speech=speechApi();
 if(!wakeEnabled||recording||wakeBusy||!Speech)return;
 try{
  wakeRecognition=new Speech();
  wakeRecognition.lang='uk-UA';
  wakeRecognition.continuous=true;
  wakeRecognition.interimResults=true;
  wakeRecognition.onresult=(event)=>{
   let heard='';
   for(let i=event.resultIndex;i<event.results.length;i++)heard+=event.results[i][0].transcript+' ';
   const wakePhrase=heard.toLowerCase().replace(/[.,!?]/g,' ').split(' ').filter(Boolean).join(' ');
   if(wakePhrase.includes('окей алекс')||wakePhrase.includes('okay alex')){
    wakeBusy=true;
    statusEl.textContent='Почув «Алекс». Слухаю команду…';
    wakeRecognition.stop();
    setTimeout(()=>startRecording(true),250);
   }
  };
  wakeRecognition.onerror=(event)=>{
   if(event.error==='not-allowed'||event.error==='service-not-allowed'){
    wakeEnabled=false;wakeBusy=false;wakeButton.textContent='🎙 Увімкнути «Окей, Алекс»';
    statusEl.textContent='Дозвольте доступ до мікрофона та розпізнавання мовлення в браузері.';
   }
  };
  wakeRecognition.onend=()=>{if(wakeEnabled&&!recording&&!wakeBusy)setTimeout(startWakeRecognition,500)};
  wakeRecognition.start();
 }catch(e){statusEl.textContent='Не вдалося запустити режим «Алекс»: '+e.message}
}
wakeButton.onclick=()=>{
 if(wakeEnabled){
  wakeEnabled=false;wakeBusy=false;
  if(wakeRecognition)wakeRecognition.stop();
  wakeButton.textContent='🎙 Увімкнути «Окей, Алекс»';
  statusEl.textContent='Режим активації вимкнено.';
 }else{
  if(!speechApi()){statusEl.textContent='Ваш браузер не підтримує активацію фразою. Спробуйте Chrome або Edge.';return}
  wakeEnabled=true;wakeButton.textContent='⏹ Вимкнути «Окей, Алекс»';
  statusEl.textContent='Режим очікування увімкнено. Скажіть «Окей, Алекс».';
  startWakeRecognition();
 }
};
async function load(){
 for(const n of ['suppliers','products','deliveries']){try{const r=await fetch('/api/'+n);document.getElementById(n).textContent=(await r.json()).length}catch{document.getElementById(n).textContent='—'}}
 try{const h=await fetch('/health');document.getElementById('health').textContent=h.ok?'API: OK':'API недоступний'}catch{document.getElementById('health').textContent='API недоступний'}
}
async function startRecording(fromWake=false){
 if(recording)return;
 if(!navigator.mediaDevices?.getUserMedia||!window.MediaRecorder){statusEl.textContent='Браузер не підтримує запис аудіо. Спробуйте Chrome або Edge.';wakeBusy=false;return}
 try{
  const stream=await navigator.mediaDevices.getUserMedia({audio:true});
  const mime=['audio/webm;codecs=opus','audio/webm','audio/ogg;codecs=opus'].find(t=>MediaRecorder.isTypeSupported(t));
  recorder=new MediaRecorder(stream,mime?{mimeType:mime}:{});
  chunks=[];recorder.ondataavailable=e=>{if(e.data.size)chunks.push(e.data)};
  recorder.onstop=async()=>{
   if(voiceMonitorFrame)cancelAnimationFrame(voiceMonitorFrame);
   if(voiceMaxTimer)clearTimeout(voiceMaxTimer);
   if(voiceContext){try{await voiceContext.close()}catch{}voiceContext=null}
   stream.getTracks().forEach(t=>t.stop());
   const blob=new Blob(chunks,{type:recorder.mimeType||'audio/webm'});
   await sendAudio(blob);
  };
  recorder.start();recording=true;
  button.textContent='■ Завершити запис';
  if(!fromWake)statusEl.textContent='Слухаю… Говоріть українською.';
  else{
   statusEl.textContent='Слухаю команду. Після завершення фрази зачекайте — запис зупиниться автоматично.';
   let speechStarted=false, lastVoiceAt=0;
   const stopAutomatically=()=>{
    if(!recording||!recorder||recorder.state==='inactive')return;
    recording=false;button.disabled=true;button.textContent='Обробка…';recorder.stop();
   };
   voiceMaxTimer=setTimeout(stopAutomatically,30000);
   try{
    const AudioCtx=window.AudioContext||window.webkitAudioContext;
    if(AudioCtx){
     voiceContext=new AudioCtx();
     const source=voiceContext.createMediaStreamSource(stream);
     const analyser=voiceContext.createAnalyser();
     analyser.fftSize=2048;source.connect(analyser);
     const samples=new Uint8Array(analyser.fftSize);
     const monitor=()=>{
      if(!recording)return;
      analyser.getByteTimeDomainData(samples);
      let sum=0;
      for(let i=0;i<samples.length;i++){const v=(samples[i]-128)/128;sum+=v*v}
      const rms=Math.sqrt(sum/samples.length);
      if(rms>0.018){speechStarted=true;lastVoiceAt=Date.now()}
      else if(speechStarted&&Date.now()-lastVoiceAt>2500){stopAutomatically();return}
      voiceMonitorFrame=requestAnimationFrame(monitor);
     };
     voiceMonitorFrame=requestAnimationFrame(monitor);
    }
   }catch(e){console.warn('Автоматичне визначення паузи недоступне:',e)}
  }
 }catch(e){statusEl.textContent='Немає доступу до мікрофона. Дозвольте доступ у браузері.';wakeBusy=false;if(wakeEnabled)setTimeout(startWakeRecognition,700)}
}
button.onclick=()=>{
 if(!recording){startRecording(false)}
 else{recording=false;button.disabled=true;button.textContent='Обробка…';recorder.stop()}
};
async function speakUkrainian(text){
 if(!text||!text.trim())return;
 let audioUrl=null;
 try{
  const r=await fetch("/api/voice/speak",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({text:text.slice(0,3000)})});
  if(!r.ok)throw new Error("Не вдалося створити українське озвучення");
  const audioBlob=await r.blob();
  audioUrl=URL.createObjectURL(audioBlob);
  const audio=new Audio(audioUrl);
  // Чекаємо саме завершення відтворення, а не лише запуску аудіо.
  await new Promise((resolve,reject)=>{
   audio.addEventListener("ended",resolve,{once:true});
   audio.addEventListener("error",()=>reject(new Error("Помилка відтворення аудіо")),{once:true});
   audio.play().catch(reject);
  });
 }catch(e){
  statusEl.textContent+="\\n\\nОзвучення не завершилося: "+e.message+" Перевірте звук браузера.";
 }finally{
  if(audioUrl)URL.revokeObjectURL(audioUrl);
 }
}
async function sendAudio(blob){
 try{
  const ext=blob.type.includes('ogg')?'ogg':'webm',form=new FormData();
  form.append('file',blob,'recording.'+ext);
  let voiceSession=localStorage.getItem('voiceSessionId');
  if(!voiceSession){voiceSession=(crypto.randomUUID?crypto.randomUUID():String(Date.now())+Math.random());localStorage.setItem('voiceSessionId',voiceSession)}
  form.append('session_id',voiceSession);
  statusEl.textContent='Розпізнаю мовлення та виконую команду…';
  const response=await fetch('/api/voice',{method:'POST',body:form});
  const data=await response.json();if(!response.ok)throw new Error(data.detail||'Помилка обробки');
  statusEl.textContent='Розпізнано: '+(data.recognized||'—')+'\\n\\nРезультат: '+data.reply;
  await speakUkrainian(data.reply);
  if(data.command)load();
 }catch(e){statusEl.textContent='Помилка: '+e.message}
 finally{
  button.disabled=false;button.textContent='🎙 Почати запис';
  recording=false;wakeBusy=false;
  if(wakeEnabled){
   statusEl.textContent='Відповідь завершена. Повертаюся в режим очікування — скажіть «Окей, Алекс».';
   setTimeout(()=>{if(wakeEnabled&&!recording&&!wakeBusy)startWakeRecognition()},900);
  }
 }
}
load();setInterval(load,300000);
</script></body></html>""")
