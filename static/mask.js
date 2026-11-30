/* CLIC — telefon raqami uchun input maskasi.
   Ko'rinishi: +998 (90) 123-45-67
   - "+998" doimiy, o'chirib bo'lmaydi;
   - faqat raqam kiritiladi (harf va belgilar qabul qilinmaydi);
   - ko'pi bilan 9 ta raqam;
   - nusxa qo'yilganda (paste) "+998 90 123 45 67", "998901234567", "90-123-45-67" — hammasi tushuniladi.
   Ishlatish: <input data-mask="uz-phone">  */
(function (global) {
  'use strict';

  const PREFIX = '+998 ';
  const DIGITS = 9;

  // Maydon qiymatidan foydalanuvchi kiritgan 9 ta raqamni ajratib oladi
  function extract(value) {
    const s = String(value || '');
    let d = s.replace(/\D/g, '');
    // "+998" prefiksi (yoki "998901234567" kabi to'liq raqam). Prefikssiz 9 xonali raqam
    // (masalan, operator 99: "998123456") kesilmaydi.
    if (d.startsWith('998') && (s.trimStart().startsWith('+') || d.length > DIGITS)) d = d.slice(3);
    // Prefiks turgan maydonga to'liq xalqaro raqam qo'yilsa: "+998 " + "+998 93 111 22 33"
    if (d.length >= DIGITS + 3 && d.startsWith('998')) d = d.slice(3);
    return d.slice(0, DIGITS);
  }

  // 9 ta (yoki kamroq) raqamni maska ko'rinishiga keltiradi
  function format(d) {
    let s = PREFIX;
    if (!d) return s;
    s += '(' + d.slice(0, 2);
    if (d.length >= 2) s += ')';
    if (d.length > 2) s += ' ' + d.slice(2, 5);
    if (d.length > 5) s += '-' + d.slice(5, 7);
    if (d.length > 7) s += '-' + d.slice(7, 9);
    return s;
  }

  // Formatlangan matnda k-raqamdan keyingi pozitsiya (kursor uchun)
  function caretAfter(formatted, k) {
    if (k <= 0) return PREFIX.length + (formatted.length > PREFIX.length ? 1 : 0);
    let seen = 0;
    for (let i = PREFIX.length; i < formatted.length; i++) {
      if (/\d/.test(formatted[i]) && ++seen === k) return i + 1;
    }
    return formatted.length;
  }

  // Kursorgacha nechta (foydalanuvchi) raqami borligini sanaydi
  function digitsBefore(value, pos) {
    return Math.max(0, value.slice(0, pos).replace(/\D/g, '').length - 3);
  }

  function setCaret(el, pos) {
    if (document.activeElement === el) el.setSelectionRange(pos, pos);
  }

  function render(el, digits, caretDigits) {
    const f = format(digits);
    el.value = f;
    setCaret(el, caretAfter(f, Math.min(caretDigits, digits.length)));
  }

  function attach(el) {
    if (el.dataset.maskReady) return;
    el.dataset.maskReady = '1';
    el.setAttribute('inputmode', 'numeric');
    // maxlength qo'yilmaydi: brauzer qo'yilgan (paste) matnni maska ishlashidan oldin kesib qo'yadi.
    // Uzunlikni maskaning o'zi cheklaydi (9 ta raqam).
    el.removeAttribute('maxlength');
    if (el.value) el.value = format(extract(el.value));  // serverdan kelgan "+998901234567"

    el.addEventListener('focus', () => {
      if (!el.value) el.value = PREFIX;
      requestAnimationFrame(() => {
        if (el.selectionStart < PREFIX.length) setCaret(el, el.value.length);
      });
    });

    el.addEventListener('blur', () => {
      if (!extract(el.value)) el.value = '';           // faqat prefiks qolsa — bo'sh (majburiy xatosi chiqadi)
    });

    // Raqam bo'lmagan belgini yozishga ruxsat yo'q. Bir yo'la kiritilgan matnda (avtoto'ldirish,
    // klaviatura taklifi) raqamlar bo'lsa — qabul qilinadi, "input" ichida faqat raqamlar olinadi.
    el.addEventListener('beforeinput', e => {
      if ((e.inputType === 'insertText' || e.inputType === 'insertCompositionText')
          && e.data && !/\d/.test(e.data)) {
        e.preventDefault();
        flash(el);
      }
    });

    // O'chirish: formatlash belgilarini "sakrab o'tib" raqamni o'chiradi, prefiksga tegmaydi
    el.addEventListener('keydown', e => {
      if (e.key !== 'Backspace' && e.key !== 'Delete') return;
      const start = el.selectionStart, end = el.selectionEnd;
      const d = extract(el.value);
      e.preventDefault();
      if (start !== end) {                              // belgilangan qismni o'chirish
        const a = digitsBefore(el.value, Math.max(start, PREFIX.length));
        const b = digitsBefore(el.value, end);
        return render(el, d.slice(0, a) + d.slice(b), a);
      }
      const k = digitsBefore(el.value, start);
      if (e.key === 'Backspace') {
        if (k === 0) return;
        render(el, d.slice(0, k - 1) + d.slice(k), k - 1);
      } else {
        if (k >= d.length) return;
        render(el, d.slice(0, k) + d.slice(k + 1), k);
      }
      el.dispatchEvent(new Event('input', { bubbles: true }));
    });

    // Har qanday o'zgarish (yozish, paste, avtoto'ldirish) — qayta formatlash
    el.addEventListener('input', () => {
      const pos = el.selectionStart ?? el.value.length;
      const raw = el.value;
      const k = digitsBefore(raw, pos);
      const d = extract(raw);
      if (format(d) !== raw) render(el, d, k);
    });

    // Kursorni prefiks ichiga qo'yib bo'lmaydi
    ['click', 'keyup', 'select'].forEach(ev => el.addEventListener(ev, () => {
      if (el.value && el.selectionStart < PREFIX.length && el.selectionEnd <= PREFIX.length) {
        setCaret(el, PREFIX.length + (el.value.length > PREFIX.length ? 1 : 0));
      }
    }));
  }

  // Noto'g'ri belgi bosilganda qisqa vizual signal
  function flash(el) {
    const box = el.closest('.field') || el;
    box.classList.remove('mask-reject');
    void box.offsetWidth;
    box.classList.add('mask-reject');
  }

  global.ClicMask = { extract, format, caretAfter, attach, DIGITS };

  if (typeof document !== 'undefined') {
    document.querySelectorAll('input[data-mask="uz-phone"]').forEach(attach);
  }
})(typeof window !== 'undefined' ? window : this);
