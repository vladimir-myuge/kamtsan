"""Telegram bot: where a product is cheapest around a location.

Works in private chats and in groups:
    /price בירה          the bot asks for a location (reply to its message with 📎 → Location)
    /price 1000 חלב      radius in metres (default 500)
    reply to a location message with /price קפה
Answer: the cheapest matching offer in the nearest store that has one, and the cheapest offers
within the radius, compared per kg / l / unit when the pack size is known.

Group privacy mode stays on (the bot sees only commands and replies to its own messages), so the
location comes from (1) the message the command replies to, (2) a location sent as a reply to the
bot, (3) the user's last location in this chat. Locations are kept in memory only, for 3 hours.

    TELEGRAM_BOT_TOKEN=... python -m kamtsan.bot      # long polling: no public URL needed
The database is the one config.py points to (local file, or KAMTSAN_DB=md:kamtsan + MOTHERDUCK_TOKEN).
"""
import html
import json
import math
import os
import re
import statistics
import time
import traceback
import urllib.error
import urllib.request

from .config import DB_PATH, connect

DEFAULT_RADIUS_M = 500
MAX_RADIUS_M = 20_000
NEAREST_MAX_M = 5_000        # how far to look for "the nearest store that sells it"
LOCATION_TTL_S = 3 * 3600
OTHERS_SHOWN = 2             # runners-up listed after the cheapest offer in the radius

CHAIN_NAMES = {
    "SHUFERSAL": "Shufersal", "DOR_ALON": "Dor Alon", "SUPER_YUDA": "Super Yuda", "TIV_TAAM": "Tiv Taam",
    "VICTORY_NEW_SOURCE": "Victory", "RAMI_LEVY": "Rami Levy", "OSHER_AD": "Osher Ad",
    "KESHET": "Keshet Teamim", "YOHANANOF": "Yochananof", "HAZI_HINAM": "Hazi Hinam",
    "MAHSANI_ASHUK_NEW_SOURCE": "Mahsanei HaShuk", "ZOL_VEBEGADOL": "Zol VeBegadol",
}
UNIT = {"l": "л", "kg": "кг", "unit": "шт", "m": "м"}

# Product names in the data are Hebrew; a few common words typed in Russian or English are translated.
WORDS = {
    "пиво": "בירה", "beer": "בירה", "молоко": "חלב", "milk": "חלב", "хлеб": "לחם", "bread": "לחם",
    "яйца": "ביצים", "eggs": "ביצים", "кофе": "קפה", "coffee": "קפה", "сыр": "גבינה", "cheese": "גבינה",
    "вода": "מים", "water": "מים", "сахар": "סוכר", "sugar": "סוכר", "рис": "אורז", "rice": "אורז",
    "курица": "עוף", "chicken": "עוף", "водка": "וודקה", "vodka": "וודקה", "вино": "יין", "wine": "יין",
    "кола": "קולה", "cola": "קולה", "сок": "מיץ", "juice": "מיץ", "бананы": "בננה", "банан": "בננה",
    "помидоры": "עגבניה", "огурцы": "מלפפון", "макароны": "פסטה", "pasta": "פסטה",
    "шоколад": "שוקולד", "chocolate": "שוקולד", "сметана": "שמנת", "йогурт": "יוגורט", "yogurt": "יוגורט",
    "чай": "תה", "tea": "תה", "мука": "קמח", "соль": "מלח", "хумус": "חומוס", "hummus": "חומוס",
    "тунец": "טונה", "tuna": "טונה", "масло": "חמאה", "butter": "חמאה", "виски": "וויסקי",
}

# Items that match the word but are not what people mean by it.
EXCLUDE = {"בירה": ["מאלט", "שנדי", "ללא אלכוהול", "נטולת אלכוהול", "0.0%"]}

HELP = (
    "Ищу, где товар дешевле всего рядом с вами (цены сетей по закону о прозрачности цен).\n\n"
    "<code>/price בירה</code> — я попрошу геолокацию: ответьте на моё сообщение через 📎 → Геопозиция.\n"
    "<code>/price 1000 חלב</code> — радиус в метрах (по умолчанию 500).\n"
    "Можно ответить командой на сообщение с геолокацией. Геолокация запоминается на 3 часа.\n\n"
    "Названия товаров в данных на иврите; простые слова (пиво, молоко, кофе…) переведу сам. "
    "Если есть товары, название которых начинается с первого слова запроса, беру только их. "
    "Цены сравниваются за литр / кг / штуку, с учётом открытых акций (без клубных)."
)


# ---------- search ----------

_md_con = None


def _db():
    """MotherDuck: one long-lived connection. Local file: open per query, so the pipeline can write."""
    global _md_con
    if DB_PATH.startswith("md:"):
        if _md_con is None:
            _md_con = connect()
        return _md_con, False
    return connect(read_only=True), True


def _distance_m(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6_371_000 * math.asin(math.sqrt(a))


def parse_query(text: str) -> tuple[list[str], int]:
    """'1000 חלב 3%' -> (['חלב', '3%'], 1000). A leading number is the radius in metres."""
    words = text.split()
    radius = DEFAULT_RADIUS_M
    if len(words) > 1 and words[0].isdigit():
        radius = min(max(int(words.pop(0)), 50), MAX_RADIUS_M)
    return [WORDS.get(w.lower(), w) for w in words], radius


def search(words: list[str], lat: float, lon: float, radius_m: int) -> list[dict]:
    """Every matching offer in stores with a street-precise location within max(radius, NEAREST_MAX_M)."""
    reach = max(radius_m, NEAREST_MAX_M)
    dlat = reach / 111_320
    dlon = reach / (111_320 * math.cos(math.radians(lat)))
    # each word must start a word of the item name (חלב matches "חלב 3%" but not "שחלב")
    cond = " and ".join("regexp_matches(p.item_name, ?)" for _ in words)
    params = [lat - dlat, lat + dlat, lon - dlon, lon + dlon] + [
        "(?i)(^|[^\\pL\\pN])" + re.escape(w) for w in words]
    sql = f"""
        select s.chain, s.sub_chain_name, s.name as store, s.address, s.city, s.lat, s.lon,
               p.item_name, p.price, p.best_price, p.best_price_per_std, p.std_unit,
               p.promo_description, p.promo_min_qty, p.club_promo_price, p.snapshot_date
        from stores s
        join prices_latest p using (chain_id, store_id)
        where s.geo_precision = 'street'
          and s.lat between ? and ? and s.lon between ? and ?
          and p.price > 0 and {cond}
    """
    con, close = _db()
    try:
        cur = con.execute(sql, params)
        cols = [d[0] for d in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    finally:
        if close:
            con.close()
    for r in rows:
        for k in ("price", "best_price", "best_price_per_std", "promo_min_qty", "club_promo_price"):
            r[k] = float(r[k]) if r[k] is not None else None
        r["dist"] = _distance_m(lat, lon, r["lat"], r["lon"])
    return [r for r in rows if r["dist"] <= reach]


def relevant(rows: list[dict], words: list[str]) -> list[dict]:
    """Drop EXCLUDE hits, and if some names start with the first query word ("חלב תנובה 3%" for חלב),
    keep only those: otherwise "חלב" is won by toffee or protein pudding that merely mention milk."""
    q = " ".join(words).lower()
    bad = [x for w in words for x in EXCLUDE.get(w, []) if x not in q]
    rows = [r for r in rows if not any(x in r["item_name"] for x in bad)]
    first = words[0].lower()
    head = [r for r in rows if r["item_name"].strip().lower().startswith(first)]
    return head or rows


def rank(rows: list[dict]) -> list[dict]:
    """Sort offers cheapest first. Offers are compared per standard unit (the unit most matches have);
    those without it come after, by pack price. A per-unit price below 30% of the median is a data
    error (wrong pack size) and is dropped."""
    units = [r["std_unit"] for r in rows if r["best_price_per_std"]]
    unit = statistics.mode(units) if units else None
    comparable = [r["best_price_per_std"] for r in rows if r["std_unit"] == unit and r["best_price_per_std"]]
    floor = statistics.median(comparable) * 0.3 if len(comparable) >= 5 else 0
    out = []
    for r in rows:
        r["cmp"] = r["best_price_per_std"] if r["std_unit"] == unit and r["best_price_per_std"] else None
        if r["cmp"] is not None and r["cmp"] < floor:
            continue
        out.append(r)
    return sorted(out, key=lambda r: (r["cmp"] is None, r["cmp"] or r["best_price"], r["dist"]))


def answer(query: str, words: list[str], lat: float, lon: float, radius_m: int) -> str:
    offers = rank(relevant(search(words, lat, lon, radius_m), words))
    q = html.escape(" ".join(words))
    if not offers:
        return f"🔎 «{q}»: ничего не нашёл в {_km(max(radius_m, NEAREST_MAX_M))} от точки."
    lines = [f"🔎 «{q}»"]
    # nearest store with the product: its cheapest offer (offers are already sorted cheapest first)
    nearest_dist = min(r["dist"] for r in offers)
    near = next(r for r in offers if r["dist"] == nearest_dist)
    lines += ["", "📍 <b>Ближайший магазин</b>", _store(near), _offer(near)]
    # cheapest within the radius, one offer per store
    seen, best = set(), []
    for r in offers:
        key = (r["chain"], r["store"], r["address"])
        if r["dist"] <= radius_m and key not in seen:
            seen.add(key)
            best.append(r)
    if not best:
        lines += ["", f"💰 В радиусе {_km(radius_m)} ничего не нашёл."]
    else:
        n = len(best)
        lines += ["", f"💰 <b>Дешевле всего в радиусе {_km(radius_m)}</b> ({n} {_plural(n)})"]
        lines += (["тот же магазин"] if best[0] is near else [_store(best[0]), _offer(best[0])])
        for r in best[1:1 + OTHERS_SHOWN]:
            lines.append(f"• {_chain(r)}, {_km(r['dist'])}: {html.escape(r['item_name'])} — {_price(r)}")
    snap = offers[0]["snapshot_date"]
    lines += ["", f"<i>Цены на {snap:%d.%m}. Магазины без точного адреса не учитываются.</i>"]
    return "\n".join(lines)


def _km(m: float) -> str:
    return f"{m / 1000:.1f} км" if m >= 1000 else f"{round(m / 10) * 10:.0f} м"


def _plural(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "магазин"
    return "магазина" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "магазинов"


def _chain(r: dict) -> str:
    sub = r["sub_chain_name"]
    name = sub if sub and sub != "1" and not sub.isdigit() and r["chain"] == "DOR_ALON" else CHAIN_NAMES.get(r["chain"], r["chain"])
    return html.escape(name)


def _store(r: dict) -> str:
    where = ", ".join(x for x in (r["address"], r["city"]) if x)
    link = f"https://www.openstreetmap.org/?mlat={r['lat']:.6f}&mlon={r['lon']:.6f}#map=18/{r['lat']:.6f}/{r['lon']:.6f}"
    return f'<b>{_chain(r)}</b> · <a href="{link}">{html.escape(where)}</a> · {_km(r["dist"])}'


def _price(r: dict) -> str:
    s = f"{r['best_price']:.2f} ₪"
    if r["cmp"] is not None and r["std_unit"] != "unit":   # "unit" is often the pack (12 eggs = 1 unit)
        s += f" ({r['cmp']:.2f} ₪/{UNIT.get(r['std_unit'], r['std_unit'])})"
    return s


def _offer(r: dict) -> str:
    s = f"{html.escape(r['item_name'])} — <b>{_price(r)}</b>"
    if r["best_price"] < r["price"]:
        s += f"\n   акция, обычная цена {r['price']:.2f} ₪"
        if r["promo_min_qty"] and r["promo_min_qty"] > 1:
            s += f", от {r['promo_min_qty']:g} шт."
        if r["promo_description"]:
            s += f": {html.escape(r['promo_description'])}"
    if r["club_promo_price"] and r["club_promo_price"] < r["best_price"]:
        s += f"\n   по клубной карте {r['club_promo_price']:.2f} ₪"
    return s


# ---------- Telegram ----------

class Telegram:
    def __init__(self, token: str):
        self._base = f"https://api.telegram.org/bot{token}/"

    def __call__(self, method: str, **params):
        req = urllib.request.Request(self._base + method, json.dumps(params).encode(),
                                     {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=params.get("timeout", 0) + 30) as r:
                return json.load(r)["result"]
        except urllib.error.HTTPError as e:   # never print the URL: it holds the token
            raise RuntimeError(f"Telegram {method}: HTTP {e.code} {e.read().decode(errors='replace')[:300]}") from None


class Bot:
    def __init__(self, tg: Telegram):
        self.tg = tg
        self.username = tg("getMe")["username"].lower()
        self.locations: dict[tuple[int, int], tuple[float, float, float]] = {}   # (chat, user) -> lat, lon, t
        self.pending: dict[tuple[int, int], tuple[str, list[str], int, float]] = {}  # (chat, user) -> query

    def send(self, chat: int, text: str, reply_to: int | None = None, markup: dict | None = None):
        params = {"chat_id": chat, "text": text, "parse_mode": "HTML",
                  "link_preview_options": {"is_disabled": True}}
        if reply_to:
            params["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
        if markup:
            params["reply_markup"] = markup
        self.tg("sendMessage", **params)

    def handle(self, msg: dict) -> None:
        chat, private = msg["chat"]["id"], msg["chat"]["type"] == "private"
        user = (msg.get("from") or {}).get("id", 0)
        now = time.time()
        self._expire(now)

        loc = _location(msg)
        if loc:
            self.locations[(chat, user)] = (*loc, now)
            p = self.pending.pop((chat, user), None)
            if p:
                self._run(chat, msg["message_id"], p[0], p[1], p[2], loc, private)
            elif private:
                self.send(chat, "Геолокация сохранена на 3 часа. Теперь напишите, что ищете, например <code>בירה</code>.",
                          markup={"remove_keyboard": True})
            return

        text = (msg.get("text") or "").strip()
        if text.startswith("/"):
            cmd, _, arg = text.partition(" ")
            cmd, _, to = cmd[1:].partition("@")
            if to and to.lower() != self.username:
                return                               # a command for another bot in the group
            cmd = cmd.lower()
            if cmd in ("start", "help"):
                self.send(chat, HELP)
            elif cmd in ("price", "p"):
                self._query(msg, chat, user, arg.strip(), private, now)
        elif private and text:
            self._query(msg, chat, user, text, private, now)

    def _query(self, msg, chat, user, text, private, now):
        if not text:
            self.send(chat, "Что ищем? Например: <code>/price בירה</code>", reply_to=msg["message_id"])
            return
        words, radius = parse_query(text)
        loc = _location(msg.get("reply_to_message") or {})
        if not loc and (chat, user) in self.locations:
            loc = self.locations[(chat, user)][:2]
        if loc:
            self._run(chat, msg["message_id"], text, words, radius, loc, private)
            return
        self.pending[(chat, user)] = (text, words, radius, now)
        if private:
            markup = {"keyboard": [[{"text": "📍 Отправить геолокацию", "request_location": True}]],
                      "resize_keyboard": True, "one_time_keyboard": True}
            self.send(chat, "Где вы? Нажмите кнопку ниже или отправьте точку через 📎 → Геопозиция.", markup=markup)
        else:
            self.send(chat, "Где вы? Ответьте на это сообщение геолокацией (📎 → Геопозиция).",
                      reply_to=msg["message_id"],
                      markup={"force_reply": True, "selective": True,
                              "input_field_placeholder": "📎 → Геопозиция"})

    def _run(self, chat, reply_to, text, words, radius, loc, private):
        try:
            self.tg("sendChatAction", chat_id=chat, action="typing")
        except Exception:
            pass
        reply = answer(text, words, loc[0], loc[1], radius)
        self.send(chat, reply, reply_to=reply_to, markup={"remove_keyboard": True} if private else None)

    def _expire(self, now: float) -> None:
        for d, i in ((self.locations, 2), (self.pending, 3)):
            for k in [k for k, v in d.items() if now - v[i] > LOCATION_TTL_S]:
                del d[k]

    def run_forever(self) -> None:
        self.tg("setMyCommands", commands=[
            {"command": "price", "description": "Где дешевле рядом: /price בירה  или  /price 1000 חלב"},
            {"command": "help", "description": "Как пользоваться"},
        ])
        print(f"@{self.username} is running (database: {'MotherDuck' if DB_PATH.startswith('md:') else DB_PATH})",
              flush=True)
        offset = None
        while True:
            try:
                updates = self.tg("getUpdates", offset=offset, timeout=50, allowed_updates=["message"])
            except Exception as e:
                print(f"getUpdates failed: {e}", flush=True)
                time.sleep(5)
                continue
            for u in updates:
                offset = u["update_id"] + 1
                msg = u.get("message")
                if not msg:
                    continue
                try:
                    self.handle(msg)
                except Exception:
                    traceback.print_exc()
                    try:
                        self.send(msg["chat"]["id"], "Что-то сломалось, попробуйте ещё раз.")
                    except Exception:
                        pass


def _location(msg: dict) -> tuple[float, float] | None:
    loc = msg.get("location") or (msg.get("venue") or {}).get("location")
    return (loc["latitude"], loc["longitude"]) if loc else None


def main() -> None:
    token = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    if not token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN (from @BotFather).")
    Bot(Telegram(token)).run_forever()


if __name__ == "__main__":
    main()
