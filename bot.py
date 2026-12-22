"""Buyurtma guruhidagi 1C mahsuloti bor cheklarni ikkinchi guruhga ko'chiradi.

Ishga tushirish: python bot.py
Kerakli o'zgaruvchilar (.env faylida yoki serverning Variables bo'limida):
  BOT_TOKEN                       BotFather bergan token
  SOURCE_ID, TARGET_ID, OWNER_ID  ixtiyoriy: server qayta yonganda guruhlar ulangan holda qoladi
Sozlash: botni ikkala guruhga admin qilib qo'shing, keyin
  buyurtmalar tushadigan guruhda  /manba
  cheklar boradigan guruhda       /qabul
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
STATE = DIR / "state.json"
ENV = DIR / ".env"
CFG = {**dict(line.strip().split("=", 1) for line in (ENV.read_text("utf-8").splitlines() if ENV.exists() else [])
              if "=" in line), **os.environ}
TOKEN = CFG.get("BOT_TOKEN", "").strip()
if not TOKEN:
    sys.exit("BOT_TOKEN topilmadi: .env fayliga yoki serverning Variables bo'limiga yozing")

ORDER = re.compile(r"\b([A-Z]{2,}-\d{6}-\d+)\b(?:\s*\((\d+)/(\d+)\))?")
# "C" lotincha ham, kirillcha ham bo'lishi mumkin
ONE_C = re.compile(r"1[CС]\s*dagi mahsulotlar\s*\(\s*[1-9]|1[CС]:\s*\d", re.I)
COMMAND = re.compile(r"/(manba|qabul)(?:@\w+)?\s*$", re.I)
ANONYMOUS_ADMIN = 1087968824
CONTINUATION_SEC = 120

S = {key: int(CFG[name]) if CFG.get(name) else None
     for key, name in (("owner", "OWNER_ID"), ("source", "SOURCE_ID"), ("target", "TARGET_ID"))}
S |= {"offset": 0, "orders": {}}
last = {}  # oxirgi ko'p qismli chek: sarlavhasiz davomini tanish uchun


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
    key, other = ("source", "target") if role == "manba" else ("target", "source")
    # Buyruq hammaga ochiq, lekin ulangan guruhni boshqasiga faqat birinchi sozlagan
    # odam almashtiradi: begona odam mijozlar chekini o'z guruhiga burib yubormasin
    if S[key] not in (None, chat) and (S["owner"] is None or user != S["owner"]):
        return reply("Boshqa guruh allaqachon ulangan. Uni faqat botni birinchi sozlagan odam almashtira oladi.")
    if role == "manba" and not is_admin(chat, int(TOKEN.split(":")[0])):
        return reply("Avval meni shu guruhda admin qiling, keyin buyruqni qayta yozing.")

    S["owner"], S[key] = S["owner"] or user, chat
    if S[other] == chat:
        S[other] = None
    save()
    log(f"/{role}: {msg['chat'].get('title')} ({chat})")
    done = "✅ Buyurtmalarni shu guruhdan olaman." if role == "manba" else "✅ 1C cheklarini shu guruhga yuboraman."
    todo = "/qabul" if role == "manba" else "/manba"
    reply(done + ("\nBot tayyor." if S[other] else f"\nEndi ikkinchi guruhda {todo} deb yozing."))


def handle(msg):
    global last
    chat = msg["chat"]["id"]
    if "migrate_to_chat_id" in msg:  # guruh superguruhga aylansa, ID o'zgaradi
        for key in ("source", "target"):
            if S[key] == chat:
                S[key] = msg["migrate_to_chat_id"]
        return
    text = (msg.get("text") or msg.get("caption") or "").strip()
    if cmd := COMMAND.match(text):
        return setup(msg, cmd[1].lower())
    if chat != S["source"] or not text:
        return

    sender, mid = msg.get("from", {}).get("id"), msg["message_id"]
    first_line = text.splitlines()[0]
    head = ORDER.search(first_line)
    if head and (head[2] or "yangi buyurtma" in first_line.lower()):
        oid = head[1]
        order = S["orders"].setdefault(oid, {"one_c": False, "wait": [], "sent": []})
        last = {"id": oid, "sender": sender, "date": msg["date"], "left": int(head[3] or 1) - int(head[2] or 1)}
    elif (last.get("left", 0) > 0 and last["sender"] == sender
          and msg["date"] - last["date"] <= CONTINUATION_SEC):
        oid = last["id"]
        order = S["orders"][oid]
        last["left"] -= 1
    else:
        return

    if mid not in order["wait"] + order["sent"]:
        order["wait"].append(mid)
    order["one_c"] = order["one_c"] or bool(ONE_C.search(text))
    log(f"{oid}: chek keldi, 1C {'bor' if order['one_c'] else 'yoq'}")
    while len(S["orders"]) > 500:
        S["orders"].pop(next(iter(S["orders"])))


def flush():
    """1C mahsuloti bor buyurtmalarning hali yuborilmagan qismlarini yuboradi."""
    if not (S["source"] and S["target"]):
        return
    for oid, order in S["orders"].items():
        while order["one_c"] and order["wait"]:
            mid = min(order["wait"])
            try:
                api("copyMessage", chat_id=S["target"], from_chat_id=S["source"], message_id=mid)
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
    log(f"@{api('getMe')['username']} ishga tushdi. Manba: {S['source']}, qabul: {S['target']}")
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
