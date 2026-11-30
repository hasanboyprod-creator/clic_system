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

## Rollar

- **user** — o'z profilini ko'radi va tahrirlaydi (parolni o'zgartirish ham shu yerda).
- **admin** — barcha foydalanuvchilar, qidiruv/filtr, statistika, yangi foydalanuvchi
  qo'shish, rolni o'zgartirish, o'chirish.
