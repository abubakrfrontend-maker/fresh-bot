"""Buyurtma guruhlaridagi 1C mahsuloti bor cheklarni bitta qabul guruhiga ko'chiradi.

Ishga tushirish: python bot.py
Kerakli o'zgaruvchilar (.env faylida yoki serverning Variables bo'limida):
  BOT_TOKEN                       BotFather bergan token
  SOURCE_ID, TARGET_ID, OWNER_ID  ixtiyoriy boshlang'ich sozlama, SOURCE_ID vergul bilan bir nechta bo'lishi mumkin
Railway'da Volume ulansa, /manba va /qabul sozlamalari qayta yonganda ham saqlanadi.
Sozlash: botni guruhlarga admin qilib qo'shing, keyin
  buyurtmalar tushadigan har bir guruhda  /manba   (istalgancha guruh)
  cheklar boradigan guruhda               /qabul   (bitta guruh)
Manbani uzish uchun botni o'sha guruhdan chiqarib yuboring.
"""
import http.client
import json
import os
import re
import sys
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

DIR = Path(__file__).resolve().parent
ENV = DIR / ".env"
CFG = {**dict(line.strip().split("=", 1) for line in (ENV.read_text("utf-8").splitlines() if ENV.exists() else [])
              if "=" in line), **os.environ}
TOKEN = CFG.get("BOT_TOKEN", "").strip()
if not TOKEN:
    sys.exit("BOT_TOKEN topilmadi: .env fayliga yoki serverning Variables bo'limiga yozing")

VOLUME = CFG.get("RAILWAY_VOLUME_MOUNT_PATH")
STATE = Path(VOLUME or DIR) / "state.json"
FORGETS = "RAILWAY_PROJECT_ID" in CFG and not VOLUME  # Volume'siz Railway qayta yonganda fayllar o'chadi

# Buyurtma raqami: FE-261222-0018, FE-1234, №1234, #1234; yonida (1/2) bo'lishi mumkin
ORDER = re.compile(r"((?:\b[A-ZА-Я]+-|№\s*|#)\d{3,}(?:-\d+)*)(?:\s*\((\d+)/(\d+)\))?", re.I)
TITLE = re.compile(r"yangi\s+buyurtma|янги\s+буюртма|новый\s+заказ", re.I)
# "C" lotincha ham, kirillcha ham bo'lishi mumkin
ONE_C = re.compile(r"1[CС]\s*dagi mahsulotlar\s*\(\s*[1-9]|1[CС]:\s*\d", re.I)
# Sarlavhasi boshqacha bo'lsa ham chek ekanini bildiradi: bo'sh bo'lmagan 1C bo'limi yoki 1C kodli ro'yxat qatori
RECEIPT = re.compile(r"1[CС]\s*dagi mahsulotlar\s*\(\s*[1-9]|^\s*\d+\.\s.*1[CС]:\s*\d", re.I | re.M)
COMMAND = re.compile(r"/(manba|qabul)(?:@\w+)?\s*$", re.I)
ANONYMOUS_ADMIN = 1087968824
CONTINUATION_SEC = 120

S = {
    "owner": int(CFG.get("OWNER_ID") or 0) or None,
    "target": int(CFG.get("TARGET_ID") or 0) or None,
    "sources": [int(x) for x in CFG.get("SOURCE_ID", "").split(",") if x.strip()],
    "offset": 0,
    "orders": {},
}
last = {}  # guruh -> oxirgi ko'p qismli chek: sarlavhasiz davomini tanish uchun


class ApiError(Exception):
    pass


def log(*parts):
    print(time.strftime("%d.%m %H:%M:%S"), *parts, flush=True)


def save():
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(S, ensure_ascii=False), "utf-8")
    tmp.replace(STATE)


def api(method, **params):
    """Tarmoq xatosi va limitda qayta urinadi, Telegram rad etsa ApiError beradi."""
    wait = 2
    while True:
        try:
            req = urllib.request.Request(
                f"https://api.telegram.org/bot{TOKEN}/{method}",
                json.dumps(params).encode(), {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=70) as r:
                return json.load(r)["result"]
        except urllib.error.HTTPError as e:
            try:
                body = json.loads(e.read())
            except ValueError:
                body = {}
            reason = body.get("description", f"HTTP {e.code}")
            if e.code == 429:
                time.sleep(body.get("parameters", {}).get("retry_after", 5) + 1)
                continue
            if e.code in (400, 401, 403, 404):
                raise ApiError(reason) from None
        except (OSError, ValueError, http.client.HTTPException) as e:
            reason = type(e).__name__
        log(f"{method}: {reason}, {wait} soniyadan keyin qayta urinaman")
        time.sleep(wait)
        wait = min(wait * 2, 60)


def is_admin(chat, user):
    return api("getChatMember", chat_id=chat, user_id=user)["status"] in ("creator", "administrator")


def setup(msg, role):
    chat, user = msg["chat"]["id"], msg.get("from", {}).get("id")

    def reply(text):
        api("sendMessage", chat_id=chat, text=text)

    if msg["chat"]["type"] not in ("group", "supergroup"):
        return reply("Bu buyruqni guruh ichida yozing.")
    if user == ANONYMOUS_ADMIN or "sender_chat" in msg:
        user = None
    if role == "manba":  # hammaga ochiq, eski manbalar ham ulangan holda qoladi
        if chat == S["target"]:
            return reply("Bu guruh 1C cheklarini qabul qiladi, uni manba qilib bo'lmaydi.")
        if not is_admin(chat, int(TOKEN.split(":")[0])):
            return reply("Avval meni shu guruhda admin qiling, keyin buyruqni qayta yozing.")
        if chat not in S["sources"]:
            S["sources"].append(chat)
        text = f"✅ Buyurtmalarni shu guruhdan olaman. Ulangan manbalar: {len(S['sources'])} ta."
    else:
        # Qabul guruhini faqat birinchi sozlagan odam almashtiradi:
        # begona odam mijozlar chekini o'z guruhiga burib yubormasin
        if S["target"] not in (None, chat) and (S["owner"] is None or user != S["owner"]):
            return reply("Qabul guruhi allaqachon ulangan. Uni faqat birinchi sozlagan odam almashtira oladi.")
        S["owner"], S["target"] = S["owner"] or user, chat
        if chat in S["sources"]:
            S["sources"].remove(chat)
        text = "✅ 1C cheklarini shu guruhga yuboraman."
    save()
    log(f"/{role}: {msg['chat'].get('title')} ({chat})")
    if not S["target"]:
        text += "\nEndi cheklar boradigan guruhda /qabul deb yozing."
    elif not S["sources"]:
        text += "\nEndi buyurtmalar tushadigan guruhda /manba deb yozing."
    else:
        text += "\nBot tayyor."
    if FORGETS:
        text += "\n⚠️ Serverga Volume ulanmagan: bot qayta yonsa, buyruqni yana yozish kerak bo'ladi."
    reply(text)


def handle(msg):
    chat = msg["chat"]["id"]
    if "migrate_to_chat_id" in msg:  # guruh superguruhga aylansa, ID o'zgaradi
        new = msg["migrate_to_chat_id"]
        S["sources"] = [new if c == chat else c for c in S["sources"]]
        S["target"] = new if S["target"] == chat else S["target"]
        for order in S["orders"].values():
            order["chat"] = new if order["chat"] == chat else order["chat"]
        return
    text = (msg.get("text") or msg.get("caption") or "").strip()
    if cmd := COMMAND.match(text):
        return setup(msg, cmd[1].lower())
    if chat not in S["sources"] or not text:
        return

    sender, mid = msg.get("from", {}).get("id"), msg["message_id"]
    head = None
    for line in text.splitlines()[:3]:
        found = ORDER.search(line)
        if found and (found[2] or TITLE.search(line)):
            head = found
            break
    prev = last.get(chat, {})
    if head:
        oid = f"{head[1]} ({chat})"
        order = S["orders"].setdefault(oid, {"chat": chat, "one_c": False, "wait": [], "sent": []})
        last[chat] = {"id": oid, "sender": sender, "date": msg["date"], "left": int(head[3] or 1) - int(head[2] or 1)}
    elif (prev.get("left", 0) > 0 and prev["sender"] == sender
          and msg["date"] - prev["date"] <= CONTINUATION_SEC):
        oid = prev["id"]
        order = S["orders"][oid]
        prev["left"] -= 1
    elif RECEIPT.search(text):
        oid = f"xabar {mid} ({chat})"
        order = S["orders"].setdefault(oid, {"chat": chat, "one_c": False, "wait": [], "sent": []})
    else:
        log(f"xabar {mid} ({chat}): chek emas, o'tkazib yuborildi")
        return

    if mid not in order["wait"] + order["sent"]:
        order["wait"].append(mid)
    order["one_c"] = order["one_c"] or bool(ONE_C.search(text))
    log(f"{oid}: chek keldi, 1C {'bor' if order['one_c'] else 'yoq'}")
    while len(S["orders"]) > 500:
        S["orders"].pop(next(iter(S["orders"])))


def flush():
    """1C mahsuloti bor buyurtmalarning hali yuborilmagan qismlarini yuboradi."""
    if not S["target"]:
        return
    for oid, order in S["orders"].items():
        while order["one_c"] and order["wait"]:
            mid = min(order["wait"])
            try:
                api("copyMessage", chat_id=S["target"], from_chat_id=order["chat"], message_id=mid)
                log(f"{oid}: yuborildi")
            except ApiError as e:
                log(f"{oid}: yuborilmadi: {e}")
                if "message to copy not found" not in str(e).lower():
                    break  # keyingi aylanishda qayta urinadi
            order["wait"].remove(mid)
            order["sent"].append(mid)
            save()


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if STATE.exists():
        S.update(json.loads(STATE.read_text("utf-8")))
    log(f"@{api('getMe')['username']} ishga tushdi. Manba: {S['sources']}, qabul: {S['target']}")
    if FORGETS:
        log("DIQQAT: Volume ulanmagan, /manba va /qabul sozlamalari qayta yonganda unutiladi")
    while True:
        updates = api("getUpdates", offset=S["offset"], timeout=50, allowed_updates=["message", "my_chat_member"])
        for u in updates:
            S["offset"] = u["update_id"] + 1
            try:
                if "message" in u:
                    handle(u["message"])
                elif "my_chat_member" in u:
                    m = u["my_chat_member"]
                    log(f"Guruh: {m['chat'].get('title')} ({m['chat']['id']}), botning holati: {m['new_chat_member']['status']}")
            except Exception:  # bitta xato xabar botni to'xtatmasin
                log(traceback.format_exc())
        if updates:
            save()
        flush()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
