/* CLIC — brauzerda forma tekshiruvi va "Saqlash" tugmasi uchun loading holati.
   Qoidalar app.py dagi server tekshiruvi bilan bir xil (server baribir qayta tekshiradi). */
(function () {
  'use strict';

  const REQUIRED_MSG = 'Bu maydon majburiy.';
  const NAME_RE = /^[A-Za-zА-Яа-яЁёЎўҚқҒғҲҳʻʼ'` -]{2,50}$/;

  function luhn(num) {
    let sum = 0;
    for (let i = 0; i < num.length; i++) {
      let d = +num[num.length - 1 - i];
      if (i % 2 === 1) { d *= 2; if (d > 9) d -= 9; }
      sum += d;
    }
    return sum % 10 === 0;
  }

  function age(d) {
    const t = new Date();
    let a = t.getFullYear() - d.getFullYear();
    if (t.getMonth() < d.getMonth() || (t.getMonth() === d.getMonth() && t.getDate() < d.getDate())) a--;
    return a;
  }

  // Har bir qoida: qiymat -> xato matni yoki null
  const RULES = {
    name: (v, el) => NAME_RE.test(v.trim()) ? null : `${el.dataset.label || 'Maydon'} 2–50 ta harfdan iborat bo'lishi kerak.`,
    username: v => /^[A-Za-z][A-Za-z0-9_.]{2,29}$/.test(v.trim()) ? null
      : "Login 3–30 belgi: lotin harfi bilan boshlanib, harf, raqam, _ yoki . bo'lsin.",
    card: v => {
      const n = v.replace(/\D/g, '');
      if (n.length !== 16) return "Karta raqami 16 ta raqamdan iborat bo'lishi kerak.";
      return luhn(n) ? null : "Karta raqami noto'g'ri (nazorat raqami mos emas).";
    },
    phone: v => {
      let p = v.replace(/[^\d+]/g, '');
      if (p.startsWith('998')) p = '+' + p;
      return /^\+998\d{9}$/.test(p) ? null : "Telefon +998 XX XXX XX XX formatida bo'lishi kerak.";
    },
    email: v => /^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$/.test(v.trim()) && v.trim().length <= 120 ? null
      : "Elektron pochta manzili noto'g'ri.",
    money: v => {
      const s = v.replace(/\s/g, '').replace(',', '.');
      if (!/^-?\d+(\.\d+)?$/.test(s)) return 'Karta summasini raqamda kiriting.';
      if (+s < 0) return "Summa manfiy bo'lishi mumkin emas.";
      if (+s > 1e12) return 'Summa juda katta.';
      if (!/^\d+(\.\d{1,2})?$/.test(s)) return "Summada ko'pi bilan 2 ta kasr raqam bo'lishi mumkin.";
      return null;
    },
    birthdate: v => {
      const d = new Date(v + 'T00:00:00');
      if (isNaN(d)) return "Sana noto'g'ri (YYYY-MM-DD).";
      if (d > new Date()) return "Tug'ilgan sana kelajakda bo'lishi mumkin emas.";
      if (d.getFullYear() < 1900) return "Tug'ilgan sana noto'g'ri.";
      return age(d) < 16 ? "Ro'yxatdan o'tish uchun yoshingiz kamida 16 bo'lishi kerak." : null;
    },
    address: v => {
      const n = v.trim().replace(/\s+/g, ' ').length;
      return n >= 5 && n <= 200 ? null : "Manzil 5–200 belgidan iborat bo'lsin.";
    },
    amount: (v, el) => {
      const s = v.replace(/\s/g, '').replace(',', '.');
      if (!/^\d+(\.\d{1,2})?$/.test(s)) return "Summani musbat raqamda kiriting (ko'pi bilan 2 ta kasr).";
      const x = +s, min = +el.dataset.min, max = +el.dataset.max, bal = +el.dataset.balance;
      if (x < min) return `Eng kam summa — ${fmt(min)}.`;
      if (x > max) return `Bitta amal uchun eng ko'p summa — ${fmt(max)}.`;
      const type = el.form.elements.type && el.form.elements.type.value;
      if (type === 'withdraw' && x > bal) return `Kartada mablag' yetarli emas. Joriy balans: ${fmt(bal)}.`;
      return null;
    },
    password: v => {
      if (v.length < 8) return "Parol kamida 8 ta belgidan iborat bo'lsin.";
      if (v.length > 128) return 'Parol juda uzun (ko\'pi bilan 128 belgi).';
      if (!/[A-Za-z]/.test(v) || !/\d/.test(v)) return "Parolda kamida bitta harf va bitta raqam bo'lsin.";
      return null;
    },
  };

  function fmt(n) {
    return n.toFixed(2).replace(/\B(?=(\d{3})+(?!\d))/g, ' ') + " so'm";
  }

  // data-required-if="name" — boshqa maydon to'ldirilgan bo'lsa majburiy;
  // data-required-if="name=value" — boshqa maydon shu qiymatda bo'lsa majburiy.
  function conditionallyRequired(el) {
    const cond = el.dataset.requiredIf;
    if (!cond) return false;
    const [name, expected] = cond.split('=');
    const other = el.form.elements[name];
    if (!other) return false;
    return expected === undefined ? !!other.value : other.value === expected;
  }

  function validateField(el) {
    const form = el.form;
    const v = el.value;
    let err = null;
    if (el.type === 'radio' || el.closest('.field[hidden]')) { showError(el, null); return true; }

    if (!v.trim()) {
      if (el.required || conditionallyRequired(el)) {
        err = el.dataset.requiredMsg || REQUIRED_MSG;
      }
    } else if (el.dataset.match) {
      err = v === form.elements[el.dataset.match].value ? null : 'Parollar mos emas.';
    } else if (el.dataset.rule && RULES[el.dataset.rule]) {
      err = RULES[el.dataset.rule](v, el);
    }
    showError(el, err);
    return !err;
  }

  function showError(el, msg) {
    const box = el.closest('.field');
    const out = document.getElementById(el.id + '-error');
    if (out) out.textContent = msg || '';
    if (box) box.classList.toggle('has-error', !!msg);
    el.toggleAttribute('aria-invalid', !!msg);
    if (box) box.classList.toggle('is-valid', !msg && !!el.value.trim());
  }

  function setLoading(btn, on) {
    if (!btn) return;
    const label = btn.querySelector('.btn-label');
    if (on) {
      btn.dataset.originalText = label.textContent;
      label.textContent = btn.dataset.loadingText || 'Saqlanmoqda...';
    } else if (btn.dataset.originalText) {
      label.textContent = btn.dataset.originalText;
    }
    btn.disabled = on;
    btn.classList.toggle('loading', on);
    btn.setAttribute('aria-busy', on ? 'true' : 'false');
  }

  document.querySelectorAll('form[data-validate]').forEach(form => {
    form.noValidate = true;
    const inputs = Array.from(form.querySelectorAll('input:not([type=hidden]), select, textarea'));

    inputs.forEach(el => {
      el.addEventListener('blur', () => { if (el.value || el.dataset.touched) validateField(el); el.dataset.touched = 1; });
      el.addEventListener('input', () => {
        if (el.closest('.field')?.classList.contains('has-error')) validateField(el);
        // Bog'liq maydon (masalan, parolni takrorlash) ham qayta tekshiriladi
        inputs.filter(o => (o.dataset.match === el.name ||
                            (o.dataset.requiredIf || '').split('=')[0] === el.name) && o.dataset.touched)
              .forEach(validateField);
      });
    });

    form.addEventListener('submit', e => {
      const btn = form.querySelector('button[type=submit]');
      if (btn && btn.disabled) { e.preventDefault(); return; }   // ikki marta yuborishdan himoya
      const firstBad = inputs.filter(el => !validateField(el))[0];
      if (firstBad) {
        e.preventDefault();
        firstBad.focus();
        return;
      }
      setLoading(btn, true);
    });
  });

  // "Orqaga" tugmasi bilan qaytilganda tugma qayta faol bo'lsin
  window.addEventListener('pageshow', () => {
    document.querySelectorAll('button.loading').forEach(b => setLoading(b, false));
  });

  // Karta raqamini 4 tadan guruhlash
  document.querySelectorAll('input[data-rule=card]').forEach(el => {
    el.addEventListener('input', () => {
      el.value = el.value.replace(/\D/g, '').slice(0, 16).replace(/(\d{4})(?=\d)/g, '$1 ');
    });
  });
  // Telefon raqamiga +998 avtomatik qo'shish
  document.querySelectorAll('input[data-rule=phone]').forEach(el => {
    el.addEventListener('focus', () => { if (!el.value) el.value = '+998 '; });
    el.addEventListener('blur', () => { if (el.value.trim() === '+998') el.value = ''; });
  });

  // Parolni ko'rsatish / yashirish
  document.querySelectorAll('input[type=password]').forEach(el => {
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'pw-toggle'; b.textContent = "Ko'rsatish";
    b.setAttribute('aria-label', "Parolni ko'rsatish");
    b.addEventListener('click', () => {
      const show = el.type === 'password';
      el.type = show ? 'text' : 'password';
      b.textContent = show ? 'Yashirish' : "Ko'rsatish";
    });
    const wrap = document.createElement('div');
    wrap.className = 'pw-wrap';
    el.parentNode.insertBefore(wrap, el);
    wrap.append(el, b);
  });

  // Pul amallari: tur o'zgarganda parol maydonini ko'rsatish/yashirish va summani qayta tekshirish
  document.querySelectorAll('form[data-validate]').forEach(form => {
    const radios = form.querySelectorAll('input[name=type]');
    if (!radios.length) return;
    const amount = form.elements.amount;
    const sync = () => {
      const type = form.elements.type.value;
      form.querySelectorAll('.show-if-withdraw').forEach(box => { box.hidden = type !== 'withdraw'; });
      if (amount && amount.value) validateField(amount);
    };
    radios.forEach(r => r.addEventListener('change', sync));
    sync();
    form.querySelectorAll('.chip[data-amount]').forEach(chip => chip.addEventListener('click', () => {
      amount.value = chip.dataset.amount;
      amount.dataset.touched = 1;
      validateField(amount);
      amount.focus();
    }));
  });

  // Nusxalash tugmalari (API kalit, misol kod)
  document.querySelectorAll('[data-copy]').forEach(btn => btn.addEventListener('click', async () => {
    const src = document.querySelector(btn.dataset.copy);
    const text = src.textContent.trim();
    try {
      await navigator.clipboard.writeText(text);
    } catch (_) {           // eski brauzerlar uchun
      const range = document.createRange(); range.selectNodeContents(src);
      const sel = getSelection(); sel.removeAllRanges(); sel.addRange(range);
      document.execCommand('copy');
    }
    const old = btn.textContent;
    btn.textContent = 'Nusxalandi ✓';
    setTimeout(() => { btn.textContent = old; }, 1600);
  }));

  // Xabarlarni yopish
  document.querySelectorAll('.alert .close').forEach(b =>
    b.addEventListener('click', () => b.closest('.alert').remove()));
})();
