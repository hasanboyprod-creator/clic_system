# CLIC tizimi — foydalanuvchilarni ro'yxatdan o'tkazish

Flask + SQLite. Ikki rol: **admin** va **user**.

## Ishga tushirish

```bash
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
./venv/bin/python app.py
```

Brauzerda: http://127.0.0.1:5000

Birinchi ishga tushirishda standart admin yaratiladi: login `admin`, parol `admin123`
(`ADMIN_USERNAME`, `ADMIN_EMAIL`, `ADMIN_PASSWORD` muhit o'zgaruvchilari bilan o'zgartiriladi).
Eski bazadagi foydalanuvchilarga avtomatik login beriladi (`admin`, `user<id>`).

## Ro'yxatdan o'tish formasi

`*` — majburiy, qolganlari ixtiyoriy. Ixtiyoriy maydon bo'sh qolsa — tekshirilmaydi,
to'ldirilsa — to'liq tekshiriladi.

| Maydon | Majburiy | Tekshiruv |
|---|---|---|
| Ism, familiya | ✔ | 2–50 harf (lotin/kirill, `'` ruxsat) |
| Otasining ismi | — | 2–50 harf |
| Tug'ilgan sana | — | kelajakda emas, ≥ 1900, kamida 16 yosh |
| Telefon | ✔ | `+998XXXXXXXXX`, takrorlanmas |
| Elektron pochta | ✔ | to'g'ri format, takrorlanmas |
| Manzil | — | 5–200 belgi |
| Karta raqami | ✔ | 16 raqam, Luhn nazorat raqami, takrorlanmas |
| Karta summasi | ✔ | raqam, ≥ 0, ko'pi bilan 2 kasr |
| Login | ✔ | 3–30 belgi, lotin harfi bilan boshlanadi, takrorlanmas (katta-kichik harf farqsiz) |
| Parol + takrorlash | ✔ | kamida 8 belgi, harf va raqam; ikkalasi mos |

Tekshiruv ikki joyda: brauzerda (`static/form.js` — xato maydon tagida darhol chiqadi)
va serverda (`app.py` — asosiy, chetlab o'tib bo'lmaydi).

**Saqlash** bosilganda tugma o'chadi, spinner va "Saqlanmoqda..." chiqadi (ikki marta
yuborib bo'lmaydi), so'ng "Ma'lumotlar muvaffaqiyatli saqlandi." xabari ko'rsatiladi.

## Kirish

Login **yoki** pochta + parol.

## Parolni tiklash

1. Kirish sahifasida "Parolni unutdingizmi?" → login yoki pochta kiritiladi.
2. Pochtaga bir martalik havola yuboriladi (30 daqiqa amal qiladi).
3. Havola orqali yangi parol o'rnatiladi; havola shundan so'ng ishlamaydi.

Haqiqiy xat yuborish uchun SMTP sozlang:

```bash
export SMTP_HOST=smtp.gmail.com SMTP_PORT=587 SMTP_USER=... SMTP_PASSWORD=... SMTP_FROM=...
```

SMTP sozlanmagan bo'lsa, havola konsolga chiqariladi, `python app.py` (debug) rejimida
esa sahifada ham ko'rsatiladi — faqat sinov uchun.

## Pul qo'shish va yechish

- **user** — profil sahifasida o'z kartasiga pul qo'shadi yoki yechadi.
  Pul yechish parol bilan tasdiqlanadi.
- **admin** — admin paneldan foydalanuvchini tanlab ("Pul amallari"), uning kartasiga
  pul qo'shadi yoki yechadi (parol so'ralmaydi).

| Maydon | Majburiy | Tekshiruv |
|---|---|---|
| Amal turi | ✔ | qo'shish / yechish |
| Summa | ✔ | 1 000 – 100 000 000 so'm, ko'pi bilan 2 kasr; yechishda balansdan oshmasin |
| Izoh | — | ko'pi bilan 200 belgi |
| Parol | faqat user pul yechganda | joriy parol |

Har bir amal `transactions` jadvaliga yoziladi (summa, qoldiq, izoh, kim bajargani) va
profilda "Amallar tarixi" sifatida ko'rinadi. Balans atomik o'zgaradi (`BEGIN IMMEDIATE`,
`balance >= summa` sharti bilan) — manfiy bo'lib qolmaydi. Har bir forma bir martalik
token bilan yuboriladi, shuning uchun bitta amal ikki marta bajarilmaydi.

## API (boshqa tizimlar uchun)

Boshqa tizimlar (do'kon, ilova, bot) CLIC foydalanuvchisining kartasidan pul yechishi mumkin.

### 1. API kalit olish

Admin → **API kalitlar** → tizim nomini kiritib **Kalit yaratish**. Kalit (`clic_...`) faqat
bir marta ko'rsatiladi — nusxalab oling. Bazada faqat uning SHA-256 hash'i saqlanadi.
Kalit sizib chiqsa — shu sahifada **Bekor qilish**.

Kalitni faqat serverda saqlang (muhit o'zgaruvchisi), brauzer/mobil ilova kodiga qo'ymang.

### 2. So'rovlar

Har bir so'rovda: `Authorization: Bearer <kalit>` (yoki `X-API-Key: <kalit>`).

| Metod va manzil | Vazifasi |
|---|---|
| `GET  /api/v1/ping` | Kalitni tekshirish |
| `GET  /api/v1/cards/<karta>/balance` | Karta egasi va balansi |
| `POST /api/v1/withdraw` | **Pul yechish** |
| `GET  /api/v1/transactions/<id>` | Shu kalit bilan bajarilgan amal holati |

### 3. Pul yechish

```bash
curl -X POST http://127.0.0.1:5000/api/v1/withdraw \
  -H "Authorization: Bearer clic_..." \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: order-12345" \
  -d '{"card_number": "8600123456789012", "amount": 50000, "note": "Buyurtma #12345"}'
```

| Maydon | Majburiy | Tekshiruv |
|---|---|---|
| `card_number` | ✔ | 16 raqam (bo'shliqlar mumkin) |
| `amount` | ✔ | son yoki satr, 1 000 – 100 000 000, ko'pi bilan 2 kasr, balansdan oshmasin |
| `note` | — | matn, ko'pi bilan 200 belgi |
| `Idempotency-Key` (sarlavha) | ✔ | 8–64 belgi; har bir to'lov uchun noyob (masalan, buyurtma ID) |

**Idempotency-Key** — tarmoq uzilib so'rov qayta yuborilsa, pul ikki marta yechilmaydi:
xuddi shu kalit bilan qayta so'rov asl natijani qaytaradi (`"idempotent_replay": true`).
Shu kalit boshqa karta/summa bilan yuborilsa — `409`.

Muvaffaqiyatli javob (`201`):

```json
{"ok": true, "idempotent_replay": false,
 "transaction": {"id": 42, "type": "withdraw", "amount": 50000.0, "balance_after": 100000.0,
                 "currency": "UZS", "card_number": "8600 **** **** 9012",
                 "note": "Buyurtma #12345", "created_at": "2026-11-30 15:40:00"}}
```

Xato javobi: `{"ok": false, "error": {"code": "...", "message": "...", "fields": {...}}}`

| HTTP | `code` | Sababi |
|---|---|---|
| 400 | `missing_idempotency_key`, `invalid_idempotency_key`, `invalid_json` | So'rov formati |
| 401 | `missing_api_key`, `invalid_api_key`, `revoked_api_key` | Kalit |
| 404 | `card_not_found` | Karta yo'q |
| 409 | `idempotency_conflict` | Kalit boshqa to'lovda ishlatilgan |
| 422 | `validation_error` (+ `fields`), `insufficient_funds`, `amount_too_small`, `amount_too_large` | Ma'lumot |

Tayyor Python misol: `examples/withdraw_example.py`.

API orqali yechilgan pul foydalanuvchi tarixida **API · <kalit nomi>** bo'lib ko'rinadi.

## Rollar

- **user** — o'z profilini ko'radi va tahrirlaydi (parolni o'zgartirish ham shu yerda).
- **admin** — barcha foydalanuvchilar, qidiruv/filtr, statistika, yangi foydalanuvchi
  qo'shish, rolni o'zgartirish, o'chirish.
