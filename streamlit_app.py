# streamlit_app.py
import os
import re
import json
import requests
import streamlit as st
from streamlit_autorefresh import st_autorefresh

# ==========================
# ESPN
# ==========================
SCOREBOARD_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard"
SUMMARY_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event={event_id}"

headers = {
    "User-Agent": "Mozilla/5.0",
    "Accept": "application/json,text/plain,*/*",
    "Referer": "https://www.espn.com/",
}

REFRESH_SECONDS = 30

# ==========================
# Reglas BASE
# ==========================
Q1_MIN = 60
MAX_MINUTES_BASE = 16
INITIAL_MIN_BASE = 202
INITIAL_MAX_BASE = 219
LIVE_PLUS = 6  # live line >= initial + 6

# ==========================
# Reglas BLOWOUT (independiente)
# ==========================
BLOWOUT_INITIAL_MIN = 202
BLOWOUT_INITIAL_MAX = 231
BLOWOUT_MINUTES_MIN = 30      # después de la mitad del 3er cuarto (aprox)
BLOWOUT_MARGIN_MIN = 15
BLOWOUT_MARGIN_MAX = 30

# ==========================
# Sonidos
# ==========================
SOUND_LIVE_URL = "https://www.soundjay.com/buttons/sounds/button-3.mp3"
SOUND_UNDER_URL = "https://www.soundjay.com/buttons/sounds/button-10.mp3"

# ==========================
# The Odds API
# ==========================
ODDS_API_KEY = os.getenv("ODDS_API_KEY", "").strip()
ODDS_URL = "https://api.the-odds-api.com/v4/sports/basketball_nba/odds"
PREFERRED_BOOKMAKERS = ["draftkings", "fanduel", "betmgm", "pointsbetus"]

# ==========================
# Persistencia de iniciales
# ==========================
STORE_FILE = "initial_totals.json"


def load_store():
    if not os.path.exists(STORE_FILE):
        return {}
    try:
        with open(STORE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        out = {}
        for k, v in data.items():
            try:
                out[str(k)] = float(v)
            except Exception:
                pass
        return out
    except Exception:
        return {}


def save_store(store: dict):
    try:
        with open(STORE_FILE, "w", encoding="utf-8") as f:
            json.dump(store, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


# ==========================
# Session state
# ==========================
if "sound_played_live" not in st.session_state:
    st.session_state.sound_played_live = set()

if "sound_played_under" not in st.session_state:
    # MISMA alarma para base y blowout (una sola vez por juego)
    st.session_state.sound_played_under = set()

if "initial_totals" not in st.session_state:
    st.session_state.initial_totals = load_store()

if "manual_override" not in st.session_state:
    st.session_state.manual_override = False


# ==========================
# Helpers (ESPN)
# ==========================
def fetch_json(url, timeout=15, params=None):
    r = requests.get(url, headers=headers, timeout=timeout, params=params)
    ct = (r.headers.get("Content-Type") or "").lower()
    if r.status_code != 200:
        return None
    if "json" not in ct:
        return None
    try:
        return r.json()
    except ValueError:
        return None


def parse_minutes_elapsed(period, clock_str):
    if not clock_str or ":" not in clock_str:
        return None
    try:
        mm, ss = clock_str.split(":")
        mm = int(mm)
        ss = int(ss)
    except Exception:
        return None

    remaining = mm + (ss / 60.0)
    elapsed_in_q = 12.0 - remaining
    elapsed_total = (max(int(period or 1), 1) - 1) * 12.0 + elapsed_in_q
    return elapsed_total


def get_q1_total(summary_json):
    box = summary_json.get("boxscore", {})
    teams = box.get("teams", [])
    if teams:
        try:
            q1 = 0
            for t in teams:
                ls = t.get("linescores") or []
                q1 += int(ls[0].get("value") or 0)
            return q1
        except Exception:
            pass

    header = summary_json.get("header", {})
    comps = header.get("competitions", [])
    if comps:
        competitors = comps[0].get("competitors", [])
        if competitors:
            try:
                q1 = 0
                for c in competitors:
                    ls = c.get("linescores") or []
                    q1 += int(ls[0].get("value") or 0)
                return q1
            except Exception:
                pass
    return None


def play_sound(url):
    st.markdown(
        f"""
        <audio autoplay>
          <source src="{url}" type="audio/mpeg">
        </audio>
        """,
        unsafe_allow_html=True,
    )


# ==========================
# Helpers (Odds)
# ==========================
def norm_team(name: str) -> str:
    if not name:
        return ""
    s = name.lower().strip()
    s = re.sub(r"[^a-z0-9\s]", "", s)
    s = re.sub(r"\s+", " ", s)
    return s


def pick_book(bookmakers):
    if not bookmakers:
        return None
    by_key = {b.get("key"): b for b in bookmakers if b.get("key")}
    for k in PREFERRED_BOOKMAKERS:
        if k in by_key:
            return by_key[k]
    return bookmakers[0]


def extract_total_line(book):
    if not book:
        return None
    markets = book.get("markets") or []
    totals = next((m for m in markets if m.get("key") == "totals"), None)
    if not totals:
        return None
    outcomes = totals.get("outcomes") or []
    for o in outcomes:
        pt = o.get("point")
        if pt is not None:
            try:
                return float(pt)
            except Exception:
                pass
    return None


@st.cache_data(ttl=30, show_spinner=False)
def fetch_odds_snapshot():
    if not ODDS_API_KEY:
        return None, "❌ No detecté ODDS_API_KEY (variable de entorno)."
    params = {
        "apiKey": ODDS_API_KEY,
        "regions": "us",
        "markets": "totals",
        "oddsFormat": "decimal",
    }
    try:
        r = requests.get(ODDS_URL, params=params, timeout=15)
    except Exception as e:
        return None, f"❌ Error de red Odds API: {e}"

    if r.status_code != 200:
        return None, f"❌ Odds API {r.status_code}: {r.text[:200]}"

    try:
        data = r.json()
    except Exception:
        return None, "❌ Odds API no devolvió JSON."

    used = r.headers.get("x-requests-used") or r.headers.get("X-Requests-Used")
    remaining = r.headers.get("x-requests-remaining") or r.headers.get("X-Requests-Remaining")
    meta = f"Requests used: {used}, remaining: {remaining}" if (used or remaining) else "OK"
    return data, meta


def find_odds_game(odds_data, away_name, home_name):
    if not odds_data:
        return None
    a = norm_team(away_name)
    h = norm_team(home_name)

    for g in odds_data:
        if norm_team(g.get("home_team", "")) == h and norm_team(g.get("away_team", "")) == a:
            return g

    for g in odds_data:
        home = norm_team(g.get("home_team", ""))
        away = norm_team(g.get("away_team", ""))
        if (h in home or home in h) and (a in away or away in a):
            return g

    return None


# ==========================
# UI
# ==========================
st.set_page_config(page_title="NBA Under System", layout="wide")
st.title("🏀 NBA Under System")
st.caption(f"Auto-refresh cada {REFRESH_SECONDS} segundos")
st_autorefresh(interval=REFRESH_SECONDS * 1000, key="auto_refresh")

with st.expander("⚙️ Opciones"):
    c1, c2 = st.columns(2)
    with c1:
        if st.button("Rearmar sonidos"):
            st.session_state.sound_played_live = set()
            st.session_state.sound_played_under = set()
            st.success("Listo.")
    with c2:
        if st.button("Borrar iniciales guardados"):
            st.session_state.initial_totals = {}
            save_store({})
            st.warning("Iniciales borrados (initial_totals.json).")

    st.write("---")
    st.write("**The Odds API**")
    st.write(f"ODDS_API_KEY detectada: {'✅' if ODDS_API_KEY else '❌'}")

    st.write("---")
    st.session_state.manual_override = st.toggle("Permitir override manual del total inicial", value=False)

# ==========================
# Scoreboard (ESPN)
# ==========================
scoreboard = fetch_json(SCOREBOARD_URL)
if not scoreboard:
    st.error("No se pudo leer ESPN scoreboard.")
    st.stop()

events = scoreboard.get("events", [])
live_games = []

for game in events:
    comp = game["competitions"][0]
    stt = comp["status"]["type"]
    if stt.get("state", "") != "in":
        continue

    event_id = str(game.get("id") or comp.get("id"))
    teams = comp["competitors"]
    home = next(t for t in teams if t["homeAway"] == "home")
    away = next(t for t in teams if t["homeAway"] == "away")

    home_score = int(home.get("score") or 0)
    away_score = int(away.get("score") or 0)
    total = home_score + away_score
    status_txt = stt.get("shortDetail", "")

    live_games.append(
        {
            "id": event_id,
            "away": away["team"]["displayName"],
            "home": home["team"]["displayName"],
            "home_score": home_score,
            "away_score": away_score,
            "total": total,
            "status": status_txt,
        }
    )

if not live_games:
    st.info("No hay juegos en vivo ahora. (ESPN)")
    st.write("✅ La app está funcionando. Vuelve cuando haya partido en vivo.")
    st.stop()

st.success("🔥 JUEGO(S) EN VIVO DETECTADO(S) 🔥")

# Odds snapshot (1 por refresh)
odds_data, odds_meta = fetch_odds_snapshot()
st.caption(f"📡 Odds API: {odds_meta}")

# Sonido LIVE una vez por juego
for g in live_games:
    if g["id"] not in st.session_state.sound_played_live:
        play_sound(SOUND_LIVE_URL)
        st.session_state.sound_played_live.add(g["id"])
        break

st.markdown("## Totales Iniciales (AUTO + persistente)")
st.caption("Se guardan en initial_totals.json. Manual solo si activas override en Opciones.")

# ==========================
# Analizar
# ==========================
for g in live_games:
    # Live line desde Odds API
    odds_game = find_odds_game(odds_data, g["away"], g["home"]) if odds_data else None
    book = pick_book(odds_game.get("bookmakers")) if odds_game else None
    live_line = extract_total_line(book)

    # Auto-captura inicial (1 vez) + persistencia
    stored_initial = float(st.session_state.initial_totals.get(g["id"], 0.0))
    if stored_initial <= 0 and live_line is not None:
        stored_initial = float(live_line)
        st.session_state.initial_totals[g["id"]] = stored_initial
        save_store(st.session_state.initial_totals)

    # Manual override opcional
    if st.session_state.manual_override:
        init_total = st.number_input(
            f"Total inicial (override) {g['away']} vs {g['home']}",
            min_value=0.0,
            max_value=400.0,
            value=float(stored_initial),
            step=0.5,
            key=f"init_{g['id']}",
        )
        if init_total > 0:
            st.session_state.initial_totals[g["id"]] = float(init_total)
            save_store(st.session_state.initial_totals)
    else:
        init_total = float(stored_initial)

    # Summary para Q1 y minutos
    summary = fetch_json(SUMMARY_URL.format(event_id=g["id"]))
    q1_total = None
    minutes_elapsed = None
    if summary:
        header2 = summary.get("header", {})
        comps = header2.get("competitions", [])
        if comps:
            st2 = comps[0].get("status", {})
            period = st2.get("period")
            clock = st2.get("displayClock")
            minutes_elapsed = parse_minutes_elapsed(period, clock)
        q1_total = get_q1_total(summary)

    # Margin (blowout)
    margin = abs(int(g["home_score"]) - int(g["away_score"]))

    st.subheader(f"{g['away']} vs {g['home']}")

    c1, c2, c3, c4, c5, c6, c7 = st.columns(7)
    c1.metric("Total score", g["total"])
    c2.write(f"**Estado:** {g['status']}")
    c3.write(f"**Q1 total:** {q1_total if q1_total is not None else 'N/A'}")
    c4.write(f"**Minutos:** {round(minutes_elapsed,2) if minutes_elapsed is not None else 'N/A'}")
    c5.write(f"**Inicial:** {init_total if init_total > 0 else 'N/A'}")
    c6.write(f"**Live line:** {live_line if live_line is not None else 'N/A'}")
    c7.write(f"**Margin:** {margin}")

    # ==========================
    # CHECKS
    # ==========================
    live_ok = (
        live_line is not None
        and init_total > 0
        and live_line >= (init_total + LIVE_PLUS)
    )

    # BASE range
    in_base_range = (init_total >= INITIAL_MIN_BASE and init_total <= INITIAL_MAX_BASE)

    # BLOWOUT range (solo blowout)
    in_blowout_range = (init_total >= BLOWOUT_INITIAL_MIN and init_total <= BLOWOUT_INITIAL_MAX)

    # ==========================
    # ALERTA BASE (tu original)
    # ==========================
    meets_base = (
        init_total > 0
        and in_base_range
        and q1_total is not None
        and minutes_elapsed is not None
        and q1_total >= Q1_MIN
        and minutes_elapsed <= MAX_MINUTES_BASE
        and live_ok
    )

    # ==========================
    # ALERTA BLOWOUT (independiente)
    # ==========================
    meets_blowout = (
        init_total > 0
        and in_blowout_range
        and minutes_elapsed is not None
        and minutes_elapsed >= BLOWOUT_MINUTES_MIN
        and (BLOWOUT_MARGIN_MIN <= margin <= BLOWOUT_MARGIN_MAX)
        and live_ok
    )

    # Status visual
    st.write(f"**Check live ≥ inicial + {LIVE_PLUS}:** {'✅' if live_ok else '❌'}")
    st.write(f"**Base rango (202–219):** {'✅' if (init_total > 0 and in_base_range) else '❌'}")
    st.write(f"**Blowout rango (202–231):** {'✅' if (init_total > 0 and in_blowout_range) else '❌'}")
    st.write(f"**Blowout tiempo (≥{BLOWOUT_MINUTES_MIN}):** {'✅' if (minutes_elapsed is not None and minutes_elapsed >= BLOWOUT_MINUTES_MIN) else '❌'}")
    st.write(f"**Blowout margin (15–30):** {'✅' if (BLOWOUT_MARGIN_MIN <= margin <= BLOWOUT_MARGIN_MAX) else '❌'}")

    # ==========================
    # DISPAROS (pueden disparar ambos)
    # ==========================
    if meets_base:
        st.error("🔥 ALERTA UNDER (BASE) 🔥  Q1≥60, Min≤16, Inicial 202–219, y Live≥Inicial+6")

    if meets_blowout:
        st.error("💥 ALERTA UNDER (BLOWOUT) 💥  Min≥30, Margin 15–30, Inicial 202–231, y Live≥Inicial+6")

    # MISMA alarma: suena 1 vez por juego si cualquiera dispara
    if (meets_base or meets_blowout) and (g["id"] not in st.session_state.sound_played_under):
        play_sound(SOUND_UNDER_URL)
        st.session_state.sound_played_under.add(g["id"])

    if not meets_base and not meets_blowout:
        st.info("Sin alerta UNDER (aún).")

    st.divider()
