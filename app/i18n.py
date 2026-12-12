TEXT = {
 'uk': {'title':'Голосовий помічник','subtitle':'Хмарна система обліку постачальників, товарів і поставок.','suppliers':'Постачальники','products':'Товари','deliveries':'Поставки','status':'Стан системи'},
 'en': {'title':'Voice Assistant','subtitle':'Cloud system for managing suppliers, products and deliveries.','suppliers':'Suppliers','products':'Products','deliveries':'Deliveries','status':'System status'}
}
def translate(language: str, key: str) -> str:
    return TEXT.get(language, TEXT['uk']).get(key, key)
