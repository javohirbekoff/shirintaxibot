# Shirin Taxi Telegram boti

Bot yo‘lovchidan zakaz oladi, uni balansi yetarli tasdiqlangan haydovchilarga yuboradi va birinchi muvaffaqiyatli qabulda komissiyani yechadi. Admin paneli `/admin` orqali ochiladi.

## Railway orqali ishga tushirish

1. Loyihani Railway xizmatiga ulang. Railway `requirements.txt` orqali kutubxonalarni o‘rnatadi va `Procfile` orqali `python main.py` buyrug‘ini aniqlaydi. Zarur bo‘lsa, xizmat sozlamasidagi **Start Command** maydoniga `python main.py` yozing. [Railway qurish sozlamalari](https://docs.railway.com/builds/build-configuration)
2. **Variables** bo‘limiga `BOT_TOKEN`, `ADMIN_ID`, `ADMIN_USERNAME`, `DRIVERS_CHANNEL_ID` va `ORDERS_CHANNEL_ID` kiriting. Bir nechta admin uchun `ADMIN_ID` qiymatida ID larni vergul bilan ajrating. `ADMIN_USERNAME` ga username’ni `@` siz yozing. `BOT_TOKEN` qiymatini BotFather beradi. [.env namunasi](.env.example)
3. Xizmatga **Volume** ulang va uning mount path qiymatini `/data` qiling. Bot bazani avtomatik ravishda `/data/taxi.sqlite3` faylida yaratadi. `DB_PATH` qiymatini qo‘lda bersangiz, u Volume ichidagi mutlaq yo‘l bo‘lsin. [Railway Volume hujjati](https://docs.railway.com/volumes)
4. Ikkita yopiq Telegram kanal yarating. Botni har ikkala kanalga post yuborish huquqi bilan admin qiling. Masalan, `https://t.me/c/1234567890/7` post havolasiga mos kanal ID si `-1001234567890`. [Telegram kanal ID formati](https://core.telegram.org/api/bots/ids#supergroup-channel-ids)
5. Xizmatni **bitta nusxada** ishga tushiring. Bot Telegram long polling orqali ishlaydi. Har bir admin bot bilan shaxsiy chatda `/start`, keyin `/admin` yuboradi.

## Mahalliy ishga tushirish

Python 3.11 yoki undan yangi versiya kerak. Windows CMD orqali:

```cmd
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
if not exist .env copy .env.example .env
notepad .env
```

`.env` fayliga haqiqiy token, admin ID, admin username va kanal ID larini kiriting. Admin username’ni `@` belgisiz yozing.

```cmd
.venv\Scripts\python.exe main.py
```

## Bot qanday ishlaydi

- Yo‘lovchi telefonini qo‘lda kiritadi. Bot O‘zbekistonning 9 xonali raqamlarini `+998` bilan saqlaydi. Xalqaro raqam `+` va mamlakat kodi bilan kiritiladi. Zakaz tasdiqlangach, haydovchilarga telefon maydonisiz yuboriladi. Taklifda zakaz ID si ko‘rsatiladi. Taklifni olgan barcha haydovchilarga safar tavsifi ko‘rsatiladi. Yo‘lovchining telefon raqami zakazni olgan haydovchiga shaxsiy xabarda va yopiq arxiv kanaliga yuboriladi. Balansi yetarli tasdiqlangan haydovchi topilmasa, zakaz navbatda qoladi va bunday haydovchi paydo bo‘lganda yuboriladi.
- Har bir Telegram akkaunti bir marta yo‘lovchi yoki haydovchi rolini tanlaydi. Bot tanlovni SQLite da saqlaydi va boshqa rolni tanlashga yo‘l qo‘ymaydi.
- Yo‘lovchi va haydovchi tanlovi, shuningdek haydovchining balans tugmalari Telegram klaviaturasining pastida chiqadi. Admin panelidagi menyu va boshqaruv tugmalari inline ko‘rinishda qoladi.
- Haydovchi anketa va mashina rasmini yuboradi. Admin uni tasdiqlagach, haydovchiga balansni ko‘rish va to‘ldirish tugmalari keladi. To‘ldirish tugmasi `ADMIN_USERNAME` dagi admin bilan bog‘laydi. Bot rasmli anketani yopiq kanalga joylaydi. Rad etilgan haydovchi arizani qayta yuborishi mumkin.
- Komissiyaning boshlang‘ich miqdori `1 000 so‘m`. Admin miqdorni `/admin` ichidan o‘zgartiradi va haydovchi balansini Telegram ID orqali to‘ldiradi. Qabul paytida bot amaldagi komissiyani tekshiradi.
- Admin panelidagi balansdan ayirish amali haydovchi balansidan faqat mavjud mablag‘ doirasida yechadi. Admin `/start` matnini va balans to‘ldirish admin username’ini o‘zgartirishi mumkin.
- Xabarlar holati bo‘limida oxirgi reklama kampaniyasining holati va yetkazilgan/yetkazilmagan xabarlar soni ko‘rinadi. Dastur kutilmaganda to‘xtasa, faol kampaniya keyingi ishga tushganda `Uzilgan` deb belgilanadi.
- Yo‘lovchi “Taksi chaqirish” tugmasi bilan zakaz beradi. Haydovchi taklifdagi “Zakazni olish” tugmasini bosib, zakazni qabul qiladi. To‘liq zakaz uni olgan haydovchiga shaxsiy xabarda boradi. Qolgan takliflar yopiladi va zakaz yopiq kanalda arxivlanadi.
- Haydovchi zakazni qabul qilgach, yo‘lovchiga haydovchi ismi, telefoni, mashina modeli va davlat raqami yuboriladi. Zakazlar kanalida yo‘lovchi ismi va Telegram ID’si hamda haydovchi va mashina ma’lumotlari saqlanadi.
- Admin matn, rasm, video yoki ovozli xabarni alohida haydovchilar yoki yo‘lovchilar guruhiga yuborishi mumkin. Bot Telegram orqali kelgan inline tugmalarni nusxaga qo‘shadi. [Telegram Bot API `copyMessage`](https://core.telegram.org/bots/api#copymessage)
- Bot qayta ishga tushganda SQLite da saqlangan zakaz va ariza xabarlarini yetkazishda davom etadi. Yuborish tasdiqlanishi bilan SQLite ga yozish orasida jarayon uzilsa, Telegram xabari takrorlanishi mumkin. Tasdiqlashgacha tugallanmagan anketalar va zakaz shakllari xotirada turadi. Bunday shaklni `/start` orqali qayta boshlash mumkin.
