"""Telegram bot: where beer is cheapest around a location (the beer map's data, as a chat answer).

Works in private chats and in groups:
    /beer                    any beer; the bot asks for a location (reply to it with 📎 → Location)
    /beer goldstar maccabi   brands (English, Hebrew or Russian names, prefixes are fine)
    /beer 1000 carlsberg     radius in metres (default 500)
    reply to a location message with /beer
Answer: the cheapest beer per liter in the nearest store, and the cheapest stores within the radius.
Data: web_beer_prices (one cheapest offer per store and brand, volumes fixed, suspect prices dropped).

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
import time
import traceback
import urllib.error
import urllib.request

from .config import DB_PATH, connect

DEFAULT_RADIUS_M = 500
MAX_RADIUS_M = 20_000
NEAREST_MAX_M = 5_000        # how far to look for "the nearest store that sells it"
LOCATION_TTL_S = 3 * 3600
OTHERS_SHOWN = 2             # runners-up listed after the cheapest store in the radius
MAP_URL = "https://vladimir-myuge.github.io/kamtsan/"

CHAIN_NAMES = {
    "SHUFERSAL": "Shufersal", "DOR_ALON": "Dor Alon", "SUPER_YUDA": "Super Yuda", "TIV_TAAM": "Tiv Taam",
    "VICTORY_NEW_SOURCE": "Victory", "RAMI_LEVY": "Rami Levy", "OSHER_AD": "Osher Ad",
    "KESHET": "Keshet Teamim", "YOHANANOF": "Yochananof", "HAZI_HINAM": "Hazi Hinam",
    "MAHSANI_ASHUK_NEW_SOURCE": "Mahsanei HaShuk", "ZOL_VEBEGADOL": "Zol VeBegadol",
}
# Russian spellings of the brands in dbt/seeds/beer_brands.csv (English and Hebrew come from the seed).
RU_BRANDS = {
    "goldstar": ["голдстар", "гольдстар"], "maccabi": ["маккаби", "макаби"], "carlsberg": ["карлсберг"],
    "heineken": ["хайнекен", "хейнекен"], "tuborg": ["туборг"], "corona": ["корона"],
    "stella": ["стелла", "стела"], "weihenstephan": ["вайенштефан", "вайнштефан"], "paulaner": ["пауланер"],
    "becks": ["бекс"], "budweiser": ["будвайзер"], "kronenbourg": ["кроненбург"],
    "krombacher": ["кромбахер"], "guinness": ["гиннесс", "гиннес"], "malka": ["малка"],
    "estrella": ["эстрелла", "эстрея"],
}
ANY = {"any", "all", "beer", "пиво", "любое", "בירה"}

HELP = (
    "🍺 Ищу, где пиво дешевле всего рядом с вами (цены сетей по закону о прозрачности цен).\n\n"
    "<code>/beer</code> — любое пиво; я попрошу геолокацию: ответьте на моё сообщение через 📎 → Геопозиция.\n"
    "<code>/beer goldstar maccabi</code> — конкретные марки (можно по-русски или на иврите).\n"
    "<code>/beer 1000 carlsberg</code> — радиус в метрах (по умолчанию 500).\n"
    "<code>/brands</code> — список марок.\n"
    "Можно ответить командой на сообщение с геолокацией. Геолокация запоминается на 3 часа.\n\n"
    "Сравниваю цену за литр с учётом открытых акций (клубные показываю отдельно). Без безалкогольного и солодового."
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


def _rows(sql: str, params: list) -> list[dict]:
    con, close = _db()
    try:
        cur = con.execute(sql, params)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]
    finally:
        if close:
            con.close()


_brands: list[dict] | None = None


def brands() -> list[dict]:
    """[{brand_id, name_en, name_he, aliases}] from the beer_brands seed."""
    global _brands
    if _brands is None:
        _brands = _rows("select brand_id, name_en, name_he from beer_brands order by name_en", [])
        for b in _brands:
            b["aliases"] = [b["brand_id"], b["name_en"].lower(), b["name_he"], *RU_BRANDS.get(b["brand_id"], [])]
    return _brands


def parse_query(text: str) -> tuple[list[str], int, list[str]]:
    """'1000 goldstar маккаби' -> (['goldstar', 'maccabi'], 1000, unknown words). [] = any beer."""
    words = text.lower().replace(",", " ").split()
    radius = DEFAULT_RADIUS_M
    if words and words[0].isdigit():
        radius = min(max(int(words.pop(0)), 50), MAX_RADIUS_M)
    chosen, unknown = [], []
    i = 0
    while i < len(words):
        w = words[i]
        if w in ANY:
            i += 1
            continue
        # two-word names ("stella artois", "סטלה ארטואה") first, then a prefix of any alias (≥ 3 letters)
        two = " ".join(words[i:i + 2])
        hit = next((b["brand_id"] for b in brands() if two in b["aliases"]), None)
        if hit:
            i += 2
        else:
            hit = next((b["brand_id"] for b in brands() if len(w) >= 3 and any(a.startswith(w) for a in b["aliases"])), None)
            i += 1
        if hit and hit not in chosen:
            chosen.append(hit)
        elif not hit:
            unknown.append(w)
    return chosen, radius, unknown


def _distance_m(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6_371_000 * math.asin(math.sqrt(a))


def search(brand_ids: list[str], lat: float, lon: float, radius_m: int) -> list[dict]:
    """One offer per store (the cheapest per liter among the chosen brands), stores with a
    street-precise location within max(radius, NEAREST_MAX_M), cheapest first."""
    reach = max(radius_m, NEAREST_MAX_M)
    dlat = reach / 111_320
    dlon = reach / (111_320 * math.cos(math.radians(lat)))
    ids = brand_ids or ["all"]
    rows = _rows(f"""
        select * from web_beer_prices
        where brand_id in ({','.join('?' * len(ids))}) and geo_precision = 'street'
          and lat between ? and ? and lon between ? and ?
    """, [*ids, lat - dlat, lat + dlat, lon - dlon, lon + dlon])
    per_store: dict[tuple, dict] = {}
    for r in rows:
        for k in ("shelf_price", "best_price", "price_per_liter", "volume_l", "promo_min_qty", "club_promo_price"):
            r[k] = float(r[k]) if r[k] is not None else None
        r["dist"] = _distance_m(lat, lon, r["lat"], r["lon"])
        key = (r["chain_id"], r["store_id"])
        if r["dist"] <= reach and (key not in per_store or r["price_per_liter"] < per_store[key]["price_per_liter"]):
            per_store[key] = r
    return sorted(per_store.values(), key=lambda r: (r["price_per_liter"], r["dist"]))


def answer(brand_ids: list[str], lat: float, lon: float, radius_m: int) -> str:
    names = {b["brand_id"]: b["name_en"] for b in brands()}
    title = "🍺 " + (", ".join(names[b] for b in brand_ids) if brand_ids else "Любое пиво")
    stores = search(brand_ids, lat, lon, radius_m)
    if not stores:
        return f"{title}: ничего не нашёл в {_km(max(radius_m, NEAREST_MAX_M))} от точки."
    near = min(stores, key=lambda r: r["dist"])
    lines = [f"<b>{html.escape(title)}</b>", "", "📍 <b>Ближайший магазин</b>", _store(near), _offer(near)]
    inside = [r for r in stores if r["dist"] <= radius_m]
    if not inside:
        lines += ["", f"💰 В радиусе {_km(radius_m)} ничего не нашёл."]
    else:
        n = len(inside)
        lines += ["", f"💰 <b>Дешевле всего в радиусе {_km(radius_m)}</b> ({n} {_plural(n)})"]
        lines += ["тот же магазин"] if inside[0] is near else [_store(inside[0]), _offer(inside[0])]
        for r in inside[1:1 + OTHERS_SHOWN]:
            lines.append(f"• {_chain(r)}, {_km(r['dist'])}: {html.escape(r['product'])} — {_price(r)}")
    b = f"b={','.join(brand_ids)}&" if brand_ids else ""
    lines += ["", f'<a href="{MAP_URL}#{b}z=15&ll={lat:.4f},{lon:.4f}">Карта</a> · '
                  f"<i>цены на {stores[0]['snapshot_date']:%d.%m}, магазины без точного адреса не учитываются</i>"]
    return "\n".join(lines)


def brands_text() -> str:
    return "Марки: " + ", ".join(f"{b['name_en']} ({b['name_he']})" for b in brands()) + \
        "\nНапример: <code>/beer goldstar maccabi</code>"


def _km(m: float) -> str:
    return f"{m / 1000:.1f} км" if m >= 1000 else f"{round(m / 10) * 10:.0f} м"


def _plural(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "магазин"
    return "магазина" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "магазинов"


def _chain(r: dict) -> str:
    sub = r["sub_chain_name"]
    named = r["chain"] == "DOR_ALON" and sub and not sub.isdigit()
    return html.escape(sub if named else CHAIN_NAMES.get(r["chain"], r["chain"]))


def _store(r: dict) -> str:
    where = ", ".join(x for x in (r["address"], r["city"]) if x)
    link = f"https://www.openstreetmap.org/?mlat={r['lat']:.6f}&mlon={r['lon']:.6f}#map=18/{r['lat']:.6f}/{r['lon']:.6f}"
    return f'<b>{_chain(r)}</b> · <a href="{link}">{html.escape(where)}</a> · {_km(r["dist"])}'


def _price(r: dict) -> str:
    return f"{r['best_price']:.2f} ₪ ({r['price_per_liter']:.2f} ₪/л)"


def _offer(r: dict) -> str:
    s = f"{html.escape(r['product'])} — <b>{_price(r)}</b>"
    if r["best_price"] < r["shelf_price"]:
        s += f"\n   акция, обычная цена {r['shelf_price']:.2f} ₪"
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
        self.pending: dict[tuple[int, int], tuple[list[str], int, float]] = {}   # (chat, user) -> brands, radius, t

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
                self._run(chat, msg["message_id"], p[0], p[1], loc, private)
            elif private:
                self.send(chat, "Геолокация сохранена на 3 часа. Теперь /beer или название марки.",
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
            elif cmd == "brands":
                self.send(chat, brands_text())
            elif cmd in ("beer", "b"):
                self._query(msg, chat, user, arg, private, now)
        elif private and text:
            self._query(msg, chat, user, text, private, now)

    def _query(self, msg, chat, user, text, private, now):
        brand_ids, radius, unknown = parse_query(text)
        if unknown:
            self.send(chat, f"Не знаю марку «{html.escape(' '.join(unknown))}». " + brands_text(),
                      reply_to=msg["message_id"])
            return
        loc = _location(msg.get("reply_to_message") or {})
        if not loc and (chat, user) in self.locations:
            loc = self.locations[(chat, user)][:2]
        if loc:
            self._run(chat, msg["message_id"], brand_ids, radius, loc, private)
            return
        self.pending[(chat, user)] = (brand_ids, radius, now)
        if private:
            markup = {"keyboard": [[{"text": "📍 Отправить геолокацию", "request_location": True}]],
                      "resize_keyboard": True, "one_time_keyboard": True}
            self.send(chat, "Где вы? Нажмите кнопку ниже или отправьте точку через 📎 → Геопозиция.", markup=markup)
        else:
            self.send(chat, "Где вы? Ответьте на это сообщение геолокацией (📎 → Геопозиция).",
                      reply_to=msg["message_id"],
                      markup={"force_reply": True, "selective": True,
                              "input_field_placeholder": "📎 → Геопозиция"})

    def _run(self, chat, reply_to, brand_ids, radius, loc, private):
        try:
            self.tg("sendChatAction", chat_id=chat, action="typing")
        except Exception:
            pass
        reply = answer(brand_ids, loc[0], loc[1], radius)
        self.send(chat, reply, reply_to=reply_to, markup={"remove_keyboard": True} if private else None)

    def _expire(self, now: float) -> None:
        for d in (self.locations, self.pending):
            for k in [k for k, v in d.items() if now - v[-1] > LOCATION_TTL_S]:
                del d[k]

    def run_forever(self) -> None:
        self.tg("setMyCommands", commands=[
            {"command": "beer", "description": "Где пиво дешевле рядом: /beer  или  /beer goldstar"},
            {"command": "brands", "description": "Список марок"},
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
