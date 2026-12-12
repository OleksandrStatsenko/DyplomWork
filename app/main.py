from datetime import date
from decimal import Decimal
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.config import settings
from app.database import Base, engine, get_db
from app.models import Supplier, Product, Delivery

app = FastAPI(title="Cloud Voice Assistant", version="1.0.0", description="Bilingual Ukrainian/English assistant API")

@app.on_event("startup")
def startup():
    if engine: Base.metadata.create_all(bind=engine)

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
def health(): return {"status":"ok", "service":"Cloud Voice Assistant"}
@app.get("/api/suppliers")
def list_suppliers(db: Session = Depends(get_db)): return db.scalars(select(Supplier).order_by(Supplier.id)).all()
@app.post("/api/suppliers", status_code=201)
def add_supplier(payload: SupplierIn, db: Session = Depends(get_db)):
    item=Supplier(**payload.model_dump()); db.add(item); db.commit(); db.refresh(item); return item
@app.get("/api/products")
def list_products(db: Session = Depends(get_db)): return db.scalars(select(Product).order_by(Product.id)).all()
@app.post("/api/products", status_code=201)
def add_product(payload: ProductIn, db: Session = Depends(get_db)):
    item=Product(**payload.model_dump()); db.add(item); db.commit(); db.refresh(item); return item
@app.get("/api/deliveries")
def list_deliveries(db: Session = Depends(get_db)): return db.scalars(select(Delivery).order_by(Delivery.delivery_date.desc())).all()
@app.post("/api/deliveries", status_code=201)
def add_delivery(payload: DeliveryIn, db: Session = Depends(get_db)):
    if not db.get(Supplier,payload.supplier_id): raise HTTPException(404,"Supplier not found")
    if not db.get(Product,payload.product_id): raise HTTPException(404,"Product not found")
    item=Delivery(**payload.model_dump()); db.add(item); db.commit(); db.refresh(item); return item
@app.put("/api/suppliers/{item_id}")
def update_supplier(item_id: int, payload: SupplierIn, db: Session = Depends(get_db)):
    item = db.get(Supplier, item_id)
    if not item: raise HTTPException(404, "Supplier not found")
    for key, value in payload.model_dump().items(): setattr(item, key, value)
    db.commit(); db.refresh(item); return item

@app.delete("/api/suppliers/{item_id}", status_code=204)
def delete_supplier(item_id: int, db: Session = Depends(get_db)):
    item = db.get(Supplier, item_id)
    if not item: raise HTTPException(404, "Supplier not found")
    db.delete(item)
    try: db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(409, "Supplier is referenced by deliveries")

@app.put("/api/products/{item_id}")
def update_product(item_id: int, payload: ProductIn, db: Session = Depends(get_db)):
    item = db.get(Product, item_id)
    if not item: raise HTTPException(404, "Product not found")
    for key, value in payload.model_dump().items(): setattr(item, key, value)
    db.commit(); db.refresh(item); return item

@app.delete("/api/products/{item_id}", status_code=204)
def delete_product(item_id: int, db: Session = Depends(get_db)):
    item = db.get(Product, item_id)
    if not item: raise HTTPException(404, "Product not found")
    db.delete(item)
    try: db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(409, "Product is referenced by deliveries")

@app.put("/api/deliveries/{item_id}")
def update_delivery(item_id: int, payload: DeliveryIn, db: Session = Depends(get_db)):
    item = db.get(Delivery, item_id)
    if not item: raise HTTPException(404, "Delivery not found")
    if not db.get(Supplier, payload.supplier_id) or not db.get(Product, payload.product_id):
        raise HTTPException(404, "Supplier or product not found")
    for key, value in payload.model_dump().items(): setattr(item, key, value)
    db.commit(); db.refresh(item); return item

@app.delete("/api/deliveries/{item_id}", status_code=204)
def delete_delivery(item_id: int, db: Session = Depends(get_db)):
    item = db.get(Delivery, item_id)
    if not item: raise HTTPException(404, "Delivery not found")
    db.delete(item); db.commit()

@app.get("/", response_class=HTMLResponse)
def dashboard():
    return HTMLResponse('''<!doctype html><html lang="uk"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Voice Assistant</title><style>body{font:16px system-ui;margin:0;background:#f3f6fb;color:#172033}main{max-width:950px;margin:40px auto;padding:20px}header,.card{background:white;border-radius:16px;padding:22px;margin-bottom:16px;box-shadow:0 4px 20px #15284a12}header{display:flex;justify-content:space-between;gap:16px;align-items:center}section{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:14px}.num{font-size:30px;font-weight:700}select{padding:9px;border-radius:8px}@media(max-width:600px){main{margin:8px;padding:10px}header{align-items:flex-start;flex-direction:column}}</style></head><body><main><header><div><h1 id="title">Голосовий помічник</h1><div id="subtitle">Хмарна система обліку постачальників, товарів і поставок.</div></div><select id="lang"><option value="uk">Українська</option><option value="en">English</option></select></header><section><div class="card"><span id="s1">Постачальники</span><div class="num" id="suppliers">—</div></div><div class="card"><span id="s2">Товари</span><div class="num" id="products">—</div></div><div class="card"><span id="s3">Поставки</span><div class="num" id="deliveries">—</div></div></section><div class="card"><b id="status">Стан системи</b><p id="health">Перевірка...</p><a href="/docs">API documentation / Документація API</a></div></main><script>const d={uk:{title:'Голосовий помічник',subtitle:'Хмарна система обліку постачальників, товарів і поставок.',s1:'Постачальники',s2:'Товари',s3:'Поставки',status:'Стан системи'},en:{title:'Voice Assistant',subtitle:'Cloud system for managing suppliers, products and deliveries.',s1:'Suppliers',s2:'Products',s3:'Deliveries',status:'System status'}};document.getElementById('lang').onchange=e=>{for(const [k,v] of Object.entries(d[e.target.value]))document.getElementById(k).textContent=v};async function load(){for(const n of ['suppliers','products','deliveries']){try{const r=await fetch('/api/'+n);document.getElementById(n).textContent=(await r.json()).length}catch{document.getElementById(n).textContent='—'}}const h=await fetch('/health');document.getElementById('health').textContent=h.ok?'OK':'Unavailable'}load();</script></body></html>''')
