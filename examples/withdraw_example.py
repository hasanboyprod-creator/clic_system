"""CLIC API orqali boshqa tizimdan pul yechish misoli (faqat Python standart kutubxonasi).

Ishlatish:
    export CLIC_API_URL=http://127.0.0.1:5000/api/v1
    export CLIC_API_KEY=clic_...            # Admin panel → API kalitlar
    python examples/withdraw_example.py 8600123456789012 50000 "Buyurtma #12345"
"""
import json
import os
import sys
import uuid
import urllib.error
import urllib.request

API_URL = os.environ.get("CLIC_API_URL", "http://127.0.0.1:5000/api/v1").rstrip("/")
API_KEY = os.environ.get("CLIC_API_KEY")


def call(method, path, body=None, idempotency_key=None):
    headers = {"Authorization": f"Bearer {API_KEY}", "Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    req = urllib.request.Request(API_URL + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.load(resp)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


def withdraw(card_number, amount, note=None, idempotency_key=None):
    """Pul yechadi. idempotency_key — sizning tizimingizdagi buyurtma/to'lov ID'si bo'lgani ma'qul:
    tarmoq xatosida xuddi shu kalit bilan qayta yuborsangiz, pul ikki marta yechilmaydi."""
    key = idempotency_key or f"pay-{uuid.uuid4().hex}"
    body = {"card_number": card_number, "amount": amount}
    if note:
        body["note"] = note
    for attempt in range(3):            # tarmoq uzilsa — o'sha kalit bilan qayta urinish xavfsiz
        try:
            return call("POST", "/withdraw", body, idempotency_key=key)
        except (urllib.error.URLError, TimeoutError) as exc:
            print(f"Tarmoq xatosi ({exc}), qayta urinish {attempt + 1}/3...")
    raise SystemExit("CLIC serveriga ulanib bo'lmadi.")


if __name__ == "__main__":
    if not API_KEY:
        raise SystemExit("CLIC_API_KEY muhit o'zgaruvchisini o'rnating.")
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    card, amount = sys.argv[1], sys.argv[2]
    note = sys.argv[3] if len(sys.argv) > 3 else None

    status, balance = call("GET", f"/cards/{card}/balance")
    print("Balans:", status, json.dumps(balance, ensure_ascii=False))

    status, result = withdraw(card, amount, note)
    print("Pul yechish:", status, json.dumps(result, ensure_ascii=False, indent=2))
    if result.get("ok"):
        print(f"✓ {result['transaction']['amount']:,.2f} so'm yechildi. "
              f"Qoldiq: {result['transaction']['balance_after']:,.2f} so'm")
    else:
        print(f"✗ Xato [{result['error']['code']}]: {result['error']['message']}")
