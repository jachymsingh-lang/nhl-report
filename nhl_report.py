#!/usr/bin/env python3
"""NHL Agent: e-mail o Češích a Slovácích v NHL (odesílání přes Resend)."""
import datetime as dt
import html as _html
import json
import os
import re
import sys
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from zoneinfo import ZoneInfo

import requests

PRAGUE = ZoneInfo("Europe/Prague")
SCORE_URL = "https://api-web.nhle.com/v1/score/"
RIGHT_RAIL_URL = "https://api-web.nhle.com/v1/gamecenter/{}/right-rail"
BOXSCORE_URL = "https://api-web.nhle.com/v1/gamecenter/{}/boxscore"
ROSTER_URL = "https://api-web.nhle.com/v1/roster/{}/current"
STATS_URL = "https://api.nhle.com/stats/rest/en"
NAT_CODES = ("CZE", "SVK")
NAT = '("CZE","SVK")'
YOUNG_MAX_AGE = 21  # do tohoto věku (včetně) jde hráč do sekce "Mladí hráči a nováčci"
SEND_HOUR, SEND_MINUTE = 6, 30  # kdy má e-mail dorazit (pražský čas)
WAIT_MARGIN_MIN = 4     # skript přestane čekat na data tolik minut před časem doručení
POLL_SECONDS = 60       # jak často se ptá NHL, jestli už jsou zápasy dohrané a statistiky venku
STATS_GRACE_MIN = 8     # po dohrání všech zápasů tolik minut čeká na statistiky, pak pošle, co má
LATE_CUTOFF = (6, 50)   # automatické spuštění po tomto čase už nic neposílá (report by přišel pozdě)
LATE_GAME_MIN = 150     # odhad délky zápasu v minutách (pro sekci pozdních zápasů z minulé noci)
LIVE_STATES = ("LIVE", "CRIT")
LANDING_URL = "https://api-web.nhle.com/v1/player/{}/landing"
PROSPECTS_URL = "https://api-web.nhle.com/v1/prospects/{}"
STATE_PATH = os.environ.get("STATE_PATH", "state/nhl_state.json")  # stav mezi běhy (soupisky, přesuny, AHL seznam)
MOVES_KEEP_DAYS = 7     # jak dlouho si pamatujeme přesun NHL/AHL (štítek u jména)
MOVES_SHOW_DAYS = 3     # jak dlouho je přesun vidět v samostatné sekci e-mailu
MOVES_SANITY_MAX = 8    # víc změn najednou bereme jako chybu API a nehlásíme je
PROSPECTS_REFRESH_DAYS = 7
GAMELOG_URL = "https://api-web.nhle.com/v1/player/{}/game-log/{}/2"

CZ = {
    'Martin Necas': 'Martin Nečas', 'David Pastrnak': 'David Pastrňák', 'Lukas Dostal': 'Lukáš Dostál',
    'Ondrej Palat': 'Ondřej Palát', 'Tomas Hertl': 'Tomáš Hertl', 'Jiri Kulich': 'Jiří Kulich',
    'David Jiricek': 'David Jiříček', 'Adam Jiricek': 'Adam Jiříček', 'Dalibor Dvorsky': 'Dalibor Dvorský',
    'Erik Cernak': 'Erik Černák', 'Juraj Slafkovsky': 'Juraj Slafkovský', 'Martin Fehervary': 'Martin Fehérváry',
    'Simon Nemec': 'Šimon Nemec', 'Jakub Dobes': 'Jakub Dobeš', 'Martin Pospisil': 'Martin Pospíšil',
    'Dan Vladar': 'Daniel Vladař', 'Vitek Vanecek': 'Vítek Vaněček',
    'Jakub Vrana': 'Jakub Vrána', 'Tomas Nosek': 'Tomáš Nosek', 'Matej Blumel': 'Matěj Blümel',
    'Lukas Sedlak': 'Lukáš Sedlák', 'Matej Stransky': 'Matěj Stránský', 'Adam Sykora': 'Adam Sýkora',
    'Libor Hajek': 'Libor Hájek', 'Radim Simek': 'Radim Šimek', 'Tomas Tatar': 'Tomáš Tatar',
    'Michal Kempny': 'Michal Kempný', 'Filip Mesar': 'Filip Mešár', 'Adam Ruzicka': 'Adam Růžička',
    'Eduard Sale': 'Eduard Šalé', 'Matyas Sapovaliv': 'Matyáš Šapovaliv', 'Vojtech Port': 'Vojtěch Port',
    'David Spacek': 'David Špaček', 'Jaroslav Chmelar': 'Jaroslav Chmelař', 'Petr Mrazek': 'Petr Mrázek',
    'Jiri Patera': 'Jiří Patera', 'Stanislav Skorvanek': 'Stanislav Škorvánek', 'David Kampf': 'David Kämpf',
    'Ondrej Kase': 'Ondřej Kaše', 'Roman Cervenka': 'Roman Červenka', 'Marko Dano': 'Marko Daňo',
}
FLAG = {"SVK": "🇸🇰", "CZE": "🇨🇿"}

TEAMS = {
    "ANA": "Anaheim Ducks", "BOS": "Boston Bruins", "BUF": "Buffalo Sabres", "CGY": "Calgary Flames",
    "CAR": "Carolina Hurricanes", "CHI": "Chicago Blackhawks", "COL": "Colorado Avalanche",
    "CBJ": "Columbus Blue Jackets", "DAL": "Dallas Stars", "DET": "Detroit Red Wings",
    "EDM": "Edmonton Oilers", "FLA": "Florida Panthers", "LAK": "Los Angeles Kings",
    "MIN": "Minnesota Wild", "MTL": "Montréal Canadiens", "NSH": "Nashville Predators",
    "NJD": "New Jersey Devils", "NYI": "New York Islanders", "NYR": "New York Rangers",
    "OTT": "Ottawa Senators", "PHI": "Philadelphia Flyers", "PIT": "Pittsburgh Penguins",
    "SJS": "San Jose Sharks", "SEA": "Seattle Kraken", "STL": "St. Louis Blues",
    "TBL": "Tampa Bay Lightning", "TOR": "Toronto Maple Leafs", "UTA": "Utah Mammoth",
    "VAN": "Vancouver Canucks", "VGK": "Vegas Golden Knights", "WSH": "Washington Capitals",
    "WPG": "Winnipeg Jets",
}


def tn(abbr):
    return TEAMS.get(abbr, abbr)


def nm(n):
    return CZ.get(n, n)


def norm(s):
    """Jméno bez diakritiky a malými písmeny (pro porovnávání jmen z různých API)."""
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower().strip()


def get_json(url, params=None):
    r = requests.get(url, params=params, timeout=30, headers={"User-Agent": "nhl-agent"})
    if (r.status_code == 400 and params and url.startswith(STATS_URL)
            and "gameTypeId" not in str(params.get("cayenneExp", ""))):
        print(f"[WARN] NHL stats API vrátilo 400 ({r.text[:120]}), zkouším dotaz s gameTypeId=2.", file=sys.stderr)
        p = {**params, "cayenneExp": "gameTypeId=2 and " + params["cayenneExp"]}
        r = requests.get(url, params=p, timeout=30, headers={"User-Agent": "nhl-agent"})
    r.raise_for_status()
    return r.json()


def season_range(sid):
    """Filtr sezóny v novém tvaru, který NHL stats API přijímá."""
    return f"seasonId<={sid} and seasonId>={sid}"


def stats_get_cz_sk(url, base_params, exp_without_nat):
    """Dotáže se NHL stats API zvlášť pro CZE a SVK (obchází 400 Unsupported request (OPERATOR) na 'in')."""
    out = []
    for nat in NAT_CODES:
        exp = f'{exp_without_nat} and nationalityCode="{nat}"'
        data = get_json(url, {**base_params, "cayenneExp": exp}).get("data", [])
        out.extend(data)
    return out


_ROSTER_CACHE = {}


def roster_bios_fallback():
    """Fallback pro soupisky Čechů a Slováků z api-web.nhle.com/v1/roster/{TEAM}/current (bez stats/rest)."""
    rs, rg = [], []
    failed = 0
    for abbr in TEAMS:
        try:
            data = get_json(ROSTER_URL.format(abbr))
        except Exception as exc:
            print(f"[WARN] Soupiska {abbr} selhala: {exc}", file=sys.stderr)
            failed += 1
            continue
        for grp in ("forwards", "defensemen"):
            for pl in data.get(grp) or []:
                bc = pl.get("birthCountry")
                if bc not in NAT_CODES:
                    continue
                fn = ((pl.get("firstName") or {}).get("default") or "").strip()
                ln = ((pl.get("lastName") or {}).get("default") or "").strip()
                full = f"{fn} {ln}".strip()
                rs.append({
                    "playerId": pl.get("id"),
                    "skaterFullName": full,
                    "nationalityCode": bc,
                    "currentTeamAbbrev": abbr,
                    "positionCode": pl.get("positionCode"),
                    "birthDate": pl.get("birthDate"),
                    "firstSeasonForGameType": None,
                })
        for pl in data.get("goalies") or []:
            bc = pl.get("birthCountry")
            if bc not in NAT_CODES:
                continue
            fn = ((pl.get("firstName") or {}).get("default") or "").strip()
            ln = ((pl.get("lastName") or {}).get("default") or "").strip()
            full = f"{fn} {ln}".strip()
            rg.append({
                "playerId": pl.get("id"),
                "goalieFullName": full,
                "nationalityCode": bc,
                "currentTeamAbbrev": abbr,
                "positionCode": "G",
                "birthDate": pl.get("birthDate"),
                "firstSeasonForGameType": None,
            })
    _ROSTER_CACHE.update(data=(rs, rg), failed=failed)
    return rs, rg


def get_all_cz_sk(url, params, exp_without_nat, page=100, max_pages=80):
    """Stáhne všechny stránky výsledků zvlášť pro CZE a SVK (bez duplicit)."""
    seen, out = set(), []
    for nat in NAT_CODES:
        exp = f'{exp_without_nat} and nationalityCode="{nat}"'
        start = 0
        for _ in range(max_pages):
            data = get_json(url, {**params, "cayenneExp": exp, "start": start, "limit": page}).get("data", [])
            new = 0
            for r in data:
                key = (r.get("playerId"), r.get("gameId"))
                if key in seen:
                    continue
                seen.add(key)
                out.append(r)
                new += 1
            if len(data) < page or new == 0:
                break
            start += page
    return out


def toi(sec):
    s = round(float(sec or 0))
    return f"{s // 60}:{s % 60:02d}"


def toi_to_sec(s):
    """'12:34' -> 754 sekund (boxscore uvádí čas jako text)."""
    try:
        m, sec = str(s).split(":")
        return int(m) * 60 + int(sec)
    except (ValueError, AttributeError):
        return 0


def pm(v):
    v = v or 0
    return f"+{v}" if v > 0 else str(v)


def cz_date(iso):
    y, m, d = iso.split("-")
    return f"{int(d)}. {int(m)}. {y}"


def season_id(game_date):
    d = dt.date.fromisoformat(game_date)
    y = d.year if d.month >= 9 else d.year - 1
    return f"{y}{y + 1}"


def num(x):
    try:
        return int(x)
    except (TypeError, ValueError):
        return None


def gol(n):
    return "gól" if n == 1 else ("góly" if 2 <= n <= 4 else "gólů")


def bod(n):
    return "bod" if n == 1 else ("body" if 2 <= n <= 4 else "bodů")


def hrac(n):
    return "hráč" if n == 1 else ("hráči" if 2 <= n <= 4 else "hráčů")


# ----------------------------- PUCK RATING -----------------------------
# Vlastní odhad 1-10 ze statistik. NHL oficiální rating nemá.


def fmt_rating(x):
    return "–" if x is None else f"{x:.1f}".replace(".", ",")


def skater_rating(p, rt):
    """Rating hráče v poli. p = řádek ze skater/summary, rt = řádek ze skater/realtime (hity, bloky, ...)."""
    rt = rt or {}
    g = p.get("goals") or 0
    a = p.get("assists") or 0
    plus_minus = p.get("plusMinus") or 0
    shots = p.get("shots") or 0
    pim = p.get("penaltyMinutes") or 0
    hits = rt.get("hits") or 0
    blocks = rt.get("blockedShots") or 0
    takeaways = rt.get("takeaways") or 0
    giveaways = rt.get("giveaways") or 0
    minutes = float(p.get("timeOnIcePerGame") or 0) / 60
    typical = 22.0 if p.get("positionCode") == "D" else 17.0
    toi_bonus = max(-0.4, min(0.4, (minutes - typical) * 0.05))
    val = (6.0 + 1.2 * g + 0.8 * a + 0.3 * plus_minus + 0.1 * shots + 0.05 * hits + 0.15 * blocks
           + 0.15 * takeaways - 0.15 * giveaways - 0.1 * pim + toi_bonus)
    return round(max(1.0, min(10.0, val)), 1)


def goalie_rating(p):
    """Rating brankáře: úspěšnost zákroků (neutrální kolem 90,5 %), výhra, čisté konto, inkasované góly."""
    sa = p.get("shotsAgainst") or 0
    if sa == 0:
        return None
    saves = p.get("saves") or 0
    ga = p.get("goalsAgainst")
    if ga is None:
        ga = sa - saves
    sv = saves / sa
    weight = min(1.0, sa / 25)  # málo střel = menší vypovídací hodnota
    val = 6.0 + (sv - 0.905) * 30 * weight
    if p.get("wins"):
        val += 0.4
    if ga == 0:
        val += 0.8
    elif ga > 3:
        val -= 0.2 * (ga - 3)
    return round(max(1.0, min(10.0, val)), 1)


def faceoff_str(pos, fo):
    """Úspěšnost na buli, např. '36 % (4/11)'."""
    if not fo:
        return "–"
    total = fo.get("totalFaceoffs") or 0
    if not total:
        return "–"
    if pos not in (None, "C") and total < 5:
        return "–"
    pct = fo.get("faceoffWinPct")
    won = fo.get("totalFaceoffWins")
    if won is None:
        won = fo.get("faceoffsWon")
    if pct is None and won is not None:
        pct = won / total
    if pct is None:
        return "–"
    pct = pct / 100 if pct > 1 else pct
    if won is None:
        won = round(pct * total)
    return f"{round(pct * 100)} % ({won}/{total})"


def lookup(m, p):
    pid, gid = p.get("playerId"), p.get("gameId")
    hit = m.get((pid, gid)) or m.get((pid, None))
    if hit is not None:
        return hit
    for (k_pid, _), v in m.items():
        if k_pid == pid:
            return v
    return None


def index_rt(rt_rows):
    return {(r.get("playerId"), r.get("gameId")): r for r in rt_rows}


def rating_history(sk_hist, rt_hist, g_hist):
    rtm = index_rt(rt_hist)
    out = {}
    for r in sk_hist:
        key = (r.get("playerId"), r.get("gameId"))
        out.setdefault(r.get("playerId"), []).append((r.get("gameDate") or "", skater_rating(r, rtm.get(key))))
    for r in g_hist:
        v = goalie_rating(r)
        if v is not None:
            out.setdefault(r.get("playerId"), []).append((r.get("gameDate") or "", v))
    for v in out.values():
        v.sort()
    return out


def rating_context(pid, hist_r, game_date, current):
    prev = [v for d, v in hist_r.get(pid, []) if d < game_date]
    if len(prev) < 3 or current is None:
        return None
    avg = sum(prev) / len(prev)
    return {"avg": avg, "delta": current - avg}


# ----------------------------- NAČÍTÁNÍ DAT -----------------------------


def boxscore_day_stats(score, game_date, natmap, fullname):
    """Spolehlivé denní statistiky Čechů a Slováků z gamecenter boxscore (nevyužívá stats/rest API)."""
    skaters, goalies, rt_rows = [], [], []
    games = [g for g in score.get("games", []) if g.get("gameDate") == game_date]
    for g in games:
        if g.get("gameState") not in ("OFF", "FINAL"):
            continue
        gid = g["id"]
        try:
            bx = get_json(BOXSCORE_URL.format(gid))
        except Exception as exc:
            print(f"[WARN] Boxscore {gid} selhal: {exc}", file=sys.stderr)
            continue
        pbs = bx.get("playerByGameStats") or {}
        for side, other in (("awayTeam", "homeTeam"), ("homeTeam", "awayTeam")):
            team = g[side]["abbrev"]
            my_score = g[side].get("score") or 0
            op_score = g[other].get("score") or 0
            is_win = 1 if my_score > op_score else 0
            block = pbs.get(side) or {}
            for grp in ("forwards", "defense"):
                for pl in block.get(grp) or []:
                    pid = pl.get("playerId")
                    if pid not in natmap:
                        continue
                    secs = toi_to_sec(pl.get("toi"))
                    if secs == 0:
                        continue
                    name = fullname.get(pid) or nm(((pl.get("name") or {}).get("default")) or "")
                    skaters.append({
                        "playerId": pid,
                        "gameId": gid,
                        "gameDate": game_date,
                        "teamAbbrev": team,
                        "skaterFullName": name,
                        "positionCode": pl.get("position"),
                        "goals": pl.get("goals") or 0,
                        "assists": pl.get("assists") or 0,
                        "points": pl.get("points") or 0,
                        "plusMinus": pl.get("plusMinus") or 0,
                        "shots": pl.get("sog") or 0,
                        "penaltyMinutes": pl.get("pim") or 0,
                        "powerPlayGoals": pl.get("powerPlayGoals") or 0,
                        "timeOnIcePerGame": secs,
                    })
                    rt_rows.append({
                        "playerId": pid,
                        "gameId": gid,
                        "gameDate": game_date,
                        "hits": pl.get("hits") or 0,
                        "blockedShots": pl.get("blockedShots") or 0,
                        "takeaways": pl.get("takeaways") or 0,
                        "giveaways": pl.get("giveaways") or 0,
                    })
            for pl in block.get("goalies") or []:
                pid = pl.get("playerId")
                if pid not in natmap:
                    continue
                secs = toi_to_sec(pl.get("toi"))
                if secs == 0:
                    continue
                sa = pl.get("shotsAgainst")
                saves = pl.get("saves")
                if (sa is None or saves is None) and pl.get("saveShotsAgainst"):
                    try:
                        s_, a_ = str(pl["saveShotsAgainst"]).split("/")
                        saves, sa = int(s_), int(a_)
                    except ValueError:
                        pass
                sa = sa or 0
                saves = saves or 0
                name = fullname.get(pid) or nm(((pl.get("name") or {}).get("default")) or "")
                goalies.append({
                    "playerId": pid,
                    "gameId": gid,
                    "gameDate": game_date,
                    "teamAbbrev": team,
                    "goalieFullName": name,
                    "shotsAgainst": sa,
                    "saves": saves,
                    "goalsAgainst": pl.get("goalsAgainst"),
                    "wins": is_win if pl.get("decision") == "W" else (is_win if pl.get("starter") else 0),
                    "timeOnIce": secs,
                })
    return skaters, goalies, rt_rows


def season_maps(game_date):
    """Sezónní statistiky Čechů a Slováků (bez operátoru IN)."""
    sid = season_id(game_date)
    base = {"isAggregate": "true", "isGame": "false", "limit": "300"}
    exp_no_nat = f"gameTypeId=2 and {season_range(sid)}"
    ss, sg = {}, {}
    try:
        for p in stats_get_cz_sk(f"{STATS_URL}/skater/summary", base, exp_no_nat):
            pid = p.get("playerId")
            if not pid:
                continue
            g = p.get("goals") or 0
            a = p.get("assists") or 0
            pts = p.get("points")
            if pts is None:
                pts = g + a
            x = ss.setdefault(pid, {"gp": 0, "g": 0, "a": 0, "p": 0})
            x["gp"] = max(x["gp"], p.get("gamesPlayed") or 0) if p.get("seasonId") is None else x["gp"] + (p.get("gamesPlayed") or 0)
            x["g"] = g if p.get("seasonId") is None else x["g"] + g
            x["a"] = a if p.get("seasonId") is None else x["a"] + a
            x["p"] = pts if p.get("seasonId") is None else x["p"] + pts
        for p in stats_get_cz_sk(f"{STATS_URL}/goalie/summary", base, exp_no_nat):
            pid = p.get("playerId")
            if not pid:
                continue
            x = sg.setdefault(pid, {"gp": 0, "w": 0, "saves": 0, "sa": 0})
            x["gp"] += p.get("gamesPlayed") or 0
            x["w"] += p.get("wins") or 0
            x["saves"] += p.get("saves") or 0
            x["sa"] += p.get("shotsAgainst") or 0
    except (requests.RequestException, KeyError, ValueError) as exc:
        print(f"[WARN] Sezónní statistiky se nepodařilo načíst: {exc}", file=sys.stderr)
    return ss, sg


def merge_season_from_history(ss, sg, sk_hist, g_hist):
    """Doplní nebo opraví sezónní součty z historie zápasů po jednotlivých hráčích.

    Dřív se historie použila jen tehdy, když byla mapa sezóny úplně prázdná. Teď se hráč doplní,
    pokud v mapě chybí, nebo pokud má historie víc zápasů než stats/summary (zpožděná data)."""
    filled_sk = filled_g = 0
    agg = {}
    for r in sk_hist or []:
        pid = r.get("playerId")
        if not pid:
            continue
        x = agg.setdefault(pid, {"gp": 0, "g": 0, "a": 0, "p": 0, "ids": set()})
        gid = r.get("gameId")
        if gid is not None:
            if gid in x["ids"]:
                continue
            x["ids"].add(gid)
        g = r.get("goals") or 0
        a = r.get("assists") or 0
        x["gp"] += 1
        x["g"] += g
        x["a"] += a
        x["p"] += (r.get("points") if r.get("points") is not None else g + a)
    for pid, x in agg.items():
        cur = ss.get(pid)
        if not cur or (cur.get("gp") or 0) < x["gp"]:
            ss[pid] = {k: v for k, v in x.items() if k != "ids"}
            filled_sk += 1

    agg_g = {}
    for r in g_hist or []:
        pid = r.get("playerId")
        if not pid:
            continue
        x = agg_g.setdefault(pid, {"gp": 0, "w": 0, "saves": 0, "sa": 0, "ids": set()})
        gid = r.get("gameId")
        if gid is not None:
            if gid in x["ids"]:
                continue
            x["ids"].add(gid)
        x["gp"] += 1
        x["w"] += 1 if (r.get("wins") or r.get("decision") == "W") else 0
        x["saves"] += r.get("saves") or 0
        x["sa"] += r.get("shotsAgainst") or 0
    for pid, x in agg_g.items():
        cur = sg.get(pid)
        if not cur or (cur.get("gp") or 0) < x["gp"]:
            sg[pid] = {k: v for k, v in x.items() if k != "ids"}
            filled_g += 1
    if filled_sk or filled_g:
        print(f"[INFO] Sezóna doplněna z historie zápasů: bruslaři {filled_sk}, brankáři {filled_g}.")
    return filled_sk, filled_g


def _fetch_many(fn, ids, workers=8):
    """Zavolá fn(id) paralelně, chyby jednotlivých hráčů jen zaloguje."""
    out = {}
    ids = list(dict.fromkeys(ids))
    if not ids:
        return out
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(fn, pid): pid for pid in ids}
        for f in as_completed(futs):
            pid = futs[f]
            try:
                out[pid] = f.result()
            except Exception as exc:  # noqa: BLE001 - jeden hráč nesmí shodit celý report
                print(f"[WARN] Načtení hráče {pid} selhalo: {exc}", file=sys.stderr)
                out[pid] = None
    return out


def landing_subseason(pid, sid):
    """Sezónní součty hráče z api-web.nhle.com/v1/player/{id}/landing (nezávislé na stats/rest)."""
    data = get_json(LANDING_URL.format(pid))
    fs = data.get("featuredStats") or {}
    if str(fs.get("season")) != str(sid):
        return None
    return ((fs.get("regularSeason") or {}).get("subSeason")) or None


def _has_sk(s):
    return bool(s) and bool((s.get("gp") or 0) or (s.get("p") or 0))


def _has_g(s):
    return bool(s) and bool(s.get("gp") or 0)


def ensure_season_stats(ss, sg, rs, rg, game_date):
    """Poslední záchrana sezónních čísel: kdo stále chybí, dotáhne se z player/landing."""
    sid = season_id(game_date)
    sk_ids = [p["playerId"] for p in rs if p.get("playerId") and not _has_sk(ss.get(p["playerId"]))]
    g_ids = [p["playerId"] for p in rg if p.get("playerId") and not _has_g(sg.get(p["playerId"]))]
    if not sk_ids and not g_ids:
        return 0
    print(f"[INFO] Sezóna chybí u {len(sk_ids)} bruslařů a {len(g_ids)} brankářů, dotahuji z api-web (player/landing).")
    got = _fetch_many(lambda pid: landing_subseason(pid, sid), sk_ids + g_ids)
    added = 0
    for pid in sk_ids:
        sub = got.get(pid)
        if not sub:
            continue
        gp = num(sub.get("gamesPlayed")) or 0
        g = num(sub.get("goals")) or 0
        a = num(sub.get("assists")) or 0
        pts = num(sub.get("points"))
        pts = g + a if pts is None else pts
        if gp == 0 and pts == 0:
            continue
        ss[pid] = {"gp": gp, "g": g, "a": a, "p": pts}
        added += 1
    for pid in g_ids:
        sub = got.get(pid)
        if not sub:
            continue
        gp = num(sub.get("gamesPlayed")) or 0
        if gp == 0:
            continue
        sv = sub.get("savePctg")
        sg[pid] = {"gp": gp, "w": num(sub.get("wins")) or 0, "saves": 0, "sa": 0,
                   "pct": float(sv) if sv is not None else None}
        added += 1
    print(f"[INFO] Z api-web doplněno {added} hráčů.")
    return added


def gamelog_history(ids, goalie, game_date, meta):
    """Historie zápasů v sezóně z api-web game-log (použije se, když stats/rest historie vrátí prázdno)."""
    sid = season_id(game_date)

    def one(pid):
        data = get_json(GAMELOG_URL.format(pid, sid))
        rows = []
        for g in data.get("gameLog") or []:
            gd = g.get("gameDate")
            if not gd or gd > game_date:
                continue
            base = {"playerId": pid, "gameId": g.get("gameId"), "gameDate": gd, "teamAbbrev": g.get("teamAbbrev")}
            if goalie:
                sa = g.get("shotsAgainst") or 0
                ga = g.get("goalsAgainst") or 0
                base.update({"shotsAgainst": sa, "goalsAgainst": ga, "saves": max(0, sa - ga),
                             "wins": 1 if g.get("decision") == "W" else 0, "decision": g.get("decision")})
            else:
                gl, a = g.get("goals") or 0, g.get("assists") or 0
                base.update({"goals": gl, "assists": a,
                             "points": g.get("points") if g.get("points") is not None else gl + a,
                             "plusMinus": g.get("plusMinus") or 0, "shots": g.get("shots") or 0,
                             "penaltyMinutes": g.get("pim") or 0,
                             "timeOnIcePerGame": toi_to_sec(g.get("toi")),
                             "positionCode": (meta.get(pid) or {}).get("pos")})
            rows.append(base)
        return rows

    out = []
    for rows in _fetch_many(one, ids).values():
        out.extend(rows or [])
    print(f"[INFO] Game-log fallback ({'brankáři' if goalie else 'bruslaři'}): {len(out)} řádků zápasů.")
    return out


def career_map(game_date):
    """Kariérní součty v základní části NHL (bez operátoru IN)."""
    sid = season_id(game_date)
    exp_no_nat = f"gameTypeId=2 and seasonId>=19171918 and seasonId<={sid}"
    out = {}
    try:
        data = stats_get_cz_sk(
            f"{STATS_URL}/skater/summary",
            {"isAggregate": "true", "isGame": "false", "limit": "600"},
            exp_no_nat,
        )
        for p in data:
            x = out.setdefault(p["playerId"], {"gp": 0, "g": 0, "p": 0})
            x["gp"] += p.get("gamesPlayed") or 0
            x["g"] += p.get("goals") or 0
            x["p"] += p.get("points") or 0
    except (requests.RequestException, KeyError, ValueError) as exc:
        print(f"[WARN] Kariérní statistiky se nepodařilo načíst: {exc}", file=sys.stderr)
    return out


def season_str(pid, goalie, ss, sg):
    """Sezónní buňka tabulky. Bruslař: 'B (G+A) · zápasy z', brankář: 'zápasy z · výhry V · úspěšnost %'."""
    if goalie:
        s = sg.get(pid)
        if not s or not (s.get("gp") or 0):
            return "–"
        pct = None
        if s.get("sa"):
            pct = s["saves"] / s["sa"] * 100
        elif s.get("pct"):
            v = float(s["pct"])
            pct = v * 100 if v <= 1 else v
        pct_txt = f" · {pct:.1f}".replace(".", ",") + " %" if pct is not None else ""
        return f"{s['gp']} z · {s.get('w') or 0} V{pct_txt}"
    s = ss.get(pid)
    if not s or not ((s.get("gp") or 0) or (s.get("p") or 0)):
        return "–"
    g = s.get("g") or 0
    a = s.get("a") or 0
    p = s.get("p") if s.get("p") is not None else (g + a)
    gp = s.get("gp") or 0
    return f"{p} B ({g}+{a}) · {gp} z"


def fetch(game_date):
    score = get_json(SCORE_URL + game_date)
    sid = season_id(game_date)
    bbase = {"isAggregate": "false", "isGame": "false", "limit": "200"}
    bio_no_nat = f"gameTypeId=2 and {season_range(sid)}"

    rs, rg = [], []
    try:
        rs = stats_get_cz_sk(f"{STATS_URL}/skater/bios", bbase, bio_no_nat)
        rg = stats_get_cz_sk(f"{STATS_URL}/goalie/bios", bbase, bio_no_nat)
    except (requests.RequestException, ValueError) as exc:
        print(f"[WARN] Soupisky (bios) ze stats API selhaly ({exc}), přepínám na roster fallback.", file=sys.stderr)

    if not rs and not rg:
        print("[INFO] Načítám soupisky CZE/SVK z api-web.nhle.com/v1/roster/...", file=sys.stderr)
        rs, rg = roster_bios_fallback()

    natmap = {p["playerId"]: p.get("nationalityCode") for p in rs + rg}
    fullname = {p["playerId"]: nm(p.get("skaterFullName") or p.get("goalieFullName") or "") for p in rs + rg}

    ss, sg = season_maps(game_date)

    # Denní statistiky: primárně boxscore fallback (spolehlivý i při blokovaném GAME_DATE)
    day_no_nat = f'gameTypeId=2 and gameDate>="{game_date}" and gameDate<="{game_date}" and {season_range(sid)}'
    base = {"isAggregate": "false", "isGame": "true", "limit": "100"}
    used_boxscore_fallback = False
    try:
        skaters = stats_get_cz_sk(f"{STATS_URL}/skater/summary", base, day_no_nat)
        goalies = stats_get_cz_sk(f"{STATS_URL}/goalie/summary", base, day_no_nat)
    except (requests.RequestException, ValueError) as exc:
        print(f"[WARN] Denní stats API (summary) selhalo ({exc}), přepínám na boxscore.", file=sys.stderr)
        skaters, goalies, rt = boxscore_day_stats(score, game_date, natmap, fullname)
        used_boxscore_fallback = True

    if not used_boxscore_fallback:
        try:
            rt = stats_get_cz_sk(f"{STATS_URL}/skater/realtime", base, day_no_nat)
        except (requests.RequestException, ValueError) as exc:
            print(f"[WARN] Hity a další statistiky se nepodařilo načíst: {exc}", file=sys.stderr)
            rt = []

    try:
        fo = stats_get_cz_sk(f"{STATS_URL}/skater/faceoffpercentages", base, day_no_nat)
    except (requests.RequestException, ValueError) as exc:
        print(f"[WARN] Buly ze stats API se nepodařilo načíst ({exc}), použije se boxscore.", file=sys.stderr)
        fo = []

    return score, skaters, goalies, rs, rg, ss, sg, rt, fo


def fetch_history(game_date, report="skater/summary"):
    """Všechny zápasy českých a slovenských hráčů v základní části do daného dne (bez operátoru IN)."""
    y = int(season_id(game_date)[:4])
    exp_no_nat = f'gameDate>="{y}-09-01" and gameDate<="{game_date}" and gameTypeId=2 and {season_range(season_id(game_date))}'
    try:
        return get_all_cz_sk(f"{STATS_URL}/{report}", {"isAggregate": "false", "isGame": "true"}, exp_no_nat)
    except (requests.RequestException, ValueError) as exc:
        print(f"[WARN] Historie ({report}) se nepodařilo načíst: {exc}", file=sys.stderr)
        return []


def scratch_names(games):
    names = set()
    for g in games:
        if g.get("gameState") not in ("OFF", "FINAL"):
            continue
        try:
            gi = get_json(RIGHT_RAIL_URL.format(g["id"])).get("gameInfo") or {}
        except (requests.RequestException, ValueError, KeyError):
            continue
        for side in ("awayTeam", "homeTeam"):
            for s in (gi.get(side) or {}).get("scratches") or []:
                fn = ((s.get("firstName") or {}).get("default") or "").strip()
                ln = ((s.get("lastName") or {}).get("default") or "").strip()
                if fn or ln:
                    names.add(norm(f"{fn} {ln}"))
    return names


def build(game_date, score, skaters, goalies, rs, rg, ss, sg, rtm, fom):
    nat = {}
    for p in rs + rg:
        nat[p["playerId"]] = {"code": p.get("nationalityCode"), "team": p.get("currentTeamAbbrev")}
    pos_of = {p["playerId"]: p.get("positionCode") for p in rs}

    games = [g for g in score.get("games", []) if g.get("gameDate") == game_date]
    by_id, cards = {}, []
    for g in games:
        by_id[g["id"]] = g
        t = dt.datetime.fromisoformat(g["startTimeUTC"].replace("Z", "+00:00")).astimezone(PRAGUE).strftime("%H:%M")
        lpt = (g.get("gameOutcome") or {}).get("lastPeriodType")
        ext = "po prodloužení" if lpt == "OT" else ("po nájezdech" if lpt == "SO" else "")
        done = g.get("gameState") in ("OFF", "FINAL")
        running = g.get("gameState") in LIVE_STATES
        counts = {}
        for x in g.get("goals", []):
            n = (x.get("name") or {}).get("default", "")
            counts[n] = counts.get(n, 0) + 1
        scorers = " · ".join(n + (f" ×{c}" if c > 1 else "") for n, c in counts.items())
        a, h = g["awayTeam"], g["homeTeam"]
        if done:
            status = "Dohráno" + (f" {ext}" if ext else "")
        elif running:
            status = "Ještě běží (průběžný stav)"
        else:
            status = "Neodehráno"
        cards.append({
            "status": status,
            "time": t, "away": a["abbrev"], "home": h["abbrev"],
            "as": a.get("score", "-"), "hs": h.get("score", "-"),
            "scorers": scorers or "bez gólů", "done": done, "ext": ext,
        })

    def result_for(gid, team):
        g = by_id.get(gid)
        if not g:
            return "", "", None, None
        home = g["homeTeam"]["abbrev"] == team
        my = g["homeTeam"]["score"] if home else g["awayTeam"]["score"]
        op = g["awayTeam"]["score"] if home else g["homeTeam"]["score"]
        lpt = (g.get("gameOutcome") or {}).get("lastPeriodType")
        suf = " pp" if lpt == "OT" else (" sn" if lpt == "SO" else "")
        opp = g["awayTeam"]["abbrev"] if home else g["homeTeam"]["abbrev"]
        return opp, f"{my}:{op}{suf}", (my or 0) > (op or 0), home

    rows = []
    for p in skaters:
        opp, res, win, home = result_for(p.get("gameId"), p.get("teamAbbrev"))
        code = (nat.get(p["playerId"]) or {}).get("code") or "CZE"
        rtr = lookup(rtm, p)
        fof = lookup(fom, p)
        pos = p.get("positionCode") or pos_of.get(p["playerId"])
        if pos and not p.get("positionCode"):
            p["positionCode"] = pos
        rows.append({
            "name": nm(p["skaterFullName"]), "nat": code, "goalie": False,
            "team": p["teamAbbrev"], "opp": opp, "res": res, "win": win,
            "g": p["goals"], "a": p["assists"], "b": p["points"], "pm": pm(p.get("plusMinus")),
            "shots": str(p.get("shots", 0)),
            "hits": str(rtr.get("hits") or 0) if rtr else "–",
            "faceoffs": faceoff_str(pos, fof), "pos": pos,
            "toi": toi(p.get("timeOnIcePerGame")),
            "rating": skater_rating(p, rtr),
            "season": season_str(p["playerId"], False, ss, sg),
            "adv": {
                "ppg": p.get("powerPlayGoals", p.get("ppGoals")),
                "blk": rtr.get("blockedShots") if rtr else None,
                "tk": rtr.get("takeaways") if rtr else None,
                "gv": rtr.get("giveaways") if rtr else None,
            },
            "p": p,
        })
    for p in goalies:
        opp, res, win, home = result_for(p.get("gameId"), p.get("teamAbbrev"))
        code = (nat.get(p["playerId"]) or {}).get("code") or "CZE"
        sa = p.get("shotsAgainst") or 0
        pct = f"{p['saves'] / sa * 100:.1f}".replace(".", ",") if sa else "–"
        rows.append({
            "name": nm(p["goalieFullName"]), "nat": code, "goalie": True,
            "team": p["teamAbbrev"], "opp": opp, "res": res, "win": win,
            "g": "–", "a": "–", "b": "–", "pm": "–",
            "shots": f"{p['saves']}/{sa} zák. ({pct} %)", "hits": "–", "faceoffs": "–", "pos": "G", "toi": toi(p.get("timeOnIce")),
            "rating": goalie_rating(p),
            "season": season_str(p["playerId"], True, ss, sg),
            "p": p, "pct": pct,
        })
    sort_rows(rows)

    played = {p["playerId"] for p in skaters} | {p["playerId"] for p in goalies}
    teams_played = set()
    for g in games:
        if g.get("gameState") in ("OFF", "FINAL"):
            teams_played.add(g["awayTeam"]["abbrev"])
            teams_played.add(g["homeTeam"]["abbrev"])
    absent = {}
    for p in rs + rg:
        team = p.get("currentTeamAbbrev")
        if p["playerId"] in played or not team or team not in teams_played:
            continue
        raw = p.get("skaterFullName") or p.get("goalieFullName") or ""
        absent[p["playerId"]] = {
            "name": nm(raw), "raw": raw, "team": team,
            "nat": p.get("nationalityCode") or "", "goalie": "goalieFullName" in p, "scratch": False,
        }
    not_played = sorted(absent.values(), key=lambda x: (x["team"], x["name"].lower()))
    return games, cards, rows, not_played


def sort_rows(rows):
    rows.sort(key=lambda r: (r["goalie"], -(r["rating"] if r["rating"] is not None else 0)))


# ----------------------------- A) ROZEHRANÉ ZÁPASY (průběžný stav) -----------------------------


def live_rows(games, natmap, fullname, ss, sg):
    out = []
    for g in games:
        if g.get("gameState") not in LIVE_STATES:
            continue
        try:
            bx = get_json(BOXSCORE_URL.format(g["id"]))
        except (requests.RequestException, ValueError, KeyError) as exc:
            print(f"[WARN] Živý boxscore zápasu {g.get('id')} se nepodařilo načíst: {exc}", file=sys.stderr)
            continue
        pbs = bx.get("playerByGameStats") or {}
        for side, other in (("awayTeam", "homeTeam"), ("homeTeam", "awayTeam")):
            team = g[side]["abbrev"]
            opp = g[other]["abbrev"]
            my = g[side].get("score")
            op = g[other].get("score")
            res = f"{my if my is not None else 0}:{op if op is not None else 0} (živě)"
            block = pbs.get(side) or {}

            for grp in ("forwards", "defense"):
                for pl in block.get(grp) or []:
                    pid = pl.get("playerId")
                    if pid not in natmap:
                        continue
                    secs = toi_to_sec(pl.get("toi"))
                    if secs == 0:
                        continue
                    pos = pl.get("position")
                    name = fullname.get(pid) or nm(((pl.get("name") or {}).get("default")) or "")
                    p = {
                        "playerId": pid, "gameId": g["id"], "teamAbbrev": team,
                        "goals": pl.get("goals") or 0, "assists": pl.get("assists") or 0,
                        "points": pl.get("points") or 0, "plusMinus": pl.get("plusMinus") or 0,
                        "shots": pl.get("sog") or 0, "penaltyMinutes": pl.get("pim") or 0,
                        "timeOnIcePerGame": secs, "positionCode": pos,
                    }
                    rtr = {
                        "hits": pl.get("hits") or 0, "blockedShots": pl.get("blockedShots") or 0,
                        "takeaways": pl.get("takeaways") or 0, "giveaways": pl.get("giveaways") or 0,
                    }
                    pct = pl.get("faceoffWinningPctg")
                    fo = "–"
                    if pos == "C" and pct:
                        fo = f"{round(pct * 100 if pct <= 1 else pct)} %"
                    out.append({
                        "name": name, "nat": natmap.get(pid) or "CZE", "goalie": False,
                        "team": team, "opp": opp, "res": res, "win": None,
                        "g": p["goals"], "a": p["assists"], "b": p["points"], "pm": pm(p["plusMinus"]),
                        "shots": str(p["shots"]), "hits": str(rtr["hits"]),
                        "faceoffs": fo, "pos": pos, "toi": toi(secs),
                        "rating": skater_rating(p, rtr),
                        "season": season_str(pid, False, ss, sg),
                        "p": p, "live": True,
                    })

            for pl in block.get("goalies") or []:
                pid = pl.get("playerId")
                if pid not in natmap:
                    continue
                secs = toi_to_sec(pl.get("toi"))
                if secs == 0:
                    continue
                sa = pl.get("shotsAgainst")
                saves = pl.get("saves")
                if (sa is None or saves is None) and pl.get("saveShotsAgainst"):
                    try:
                        s_, a_ = str(pl["saveShotsAgainst"]).split("/")
                        saves, sa = int(s_), int(a_)
                    except ValueError:
                        pass
                sa = sa or 0
                saves = saves or 0
                ga = pl.get("goalsAgainst")
                name = fullname.get(pid) or nm(((pl.get("name") or {}).get("default")) or "")
                p = {"playerId": pid, "gameId": g["id"], "teamAbbrev": team, "shotsAgainst": sa,
                     "saves": saves, "goalsAgainst": ga, "wins": 0, "timeOnIce": secs}
                pct = f"{saves / sa * 100:.1f}".replace(".", ",") if sa else "–"
                out.append({
                    "name": name, "nat": natmap.get(pid) or "CZE", "goalie": True,
                    "team": team, "opp": opp, "res": res, "win": None,
                    "g": "–", "a": "–", "b": "–", "pm": "–",
                    "shots": f"{saves}/{sa} zák. ({pct} %)", "hits": "–", "faceoffs": "–", "pos": "G",
                    "toi": toi(secs), "rating": goalie_rating(p),
                    "season": season_str(pid, True, ss, sg),
                    "p": p, "pct": pct, "live": True,
                })
    return out


# ----------------------------- B) POZDNÍ ZÁPASY Z MINULÉ NOCI (konečná čísla) -----------------------------


def result_of(g, team):
    home = g["homeTeam"]["abbrev"] == team
    my = g["homeTeam"].get("score") if home else g["awayTeam"].get("score")
    op = g["awayTeam"].get("score") if home else g["homeTeam"].get("score")
    lpt = (g.get("gameOutcome") or {}).get("lastPeriodType")
    suf = " pp" if lpt == "OT" else (" sn" if lpt == "SO" else "")
    opp = g["awayTeam"]["abbrev"] if home else g["homeTeam"]["abbrev"]
    return opp, f"{my}:{op}{suf}", (my or 0) > (op or 0)


def late_games_report(prev_date, natmap, fullname=None):
    fullname = fullname or {}
    try:
        score = get_json(SCORE_URL + prev_date)
    except (requests.RequestException, ValueError) as exc:
        print(f"[WARN] Pozdní zápasy z minulé noci se nepodařilo načíst: {exc}", file=sys.stderr)
        return []
    cutoff = dt.datetime.combine(dt.date.fromisoformat(prev_date) + dt.timedelta(days=1),
                                 dt.time(SEND_HOUR, SEND_MINUTE), tzinfo=PRAGUE) - dt.timedelta(minutes=WAIT_MARGIN_MIN)
    late = {}
    for g in score.get("games", []):
        if g.get("gameDate") != prev_date or g.get("gameState") not in ("OFF", "FINAL"):
            continue
        try:
            start = dt.datetime.fromisoformat(g["startTimeUTC"].replace("Z", "+00:00")).astimezone(PRAGUE)
        except (KeyError, ValueError):
            continue
        if start + dt.timedelta(minutes=LATE_GAME_MIN) > cutoff:
            late[g["id"]] = g
    if not late:
        return []

    sk, gl, rt_rows = boxscore_day_stats(score, prev_date, natmap, fullname)
    rtm = index_rt(rt_rows)

    rows = []
    for p in sk:
        g = late.get(p.get("gameId"))
        if not g:
            continue
        opp, res, win = result_of(g, p.get("teamAbbrev"))
        rows.append({
            "name": nm(p["skaterFullName"]), "nat": natmap.get(p["playerId"]) or "CZE", "goalie": False,
            "team": p["teamAbbrev"], "opp": opp, "res": res, "win": win,
            "g": p.get("goals") or 0, "a": p.get("assists") or 0, "b": p.get("points") or 0,
            "pm": pm(p.get("plusMinus")), "shots": str(p.get("shots") or 0),
            "toi": toi(p.get("timeOnIcePerGame")),
            "rating": skater_rating(p, rtm.get((p.get("playerId"), p.get("gameId")))),
        })
    for p in gl:
        g = late.get(p.get("gameId"))
        if not g:
            continue
        opp, res, win = result_of(g, p.get("teamAbbrev"))
        sa = p.get("shotsAgainst") or 0
        saves = p.get("saves") or 0
        pct = f"{saves / sa * 100:.1f}".replace(".", ",") if sa else "–"
        rows.append({
            "name": nm(p["goalieFullName"]), "nat": natmap.get(p["playerId"]) or "CZE", "goalie": True,
            "team": p["teamAbbrev"], "opp": opp, "res": res, "win": win,
            "g": "–", "a": "–", "b": "–", "pm": "–",
            "shots": f"{saves}/{sa} zák. ({pct} %)", "toi": toi(p.get("timeOnIce")),
            "rating": goalie_rating(p),
        })
    sort_rows(rows)
    return rows


def faceoffs_from_boxscore(rows):
    need = {}
    for r in rows:
        if r["goalie"] or r["faceoffs"] != "–" or r.get("pos") != "C":
            continue
        need.setdefault(r["p"].get("gameId"), []).append(r)
    for gid, rws in need.items():
        try:
            bx = get_json(BOXSCORE_URL.format(gid))
        except (requests.RequestException, ValueError):
            continue
        pcts = {}
        for side in ("awayTeam", "homeTeam"):
            for pl in ((bx.get("playerByGameStats") or {}).get(side) or {}).get("forwards") or []:
                pcts[pl.get("playerId")] = pl.get("faceoffWinningPctg")
        for r in rws:
            pct = pcts.get(r["p"].get("playerId"))
            if pct:
                r["faceoffs"] = f"{round(pct * 100 if pct <= 1 else pct)} %"


def young_players(rows, bios, game_date, sid):
    bio = {p["playerId"]: p for p in bios}
    gd = dt.date.fromisoformat(game_date)
    out = []
    for r in rows:
        b = bio.get(r["p"].get("playerId")) or {}
        age = None
        bd = b.get("birthDate")
        if bd:
            try:
                d0 = dt.date.fromisoformat(str(bd)[:10])
                age = gd.year - d0.year - ((gd.month, gd.day) < (d0.month, d0.day))
            except ValueError:
                age = None
        rookie = str(b.get("firstSeasonForGameType") or "") == sid
        if rookie or (age is not None and age <= YOUNG_MAX_AGE):
            out.append(dict(r, age=age, rookie=rookie))
    return out


def upcoming_players(next_date, rs, rg, today):
    try:
        score = get_json(SCORE_URL + next_date)
    except requests.RequestException as exc:
        print(f"[WARN] Dnešní program se nepodařilo načíst: {exc}", file=sys.stderr)
        return []

    by_team = {}
    for p in rs + rg:
        team = p.get("currentTeamAbbrev")
        if not team:
            continue
        by_team.setdefault(team, []).append({
            "name": nm(p.get("skaterFullName") or p.get("goalieFullName")),
            "nat": p.get("nationalityCode") or "",
            "team": team,
            "goalie": "goalieFullName" in p,
            "pid": p.get("playerId"),
        })

    out = []
    for g in sorted(score.get("games", []), key=lambda x: x.get("startTimeUTC", "")):
        if g.get("gameDate") != next_date:
            continue
        a, h = g["awayTeam"]["abbrev"], g["homeTeam"]["abbrev"]
        players = by_team.get(a, []) + by_team.get(h, [])
        if not players:
            continue
        start = dt.datetime.fromisoformat(g["startTimeUTC"].replace("Z", "+00:00")).astimezone(PRAGUE)
        out.append({
            "away": a, "home": h,
            "time": start.strftime("%H:%M"),
            "night": start.date() > today,
            "players": sorted(players, key=lambda x: (x["team"], x["name"])),
        })
    return out


# ----------------------------- ŽEBŘÍČEK, SÉRIE, MILNÍKY, TÝDEN -----------------------------


def group_history(hist):
    by_player = {}
    for r in hist:
        by_player.setdefault(r.get("playerId"), []).append(r)
    for games in by_player.values():
        games.sort(key=lambda g: (g.get("gameDate") or "", g.get("gameId") or 0))
    return by_player


def ranking(stats, names):
    order = sorted(stats, key=lambda k: (-stats[k][0], -stats[k][1], names.get(k, "")))
    return {pid: i + 1 for i, pid in enumerate(order)}


def leaderboard(ss, info, last_night, top=5):
    names = {pid: v["name"] for pid, v in info.items()}
    now_stats = {pid: (s["p"], s["g"]) for pid, s in ss.items() if pid in info}
    if not now_stats:
        return []
    prev_stats = {}
    for pid, (p, g) in now_stats.items():
        lp, lg = last_night.get(pid, (0, 0))
        prev_stats[pid] = (p - lp, g - lg)
    rn, rp = ranking(now_stats, names), ranking(prev_stats, names)
    out = []
    for pid in sorted(rn, key=rn.get)[:top]:
        s = ss[pid]
        out.append({
            "rank": rn[pid], "name": info[pid]["name"], "team": info[pid]["team"], "nat": info[pid]["nat"],
            "p": s["p"], "g": s["g"], "a": s["a"], "gp": s["gp"],
            "delta": rp[pid] - rn[pid], "last": last_night.get(pid, (0, 0))[0],
        })
    return out


def top_goalscorers(ss, info, top=3):
    names = {pid: v["name"] for pid, v in info.items()}
    eligible = [pid for pid, s in ss.items() if pid in info and (s.get("g") or 0) > 0]
    order = sorted(eligible, key=lambda k: (-ss[k]["g"], -ss[k]["p"], names.get(k, "")))[:top]
    return [
        {
            "rank": i + 1,
            "name": info[pid]["name"],
            "team": info[pid]["team"],
            "nat": info[pid]["nat"],
            "g": ss[pid]["g"],
            "p": ss[pid]["p"],
            "gp": ss[pid]["gp"],
        }
        for i, pid in enumerate(order)
    ]


def form_facts(by_player, info, game_date):
    best = {}
    for pid, games in by_player.items():
        if not games or games[-1].get("gameDate") != game_date or pid not in info:
            continue
        name = info[pid]["name"]
        pts = [g.get("points") or 0 for g in games]
        gls = [g.get("goals") or 0 for g in games]

        streak = 0
        for v in reversed(pts):
            if v > 0:
                streak += 1
            else:
                break
        gstreak = 0
        for v in reversed(gls):
            if v > 0:
                gstreak += 1
            else:
                break
        cold = 0
        for v in reversed(pts):
            if v == 0:
                cold += 1
            else:
                break
        last5 = sum(pts[-5:])

        cands = []
        if streak >= 3:
            cands.append((streak * 10 + sum(pts[-streak:]),
                          f"🔥 **{name}** bodoval ve **{streak} zápasech v řadě** ({sum(pts[-streak:])} b)"))
        if gstreak >= 3:
            cands.append((gstreak * 12, f"⚽ **{name}** dal gól ve **{gstreak} zápasech v řadě**"))
        if len(pts) >= 5 and last5 >= 6:
            cands.append((last5 * 2, f"📈 **{name}**: **{last5} bodů** za posledních 5 zápasů"))
        if cold >= 6:
            cands.append((cold, f"🧊 **{name}** je bez bodu už **{cold} zápasů**"))
        for score, text in cands:
            if name not in best or score > best[name][0]:
                best[name] = (score, text)
    items = sorted(best.values(), key=lambda x: -x[0])
    return [t for _, t in items[:4]]


def crossed(total, gained, step):
    if gained <= 0 or total <= 0:
        return None
    before = total - gained
    m = (total // step) * step
    return m if m > 0 and before < m <= total else None


def milestone_facts(ss, career, info, last_night):
    cands = []
    for pid, (lp, lg) in last_night.items():
        if pid not in info:
            continue
        name = info[pid]["name"]
        c = career.get(pid)
        s = ss.get(pid)
        if c:
            if lg > 0 and c["g"] - lg == 0:
                cands.append((100, f"🎉 **{name}** dal svůj **první gól v NHL**"))
            elif lp > 0 and c["p"] - lp == 0:
                cands.append((95, f"🎉 **{name}** si připsal svůj **první bod v NHL**"))
            m = crossed(c["p"], lp, 100)
            if m:
                cands.append((90, f"🏅 **{name}** pokořil hranici **{m} bodů v NHL**"))
            m = crossed(c["g"], lg, 50)
            if m:
                cands.append((85, f"🏅 **{name}** pokořil hranici **{m} gólů v NHL**"))
            m = crossed(c["gp"], 1, 100)
            if m:
                cands.append((70, f"🏅 **{name}** odehrál **{m}. zápas v NHL**"))
        if s:
            m = crossed(s["p"], lp, 10)
            if m:
                cands.append((60, f"📊 **{name}** překonal **{m} bodů v sezóně**"))
            m = crossed(s["g"], lg, 5)
            if m:
                cands.append((55, f"📊 **{name}** překonal **{m} {gol(m)} v sezóně**"))
    cands.sort(key=lambda x: -x[0])
    return [t for _, t in cands]




def form_table(by_player, info, game_date, top=8):
    """Forma bruslařů: bodová série a body za posledních 5 / 10 zápasů (jen hráči, kteří nedávno hráli)."""
    gd = dt.date.fromisoformat(game_date)
    out = []
    for pid, games in by_player.items():
        if pid not in info or len(games) < 3:
            continue
        last = games[-1].get("gameDate")
        if not last or (gd - dt.date.fromisoformat(last)).days > 10:
            continue
        pts = [g.get("points") or 0 for g in games]
        streak = 0
        for v in reversed(pts):
            if v > 0:
                streak += 1
            else:
                break
        l5, l10 = pts[-5:], pts[-10:]
        if streak < 2 and sum(l5) < 3:
            continue
        s_avg = sum(pts) / len(pts)
        l5_avg = sum(l5) / len(l5)
        trend = 1 if l5_avg >= s_avg + 0.25 else (-1 if l5_avg <= s_avg - 0.25 else 0)
        out.append({"pid": pid, "name": info[pid]["name"], "team": info[pid]["team"], "nat": info[pid]["nat"],
                    "streak": streak, "l5": sum(l5), "n5": len(l5), "l10": sum(l10), "n10": len(l10), "trend": trend})
    out.sort(key=lambda r: (-r["l5"], -r["streak"], -r["l10"], r["name"]))
    return out[:top]


# ----------------------------- PŘESUNY NHL <-> AHL, AHL PŘEHLED -----------------------------


def load_state():
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state):
    try:
        os.makedirs(os.path.dirname(STATE_PATH) or ".", exist_ok=True)
        with open(STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=1, sort_keys=True)
        print(f"[INFO] Stav uložen do {STATE_PATH}.")
    except OSError as exc:
        print(f"[WARN] Stav se nepodařilo uložit: {exc}", file=sys.stderr)


def nhl_roster_snapshot():
    """Aktuální NHL soupisky Čechů a Slováků: ({pid: info}, úplné?)."""
    if "data" not in _ROSTER_CACHE:
        roster_bios_fallback()
    rs, rg = _ROSTER_CACHE.get("data", ([], []))
    snap = {}
    for p in rs + rg:
        if p.get("playerId"):
            snap[p["playerId"]] = {"name": nm(p.get("skaterFullName") or p.get("goalieFullName") or ""),
                                   "team": p.get("currentTeamAbbrev") or "", "nat": p.get("nationalityCode") or "",
                                   "goalie": "goalieFullName" in p}
    complete = _ROSTER_CACHE.get("failed", 1) == 0 and bool(snap)
    return snap, complete


def league_now(pid, sid):
    """Kde hráč letos naposledy hrál (liga, klub), podle seasonTotals z player/landing."""
    data = get_json(LANDING_URL.format(pid))
    rows = [x for x in (data.get("seasonTotals") or []) if x.get("gameTypeId") == 2]
    cur = [x for x in rows if str(x.get("season")) == str(sid)]
    pick = cur[-1] if cur else (rows[-1] if rows else None)
    if not pick:
        return None
    return {"league": pick.get("leagueAbbrev"), "club": (pick.get("teamName") or {}).get("default") or ""}


def detect_moves(current, complete, state, today_iso, sid):
    """Porovná dnešní NHL soupisku s uloženou z minula: povolání, odchody a změny týmu."""
    today = dt.date.fromisoformat(today_iso)
    prev = state.get("roster") or {}
    prev_ahl = set(str(x) for x in (state.get("ahl_ids") or []))
    kept = [m for m in (state.get("moves") or [])
            if (today - dt.date.fromisoformat(m["date"])).days <= MOVES_KEEP_DAYS]
    new = []
    if prev and complete:
        for pid, c in current.items():
            old = prev.get(str(pid))
            base = {"pid": pid, "name": c["name"], "nat": c["nat"], "date": today_iso}
            if not old:
                new.append({**base, "type": "up", "team": c["team"], "from_ahl": str(pid) in prev_ahl})
            elif old.get("team") and c["team"] and old["team"] != c["team"]:
                new.append({**base, "type": "trade", "team": c["team"], "from": old["team"]})
        for pid_s, old in prev.items():
            if int(pid_s) not in current:
                new.append({"pid": int(pid_s), "name": old.get("name", ""), "nat": old.get("nat", ""), "date": today_iso,
                            "type": "down", "team": old.get("team", "")})
        if len(new) > MOVES_SANITY_MAX:
            print(f"[WARN] Podezřele moc změn soupisek najednou ({len(new)}), přesuny nehlásím.", file=sys.stderr)
            new = []
    where = _fetch_many(lambda pid: league_now(pid, sid), [m["pid"] for m in new if m["type"] in ("up", "down")])
    for m in new:
        w = where.get(m["pid"])
        if w:
            m["league"], m["club"] = w.get("league"), w.get("club")
    return kept + new, new


def move_text(m):
    t, team = m["type"], tn(m.get("team") or "")
    if t == "up":
        src = "povolán z AHL" if m.get("from_ahl") else "nově v NHL soupisce (povolání, smlouva nebo trade)"
        return f"⬆️ {m['name']} ({team}): {src}"
    if t == "down":
        lg, club = m.get("league"), m.get("club")
        if lg == "AHL":
            where = f"poslán do AHL ({club})" if club else "poslán do AHL"
        elif lg and lg != "NHL":
            where = f"odešel z NHL do {lg}" + (f" ({club})" if club else "")
        else:
            where = "už není v NHL soupisce"
        return f"⬇️ {m['name']} ({team}): {where}"
    return f"↔️ {m['name']}: změna týmu {tn(m.get('from') or '')} → {team}"


def fetch_prospects():
    """Čeští a slovenští prospekti z api-web (kandidáti na AHL přehled)."""
    got = _fetch_many(lambda abbr: get_json(PROSPECTS_URL.format(abbr)), list(TEAMS))
    out = {}
    for abbr, data in got.items():
        for grp, goalie in (("forwards", False), ("defensemen", False), ("goalies", True)):
            for pl in (data or {}).get(grp) or []:
                if pl.get("birthCountry") not in NAT_CODES or not pl.get("id"):
                    continue
                fn = ((pl.get("firstName") or {}).get("default") or "").strip()
                ln = ((pl.get("lastName") or {}).get("default") or "").strip()
                out[str(pl["id"])] = {"name": nm(f"{fn} {ln}".strip()), "org": abbr,
                                      "nat": pl["birthCountry"], "goalie": goalie}
    return out


def ahl_season_line(pid, sid):
    """Sezónní součty hráče v AHL (jen základní část) z player/landing."""
    data = get_json(LANDING_URL.format(pid))
    rows = [x for x in (data.get("seasonTotals") or [])
            if x.get("gameTypeId") == 2 and x.get("leagueAbbrev") == "AHL" and str(x.get("season")) == str(sid)]
    if not rows:
        return None
    gp = sum(num(x.get("gamesPlayed")) or 0 for x in rows)
    if gp == 0:
        return None
    last = rows[-1]
    out = {"goalie": data.get("position") == "G", "gp": gp,
           "club": (last.get("teamName") or {}).get("default") or "AHL"}
    if out["goalie"]:
        out.update(w=sum(num(x.get("wins")) or 0 for x in rows), sv=last.get("savePctg"), gaa=last.get("goalsAgainstAvg"))
    else:
        g = sum(num(x.get("goals")) or 0 for x in rows)
        a = sum(num(x.get("assists")) or 0 for x in rows)
        out.update(g=g, a=a, p=sum(num(x.get("points")) if x.get("points") is not None else 0 for x in rows) or g + a)
    return out


def ahl_overview(state, current_nhl, sid, today_iso):
    """AHL v kostce: sezónní čísla Čechů a Slováků, kteří letos hráli v AHL (zdroj: NHL prospekti + minulý NHL soupis)."""
    today = dt.date.fromisoformat(today_iso)
    pros = state.get("prospects") or {}
    players = pros.get("players") or {}
    updated = pros.get("updated")
    stale = not players or not updated or (today - dt.date.fromisoformat(updated)).days >= PROSPECTS_REFRESH_DAYS
    if stale:
        fresh = fetch_prospects()
        if fresh:
            players, updated = fresh, today_iso
            print(f"[INFO] Prospekti CZ/SK obnoveni: {len(players)} hráčů.")
        else:
            print("[WARN] Seznam prospektů se nepodařilo načíst, používám starý (nebo žádný).", file=sys.stderr)
    cand = dict(players)
    for pid_s, old in (state.get("roster") or {}).items():
        cand.setdefault(pid_s, {"name": old.get("name", ""), "org": old.get("team", ""),
                                "nat": old.get("nat", ""), "goalie": old.get("goalie", False)})
    got = _fetch_many(lambda pid: ahl_season_line(pid, sid), list(cand))
    sk, gk, ids = [], [], []
    for pid_s, line in got.items():
        if not line:
            continue
        meta = cand[pid_s]
        row = {**line, "name": meta["name"], "org": meta.get("org") or "", "nat": meta.get("nat") or "",
               "now_nhl": int(pid_s) in current_nhl}
        ids.append(pid_s)
        (gk if line["goalie"] else sk).append(row)
    sk.sort(key=lambda r: (-(r.get("p") or 0), -(r.get("g") or 0), r["name"]))
    gk.sort(key=lambda r: (-(r.get("w") or 0), r["name"]))
    return sk, gk, ids, {"updated": updated, "players": players}


def best_line_of_week(by_player, g_hist, info, goalie_info, game_date):
    """Nejlepší lajna týdne: 3 útočníci, 2 obránci, 1 brankář (posledních 7 dní)."""
    start = (dt.date.fromisoformat(game_date) - dt.timedelta(days=6)).isoformat()
    sk_agg = {}
    for pid, games in (by_player or {}).items():
        if pid not in info:
            continue
        ws = [g for g in games if (g.get("gameDate") or "") >= start]
        if not ws:
            continue
        g_sum = sum(g.get("goals") or 0 for g in ws)
        a_sum = sum(g.get("assists") or 0 for g in ws)
        p_sum = sum(g.get("points") if g.get("points") is not None else (g.get("goals") or 0) + (g.get("assists") or 0) for g in ws)
        pm_sum = sum(g.get("plusMinus") or 0 for g in ws)
        sk_agg[pid] = {
            "gp": len(ws), "g": g_sum, "a": a_sum, "p": p_sum, "pm": pm_sum,
            "score": p_sum * 3 + g_sum * 1.5 + pm_sum * 0.4,
        }

    forwards, defense = [], []
    for pid, st in sk_agg.items():
        meta = info[pid]
        pos = (meta.get("pos") or "").upper()
        item = {
            "pid": pid, "name": meta["name"], "team": meta["team"], "nat": meta["nat"], "pos": pos or "F",
            "gp": st["gp"], "g": st["g"], "a": st["a"], "p": st["p"], "pm": st["pm"],
            "score": st["score"],
        }
        if pos == "D":
            defense.append(item)
        else:
            forwards.append(item)

    forwards.sort(key=lambda x: (-x["score"], -x["p"], -x["g"], x["name"]))
    defense.sort(key=lambda x: (-x["score"], -x["p"], -x["g"], x["name"]))

    gl_agg = {}
    for r in (g_hist or []):
        pid = r.get("playerId")
        if pid not in goalie_info or (r.get("gameDate") or "") < start:
            continue
        x = gl_agg.setdefault(pid, {"gp": 0, "w": 0, "saves": 0, "sa": 0})
        x["gp"] += 1
        x["w"] += 1 if (r.get("wins") or r.get("decision") == "W") else 0
        x["saves"] += r.get("saves") or 0
        x["sa"] += r.get("shotsAgainst") or 0

    goalies = []
    for pid, st in gl_agg.items():
        meta = goalie_info[pid]
        sa = st["sa"]
        sv_pct = (st["saves"] / sa) if sa else 0.0
        goalies.append({
            "pid": pid, "name": meta["name"], "team": meta["team"], "nat": meta["nat"], "pos": "G",
            "gp": st["gp"], "w": st["w"], "saves": st["saves"], "sa": sa,
            "pct": f"{sv_pct * 100:.1f}".replace(".", ",") if sa else "–",
            "score": st["w"] * 10 + sv_pct * 20,
        })
    goalies.sort(key=lambda x: (-x["score"], -x["w"], x["name"]))

    top_f = forwards[:3]
    top_d = defense[:2]
    top_g = goalies[:1]
    if not (top_f or top_d or top_g):
        return None
    return {"forwards": top_f, "defense": top_d, "goalies": top_g, "start": start, "end": game_date}


def attach_headshots(line_of_week, game_date):
    """Přidá hráčům z lajny týdne URL fotky (headshot z player/landing, jinak odvozená z NHL assets)."""
    if not line_of_week:
        return
    sid = season_id(game_date)
    items = [r for k in ("forwards", "defense", "goalies") for r in line_of_week.get(k, [])]

    def one(pid):
        return get_json(LANDING_URL.format(pid)).get("headshot")

    got = _fetch_many(one, [r["pid"] for r in items if r.get("pid")])
    n = 0
    for r in items:
        url = got.get(r.get("pid"))
        if not url and r.get("pid") and r.get("team"):
            url = f"https://assets.nhle.com/mugs/nhl/{sid}/{r['team']}/{r['pid']}.png"
        if url:
            r["photo"] = url
            n += 1
    print(f"[INFO] Fotky lajny týdne: {n}/{len(items)} hráčů.")


def weekly(by_player, ss, info, game_date):
    start = (dt.date.fromisoformat(game_date) - dt.timedelta(days=6)).isoformat()
    wk = {}
    for pid, games in by_player.items():
        if pid not in info:
            continue
        ws = [g for g in games if (g.get("gameDate") or "") >= start]
        if not ws:
            continue
        wk[pid] = {
            "gp": len(ws),
            "g": sum(g.get("goals") or 0 for g in ws),
            "a": sum(g.get("assists") or 0 for g in ws),
            "p": sum(g.get("points") or 0 for g in ws),
        }
    if not wk:
        return None

    names = {pid: v["name"] for pid, v in info.items()}
    now_stats = {pid: (s["p"], s["g"]) for pid, s in ss.items() if pid in info}
    prev_stats = {pid: (v[0] - wk.get(pid, {"p": 0})["p"], v[1] - wk.get(pid, {"g": 0})["g"])
                  for pid, v in now_stats.items()}
    rn, rp = ranking(now_stats, names), ranking(prev_stats, names)

    top = sorted(wk, key=lambda k: (-wk[k]["p"], -wk[k]["g"], names.get(k, "")))[:3]
    movers = [(pid, rp[pid] - rn[pid]) for pid in wk if pid in rn and pid in rp and rp[pid] != rn[pid]]
    ups = sorted([m for m in movers if m[1] > 0], key=lambda m: -m[1])[:3]
    downs = sorted([m for m in movers if m[1] < 0], key=lambda m: m[1])[:2]

    def mover(m):
        pid, delta = m
        return {"name": info[pid]["name"], "from": rp[pid], "to": rn[pid], "delta": delta}

    return {
        "start": start,
        "total": sum(v["p"] for v in wk.values()),
        "players": sum(1 for v in wk.values() if v["p"] > 0),
        "top": [dict(info[pid], **wk[pid]) for pid in top],
        "up": [mover(m) for m in ups],
        "down": [mover(m) for m in downs],
    }


# ----------------------------- TEXT A ZAJÍMAVOSTI -----------------------------


def team_abbr(x):
    t = x.get("teamAbbrev")
    if isinstance(t, dict):
        t = t.get("default")
    return t or ""


def facts_for(games):
    facts, scorer = [], {}
    best_g, best_t = None, -1
    big_g, big_m = None, -1

    for g in games:
        if g.get("gameState") not in ("OFF", "FINAL"):
            continue
        a, h = g["awayTeam"], g["homeTeam"]
        sa, sh = a.get("score") or 0, h.get("score") or 0
        line = f'{tn(a["abbrev"])} {sa}:{sh} {tn(h["abbrev"])}'
        if sa + sh > best_t:
            best_t, best_g = sa + sh, line
        if abs(sa - sh) > big_m:
            big_m, big_g = abs(sa - sh), g
        for x in g.get("goals", []):
            key = ((x.get("name") or {}).get("default", ""), team_abbr(x))
            scorer[key] = scorer.get(key, 0) + 1

    for (name, team), c in scorer.items():
        if c >= 3:
            facts.append(f"🎩 **Hattrick:** {name} ({tn(team)}), {c} {gol(c)}")
    twos = [f"{name} ({tn(team)})" for (name, team), c in scorer.items() if c == 2]
    if twos:
        facts.append("🔥 **Dva góly:** " + ", ".join(twos[:4]))
    if big_g is not None and big_m >= 4:
        a, h = big_g["awayTeam"], big_g["homeTeam"]
        sa, sh = a.get("score") or 0, h.get("score") or 0
        w, l = (a, h) if sa > sh else (h, a)
        facts.append(f'💥 **Největší rozdíl:** {tn(w["abbrev"])} porazil {tn(l["abbrev"])} o **{big_m} {gol(big_m)}**')
    if best_g and best_t >= 8:
        facts.append(f"🎯 **Nejvíc gólů:** {best_g} ({best_t} {gol(best_t)})")
    return facts[:5]


def scorers_of(rows):
    s = [r for r in rows if not r["goalie"] and isinstance(r["b"], int) and r["b"] > 0]
    return sorted(s, key=lambda r: (-r["b"], -r["g"], -(r["rating"] or 0)))


def article(game_date, games, cards, rows, not_played):
    n = len(cards)
    word = "zápas" if n == 1 else ("zápasy" if n < 5 else "zápasů")
    total = sum((g["awayTeam"].get("score") or 0) + (g["homeTeam"].get("score") or 0) for g in games)
    out = [f"V noci na {cz_date(game_date)} se v NHL hrálo **{n} {word}** a padlo **{total} {gol(total)}**."]

    skaters = [r for r in rows if not r["goalie"]]
    goalies = [r for r in rows if r["goalie"]]
    scorers = scorers_of(rows)

    if scorers:
        b = scorers[0]
        live_note = " (průběžně)" if b.get("live") else ""
        out.append(f'Nejlepší z Čechů a Slováků: **{b["name"]}** ({tn(b["team"])}), '
                   f'**{b["b"]} {bod(b["b"])}** ({b["g"]}+{b["a"]}){live_note}, v sezóně **{b["season"]}**.')
        if len(scorers) > 1:
            more = ", ".join(f'**{r["name"]}** ({r["b"]})' for r in scorers[1:])
            out.append(f"Bodovali také: {more}.")
    elif skaters:
        out.append("Žádný Čech ani Slovák v poli nebodoval.")
    else:
        out.append("Žádný Čech ani Slovák v noci nenastoupil.")

    rated = [r for r in rows if r["rating"] is not None]
    stars = sorted(rated, key=lambda r: (-r["rating"], -(r["b"] if isinstance(r["b"], int) else 0)))[:3]
    if stars:
        parts = [f'**{i}.** {r["name"]} ({tn(r["team"])}, **{fmt_rating(r["rating"])}** 🏒)' for i, r in enumerate(stars, 1)]
        out.append("⭐ **Tři hvězdy noci:** " + " · ".join(parts) + ".")

    for r in goalies:
        w = "průběžný stav zápasu" if r.get("live") else ("výhra" if r["win"] else "prohra")
        out.append(f'Brankář **{r["name"]}** ({tn(r["team"])}): {r["shots"]}, {w}.')
    live = [g for g in games if g.get("gameState") in LIVE_STATES]
    if live:
        names = ", ".join(f'{tn(g["awayTeam"]["abbrev"])} – {tn(g["homeTeam"]["abbrev"])}' for g in live)
        out.append(f"⏳ **Ještě běží:** {names}. Čísla hráčů z těchto zápasů jsou **průběžná** "
                   f"(stav v době sestavení reportu), konečná dorazí v dalším reportu.")
    k = len(not_played)
    if k:
        if k == 1:
            txt = "Nenastoupil **1** další hráč"
        elif k < 5:
            txt = f"Nenastoupili **{k}** další hráči"
        else:
            txt = f"Nenastoupilo **{k}** dalších hráčů"
        out.append(f"{txt} z Česka a Slovenska, jejichž tým v noci hrál (seznam níže).")
    return out, facts_for(games)


def compact_text(game_date, rows, upcoming, lb=None, top_scorers=None, line_of_week=None):
    head = f"🏒 NHL report — {cz_date(game_date)}"
    if not rows:
        text = head + "\n\n📊 Češi a Slováci v noci nehráli."
    else:
        lines = []
        for r in rows:
            live = " ⏳ živě" if r.get("live") else ""
            if r["goalie"]:
                lines.append(f'• {r["name"]} ({r["team"]}){live}: {r["shots"]}, rating {fmt_rating(r["rating"])} | sezóna: {r["season"]}')
            else:
                lines.append(f'• {r["name"]} ({r["team"]}){live}: {r["g"]}+{r["a"]}={r["b"]} B, {r["pm"]}, {r["hits"]} hitů, '
                             f'{r["toi"]}, rating {fmt_rating(r["rating"])} | sezóna: {r["season"]}')
        text = head + "\n\n📊 Češi a Slováci:\n" + "\n".join(lines)
    if lb:
        text += "\n\n🏆 TOP 5 body v sezóně:\n" + "\n".join(
            f'{r["rank"]}. {r["name"]} ({r["team"]}): {r["p"]} B ({r["g"]}+{r["a"]}), {r["gp"]} z' for r in lb)
    if top_scorers:
        text += "\n\n🎯 TOP 3 střelci v sezóně:\n" + "\n".join(
            f'{r["rank"]}. {r["name"]} ({r["team"]}): {r["g"]} G, {r["p"]} B, {r["gp"]} z' for r in top_scorers)
    if line_of_week:
        lw = []
        for r in line_of_week.get("forwards", []):
            lw.append(f'F {r["name"]} ({r["team"]}): {r["p"]} B ({r["g"]}+{r["a"]}), {pm(r["pm"])}, {r["gp"]} z')
        for r in line_of_week.get("defense", []):
            lw.append(f'D {r["name"]} ({r["team"]}): {r["p"]} B ({r["g"]}+{r["a"]}), {pm(r["pm"])}, {r["gp"]} z')
        for r in line_of_week.get("goalies", []):
            lw.append(f'G {r["name"]} ({r["team"]}): {r["w"]} V, {r["pct"]} %, {r["gp"]} z')
        text += "\n\n⭐ Nejlepší lajna týdne:\n" + "\n".join(lw)
    if upcoming:
        today_lines = []
        for u in upcoming:
            names = ", ".join(f'{x["name"]} ({x["team"]})' for x in u["players"])
            today_lines.append(f'• {u["time"]} {tn(u["away"])} @ {tn(u["home"])}: {names}')
        text += "\n\n📅 Dnes hrají:\n" + "\n".join(today_lines)
    return text


# ----------------------------- VZHLED E-MAILU -----------------------------


def preheader_text(stats, rows, upcoming):
    word = "zápas" if stats["games"] == 1 else ("zápasy" if stats["games"] < 5 else "zápasů")
    parts = [f'{stats["games"]} {word}', f'{stats["goals"]} {gol(stats["goals"])}']
    rated = [r for r in rows if r.get("rating") is not None]
    if rated:
        b = max(rated, key=lambda r: r["rating"])
        parts.append(f'Hvězda noci: {b["name"]} ({fmt_rating(b["rating"])})')
    n = sum(len(u["players"]) for u in upcoming)
    if n:
        parts.append(f"Dnes: {n} {hrac(n)} z Česka a Slovenska")
    return " · ".join(parts)


def to_html(game_date, paras, facts, cards, rows, upcoming, stats, lb, wk, young, not_played, late=None, late_date=None, top_scorers=None, line_of_week=None, extras=None):
    ex = extras or {}
    e = lambda s: _html.escape(str(s if s is not None else ""))
    C = dict(bg="#0b1220", card="#111a2e", line="#1f2b45", text="#e6ecf5", mute="#8a9bb8",
             acc="#38bdf8", win="#22c55e", loss="#ef4444", gold="#fbbf24")

    def fmt(t):
        return re.sub(r"\*\*(.+?)\*\*", r'<b style="color:#ffffff;">\1</b>', e(t))

    d = cz_date(game_date)
    preheader = (f'<div style="display:none;max-height:0;overflow:hidden;opacity:0;font-size:1px;line-height:1px;'
                 f'color:{C["bg"]};">{e(preheader_text(stats, rows, upcoming))}'
                 + "&#847;&zwnj;&nbsp;" * 60 + '</div>')

    def sec(title, inner, color=None):
        color = color or C["acc"]
        return (f'<tr><td style="padding:0 0 16px;"><div style="background:{C["card"]};border:1px solid {C["line"]};'
                f'border-top:3px solid {color};border-radius:16px;padding:20px;">'
                f'<div style="font-size:12px;color:{color};font-weight:800;letter-spacing:1.2px;text-transform:uppercase;'
                f'margin-bottom:14px;">{title}</div>{inner}</div></td></tr>')

    def th(t, al="center"):
        return f'<th style="text-align:{al};padding:8px 6px;font-size:11px;color:{C["mute"]};border-bottom:1px solid {C["line"]};">{t}</th>'

    def td(t, al="center", extra=""):
        return f'<td style="text-align:{al};padding:9px 6px;font-size:13px;color:{C["text"]};border-bottom:1px solid {C["line"]};{extra}">{t}</td>'

    def move(delta):
        if delta > 0:
            return f'<span style="color:{C["win"]};">▲{delta}</span>'
        if delta < 0:
            return f'<span style="color:{C["loss"]};">▼{-delta}</span>'
        return f'<span style="color:{C["mute"]};">–</span>'

    def tile(v, label, size=28):
        return (f'<td align="center" style="padding:4px;width:33%;"><div style="background:{C["bg"]};border:1px solid {C["line"]};'
                f'border-radius:12px;padding:14px 6px;"><div style="font-size:{size}px;font-weight:800;color:{C["acc"]};">{e(v)}</div>'
                f'<div style="font-size:10px;color:{C["mute"]};text-transform:uppercase;letter-spacing:.7px;margin-top:3px;">{e(label)}</div>'
                f'</div></td>')

    def wl_of(r):
        if r["win"] is None:
            return ""
        return (f' <span style="color:{C["win"]};">W</span>' if r["win"]
                else f' <span style="color:{C["loss"]};">L</span>')

    def rating_bg(x):
        if x is None:
            return "#475569"
        if x >= 8.5:
            return "#2563eb"
        if x >= 7.0:
            return "#16a34a"
        if x >= 5.5:
            return "#d97706"
        return "#dc2626"

    def rating_cell(r):
        rc = r.get("ctx")
        arrow, sub = "", ""
        if rc:
            if rc["delta"] >= 1.0:
                arrow = f' <span style="color:{C["win"]};">▲</span>'
            elif rc["delta"] <= -1.0:
                arrow = f' <span style="color:{C["loss"]};">▼</span>'
            sub = f'<br><span style="font-size:10px;color:{C["mute"]};">Ø {fmt_rating(rc["avg"])}</span>'
        pill = (f'<span style="display:inline-block;background:{rating_bg(r["rating"])};color:#ffffff;font-weight:800;'
                f'border-radius:8px;padding:2px 8px;">{fmt_rating(r["rating"])}</span>')
        return f'{pill}{arrow}{sub}'

    header = (f'<tr><td style="padding:0 0 16px;"><div style="background:#0c4a6e;'
              f'background-image:linear-gradient(135deg,#0ea5e9,#1e3a8a);border-radius:16px;padding:22px 24px;">'
              f'<span style="background:#ffffff;color:#0c4a6e;font-weight:900;border-radius:10px;padding:8px 11px;font-size:13px;">NHL</span>'
              f'<span style="font-size:24px;font-weight:800;color:#ffffff;margin-left:12px;">NHL Agent</span>'
              f'<div style="font-size:13px;color:#dbeafe;margin-top:10px;">Report za noc na {e(d)}</div></div></td></tr>')

    tiles = (f'<table width="100%" style="border-collapse:collapse;margin-bottom:14px;"><tr>'
             f'{tile(stats["games"], "zápasů")}{tile(stats["goals"], "gólů")}{tile(stats["points"], "bodů Čechů a Slováků")}'
             f'</tr></table>')
    ps = "".join(f'<p style="margin:0 0 10px;line-height:1.6;color:{C["text"]};font-size:15px;">{fmt(p)}</p>' for p in paras)
    fs = "".join(
        f'<div style="padding:9px 12px;background:{C["bg"]};border-left:3px solid {C["gold"]};border-radius:8px;'
        f'margin-bottom:8px;font-size:14px;line-height:1.5;color:{C["text"]};">{fmt(f)}</div>' for f in facts)
    facts_html = (f'<div style="font-size:11px;color:{C["gold"]};font-weight:800;letter-spacing:1px;text-transform:uppercase;'
                  f'margin:14px 0 8px;">Zajímavosti noci</div>{fs}') if facts else ""
    summary = sec("Co se stalo", tiles + ps + facts_html)

    body = ""
    for r in rows:
        name_cell = (f"<b>{e(r['name'])}</b>" + ("<br><small>brankář</small>" if r["goalie"] else "")
                     + (f'<br><small style="color:{C["gold"]};">⏳ živě, průběžný stav</small>' if r.get("live") else "")
                     + (f'<br><small style="color:{C["win"]};font-weight:800;">⬆️ {e(ex["badges"][r["p"].get("playerId")])}</small>'
                        if (ex.get("badges") or {}).get(r["p"].get("playerId")) else ""))
        body += ("<tr>" + td(name_cell, "left")
                 + td(f'{FLAG.get(r["nat"], "")} {e(r["nat"])}', "left") + td(f'{e(r["team"])} vs {e(r["opp"])}', "left")
                 + td(e(r["res"]) + wl_of(r)) + td(e(r["g"])) + td(e(r["a"])) + td(f"<b>{e(r['b'])}</b>") + td(e(r["pm"]))
                 + td(e(r["shots"])) + td(e(r["hits"])) + td(e(r["faceoffs"])) + td(e(r["toi"])) + td(rating_cell(r))
                 + td(f"<b title=\"Aktuální sezóna: body (G+A)\">{e(r['season'])}</b>") + "</tr>")
    table = (f'<table width="100%" style="border-collapse:collapse;"><tr>{th("Hráč","left")}{th("Národ","left")}{th("Zápas","left")}'
             f'{th("Výsledek")}{th("G")}{th("A")}{th("B")}{th("+/-")}{th("Střely / zákroky")}{th("Hity")}{th("Buly")}{th("Čas")}'
             f'{th("Rating")}{th("Sezóna (B · G+A)")}</tr>{body}</table>') if rows \
        else f'<p style="color:{C["mute"]};">Žádný Čech ani Slovák v noci nenastoupil.</p>'
    perf_note = f'<div style="font-size:11px;color:{C["mute"]};margin-top:8px;">Sezóna (B · G+A) = aktuální sezónní součet bodů (góly + asistence) a odehraných zápasů.</div>'
    perf = sec(f"Výkony Čechů a Slováků · {e(d)}", f'<div style="overflow-x:auto;">{table}</div>' + perf_note)

    late_html = ""
    if late:
        latrows = ""
        for r in late:
            latrows += ("<tr>"
                        + td(f'{FLAG.get(r["nat"], "")} <b>{e(r["name"])}</b>' + ("<br><small>brankář</small>" if r["goalie"] else ""), "left")
                        + td(f'{e(r["team"])} vs {e(r["opp"])}', "left")
                        + td(e(r["res"]) + wl_of(r)) + td(e(r["g"])) + td(e(r["a"])) + td(f"<b>{e(r['b'])}</b>")
                        + td(e(r["pm"])) + td(e(r["shots"])) + td(e(r["toi"])) + td(rating_cell(r)) + "</tr>")
        latable = (f'<table width="100%" style="border-collapse:collapse;"><tr>{th("Hráč","left")}{th("Zápas","left")}{th("Výsledek")}'
                   f'{th("G")}{th("A")}{th("B")}{th("+/-")}{th("Střely / zákroky")}{th("Čas")}{th("Rating")}</tr>{latrows}</table>'
                   f'<div style="font-size:11px;color:{C["mute"]};margin-top:8px;line-height:1.5;">'
                   f'Zápasy, které včerejší report ještě zachytil jen průběžně nebo vůbec. Tohle jsou konečná čísla.</div>')
        ldate = e(cz_date(late_date)) if late_date else ""
        late_html = sec(f"Pozdní zápasy z minulé noci · {ldate} (konečná čísla)",
                        f'<div style="overflow-x:auto;">{latable}</div>', "#f59e0b")

    young_html = ""
    if young:
        yrows = ""
        for r in young:
            tag = (f' <span style="background:{C["acc"]};color:#0b1220;border-radius:6px;padding:1px 6px;'
                   f'font-size:10px;font-weight:800;">NOVÁČEK</span>') if r["rookie"] else ""
            age = f'{r["age"]} let · ' if r["age"] is not None else ""
            yrows += ("<tr>"
                      + td(f'{FLAG.get(r["nat"], "")} <b>{e(r["name"])}</b>{tag}<br>'
                           f'<span style="font-size:11px;color:{C["mute"]};">{age}{e(tn(r["team"]))}</span>', "left")
                      + td(e(r["res"]) + wl_of(r)) + td(e(r["g"])) + td(e(r["a"])) + td(e(r["pm"]))
                      + td(e(r["toi"])) + td(rating_cell(r)) + "</tr>")
        ytable = (f'<table width="100%" style="border-collapse:collapse;"><tr>{th("Hráč","left")}{th("Výsledek")}{th("G")}'
                  f'{th("A")}{th("+/-")}{th("Čas")}{th("Rating")}</tr>{yrows}</table>')
        young_html = sec("Mladí hráči a nováčci", f'<div style="overflow-x:auto;">{ytable}</div>', "#2dd4bf")

    absent_html = ""
    if not_played:
        items = ""
        for x in not_played:
            extra = " · brankář" if x["goalie"] else ""
            scr = f' · <span style="color:{C["gold"]};">mimo sestavu</span>' if x.get("scratch") else ""
            items += (f'<div style="font-size:13px;color:{C["text"]};padding:5px 0;border-bottom:1px solid {C["line"]};">'
                      f'{FLAG.get(x["nat"], "")} <b>{e(x["name"])}</b> '
                      f'<span style="color:{C["mute"]};">· {e(tn(x["team"]))}{extra}</span>{scr}</div>')
        anote = (f'<div style="font-size:11px;color:{C["mute"]};margin-top:10px;line-height:1.5;">'
                 f'NHL API důvod absence neuvádí. Může jít o zranění, odpočinek, farmu nebo rozhodnutí trenéra. '
                 f'„Mimo sestavu“ = hráč byl pro zápas uveden mezi vynechanými.</div>')
        absent_html = sec("Nenastoupili, ačkoli jejich tým hrál", items + anote, "#fb923c")

    board = ""
    if lb:
        lrows = ""
        for r in lb:
            plus = f' <span style="color:{C["win"]};font-size:11px;">+{r["last"]}</span>' if r["last"] else ""
            lrows += ("<tr>" + td(f'<b>{r["rank"]}.</b>', "left")
                      + td(f'{FLAG.get(r["nat"], "")} <b>{e(r["name"])}</b>', "left")
                      + td(e(tn(r["team"])), "left")
                      + td(f'<b>{r["p"]}</b> ({r["g"]}+{r["a"]}){plus}')
                      + td(e(r["gp"])) + td(move(r["delta"])) + "</tr>")
        ltable = (f'<table width="100%" style="border-collapse:collapse;"><tr>{th("#","left")}{th("Hráč","left")}{th("Tým","left")}'
                  f'{th("Body (G+A)")}{th("Zápasů")}{th("Změna")}</tr>{lrows}</table>'
                  f'<div style="font-size:11px;color:{C["mute"]};margin-top:8px;">Změna = posun oproti stavu před včerejší nocí. Počítá jen dohrané zápasy.</div>')
        board = sec("Žebříček Čechů a Slováků · TOP 5 v sezóně", f'<div style="overflow-x:auto;">{ltable}</div>', C["gold"])

    scorers_html = ""
    if top_scorers:
        srows = ""
        for r in top_scorers:
            srows += ("<tr>" + td(f'<b>{r["rank"]}.</b>', "left")
                      + td(f'{FLAG.get(r["nat"], "")} <b>{e(r["name"])}</b>', "left")
                      + td(e(tn(r["team"])), "left")
                      + td(f'<b>{e(r["g"])}</b>')
                      + td(e(r["p"]))
                      + td(e(r["gp"])) + "</tr>")
        stable = (f'<table width="100%" style="border-collapse:collapse;"><tr>{th("#","left")}{th("Hráč","left")}{th("Tým","left")}'
                  f'{th("Góly")}{th("Body")}{th("Zápasů")}</tr>{srows}</table>')
        scorers_html = sec("Nejlepší střelci CZ / SK · TOP 3 v sezóně", f'<div style="overflow-x:auto;">{stable}</div>', "#38bdf8")

    week = ""
    if wk:
        best = wk["top"][0] if wk["top"] else None
        wtiles = (f'<table width="100%" style="border-collapse:collapse;margin-bottom:14px;"><tr>'
                  f'{tile(wk["total"], "bodů za týden")}{tile(wk["players"], "hráčů s bodem")}'
                  f'{tile(best["name"] if best else "–", "hráč týdne", 15)}</tr></table>')
        wrows = ""
        for r in wk["top"]:
            wrows += ("<tr>" + td(f'{FLAG.get(r["nat"], "")} <b>{e(r["name"])}</b>', "left") + td(e(tn(r["team"])), "left")
                      + td(e(r["gp"])) + td(e(r["g"])) + td(e(r["a"])) + td(f'<b>{e(r["p"])}</b>') + "</tr>")
        wtable = (f'<table width="100%" style="border-collapse:collapse;"><tr>{th("Hráč","left")}{th("Tým","left")}{th("Zápasů")}'
                  f'{th("G")}{th("A")}{th("B")}</tr>{wrows}</table>')
        moves = ""
        for m in wk["up"]:
            moves += (f'<div style="font-size:13px;color:{C["text"]};padding:3px 0;">{move(m["delta"])} <b>{e(m["name"])}</b> '
                      f'<span style="color:{C["mute"]};">· {m["from"]}. → {m["to"]}. místo</span></div>')
        for m in wk["down"]:
            moves += (f'<div style="font-size:13px;color:{C["text"]};padding:3px 0;">{move(m["delta"])} <b>{e(m["name"])}</b> '
                      f'<span style="color:{C["mute"]};">· {m["from"]}. → {m["to"]}. místo</span></div>')
        moves_html = (f'<div style="font-size:11px;color:{C["gold"]};font-weight:800;letter-spacing:1px;text-transform:uppercase;'
                      f'margin:16px 0 6px;">Posun v žebříčku</div>{moves}') if moves else ""
        week = sec(f'Týden v kostce · {e(cz_date(wk["start"]))} – {e(d)}',
                   wtiles + f'<div style="overflow-x:auto;">{wtable}</div>' + moves_html, "#f472b6")

    line_html = ""
    if line_of_week:
        def pcard(r, role, color):
            if role == "G":
                big = f'{e(r["w"])} V'
                small = f'{e(r["pct"])} % · {e(r["gp"])} z'
            else:
                big = f'{e(r["p"])} B'
                small = f'{e(r["g"])}+{e(r["a"])} · {e(pm(r["pm"]))} · {e(r["gp"])} z'
            parts = [x for x in re.split(r"\s+", r["name"]) if x]
            initials = e("".join(x[0] for x in (parts[:1] + parts[-1:])).upper())
            ring = f'width:54px;height:54px;border-radius:50%;border:2px solid {color};background:#1f2b45;margin:0 auto;'
            if r.get("photo"):
                avatar = (f'<img src="{e(r["photo"])}" width="54" height="54" alt="{e(r["name"])}" '
                          f'style="display:block;{ring}object-fit:cover;">')
            else:
                avatar = (f'<div style="{ring}line-height:54px;text-align:center;font-size:16px;font-weight:800;'
                          f'color:{color};">{initials}</div>')
            return (f'<td style="width:33%;padding:4px;vertical-align:top;">'
                    f'<div style="background:linear-gradient(180deg,#16233d,{C["bg"]});border:1px solid {C["line"]};'
                    f'border-radius:12px;padding:9px 4px 8px;text-align:center;">'
                    f'{avatar}'
                    f'<div style="font-size:12px;font-weight:800;color:#ffffff;margin-top:6px;line-height:1.2;">'
                    f'{FLAG.get(r["nat"], "")} {e(r["name"])}</div>'
                    f'<div style="font-size:10px;color:{C["mute"]};margin-top:3px;">'
                    f'<span style="background:{color};color:#0b1220;font-weight:900;border-radius:4px;padding:0 5px;">{role}</span>'
                    f' {e(r["team"])}</div>'
                    f'<div style="font-size:17px;font-weight:800;color:{color};margin-top:5px;">{big}</div>'
                    f'<div style="font-size:10px;color:{C["text"]};margin-top:1px;">{small}</div></div></td>')

        empty_cell = '<td style="width:33%;padding:4px;"></td>'
        side = '<td style="width:17%;"></td>'
        fw = [pcard(r, "F", "#38bdf8") for r in line_of_week.get("forwards", [])][:3]
        df = [pcard(r, "D", "#a78bfa") for r in line_of_week.get("defense", [])][:2]
        gl_ = [pcard(r, "G", "#fbbf24") for r in line_of_week.get("goalies", [])][:1]
        formation = ""
        if fw:
            formation += "<tr>" + "".join(fw + [empty_cell] * (3 - len(fw))) + "</tr>"
        if df:
            formation += "<tr>" + side + "".join(df + [empty_cell] * (2 - len(df))) + side + "</tr>"
        if gl_:
            formation += "<tr>" + empty_cell + gl_[0] + empty_cell + "</tr>"
        lstart = line_of_week.get("start")
        lend = line_of_week.get("end") or game_date
        period = f'{e(cz_date(lstart))} – {e(cz_date(lend))}' if lstart else "posledních 7 dní"
        lnote = (f'<div style="font-size:11px;color:{C["mute"]};margin-top:8px;line-height:1.5;text-align:center;">'
                 f'Období {period}. Útočníci a obránci podle bodů, gólů a +/-, brankář podle výher a úspěšnosti zákroků.</div>')
        line_html = sec("⭐ Nejlepší lajna týdne (3F · 2D · 1G)",
                        f'<div style="max-width:440px;margin:0 auto;background:#0e1a30;border:1px solid {C["line"]};border-radius:14px;padding:6px;">'
                        f'<table width="100%" style="border-collapse:collapse;table-layout:fixed;">{formation}</table></div>' + lnote,
                        "#22c55e")

    if upcoming:
        ucards = ""
        for u in upcoming:
            lines = "".join(
                f'<div style="font-size:13px;color:{C["text"]};padding:4px 0;">{FLAG.get(x["nat"], "")} <b>{e(x["name"])}</b> '
                f'<span style="color:{C["mute"]};">· {e(tn(x["team"]))}{" · brankář" if x["goalie"] else ""}'
                f'{(" · " + e(x["season"])) if x.get("season") and x["season"] != "–" else ""}'
                f'{(" · " + e(x["form"])) if x.get("form") else ""}</span></div>'
                for x in u["players"])
            when = f'{e(u["time"])}' + (' <span style="font-size:11px;color:#a78bfa;font-weight:600;">v noci</span>' if u["night"] else "")
            ucards += (f'<div style="background:{C["bg"]};border:1px solid {C["line"]};border-radius:12px;padding:14px;margin-bottom:10px;">'
                       f'<div style="font-size:13px;font-weight:800;color:{C["gold"]};margin-bottom:4px;">{when}</div>'
                       f'<div style="font-size:15px;font-weight:700;color:{C["text"]};">{e(tn(u["away"]))} '
                       f'<span style="color:{C["mute"]};font-weight:400;">@</span> {e(tn(u["home"]))}</div>'
                       f'<div style="margin-top:8px;border-top:1px solid {C["line"]};padding-top:6px;">{lines}</div></div>')
        upcoming_html = ucards + f'<div style="font-size:11px;color:{C["mute"]};">Časy jsou pražské. Podle soupisek týmů, nastoupení není jisté (zranění, vynechání).</div>'
    else:
        upcoming_html = f'<p style="color:{C["mute"]};margin:0;">Dnes žádný Čech ani Slovák nehraje.</p>'
    today = sec("Dnes hrají", upcoming_html, C["win"])

    # --- přesuny NHL <-> AHL
    moves_html = ""
    if ex.get("moves"):
        mitems = ""
        for m in ex["moves"]:
            fresh = m.get("date") == game_date or m.get("is_new")
            col = C["win"] if m["type"] == "up" else (C["loss"] if m["type"] == "down" else C["gold"])
            mitems += (f'<div style="padding:8px 12px;background:{C["bg"]};border-left:3px solid {col};border-radius:8px;'
                       f'margin-bottom:8px;font-size:14px;line-height:1.5;color:{C["text"]};">'
                       f'{FLAG.get(m.get("nat"), "")} {e(move_text(m))}'
                       f'<span style="color:{C["mute"]};font-size:11px;"> · {e(cz_date(m["date"]))}</span></div>')
        moves_html = sec("🔁 Přesuny NHL ↔ AHL", mitems + f'<div style="font-size:11px;color:{C["mute"]};line-height:1.5;">'
                         f'Podle změn v NHL soupiskách oproti včerejšku. Důvod (zranění, waivers, farma) API neuvádí.</div>', "#f59e0b")

    # --- pokročilé údaje
    adv_html = ""
    adv_rows = [r for r in rows if not r["goalie"] and r.get("adv")]
    if adv_rows:
        dash = lambda v: "–" if v is None else e(v)
        arows = ""
        for r in adv_rows:
            a = r["adv"]
            tkgv = f'{dash(a["tk"])} / {dash(a["gv"])}' if (a.get("tk") is not None or a.get("gv") is not None) else "–"
            arows += ("<tr>" + td(f'{FLAG.get(r["nat"], "")} <b>{e(r["name"])}</b><br><span style="font-size:11px;color:{C["mute"]};">{e(tn(r["team"]))}</span>', "left")
                      + td(e(r["toi"])) + td(e(r["shots"])) + td(dash(a.get("ppg"))) + td(e(r["hits"]))
                      + td(dash(a.get("blk"))) + td(tkgv) + "</tr>")
        atable = (f'<table width="100%" style="border-collapse:collapse;"><tr>{th("Hráč","left")}{th("Čas")}{th("Střely")}{th("PP góly")}'
                  f'{th("Hity")}{th("Bloky")}{th("Zisky / ztráty")}</tr>{arows}</table>'
                  f'<div style="font-size:11px;color:{C["mute"]};margin-top:8px;line-height:1.5;">Čas = čas na ledě, PP góly = góly v přesilovce, '
                  f'Zisky / ztráty = takeaways / giveaways. Chybějící údaj = API ho k zápasu nevrátilo.</div>')
        adv_html = sec("📊 Pokročilé údaje", f'<div style="overflow-x:auto;">{atable}</div>', "#38bdf8")

    # --- forma hráčů
    form_html = ""
    if ex.get("form"):
        frows = ""
        for r in ex["form"]:
            arrow = (f'<span style="color:{C["win"]};">▲</span>' if r["trend"] > 0
                     else (f'<span style="color:{C["loss"]};">▼</span>' if r["trend"] < 0 else f'<span style="color:{C["mute"]};">–</span>'))
            streak = f'🔥 {r["streak"]} zápasů v řadě' if r["streak"] >= 2 else "–"
            frows += ("<tr>" + td(f'{FLAG.get(r["nat"], "")} <b>{e(r["name"])}</b> <span style="color:{C["mute"]};font-size:11px;">· {e(tn(r["team"]))}</span>', "left")
                      + td(streak) + td(f'<b>{r["l5"]}</b> b / {r["n5"]} z') + td(f'{r["l10"]} b / {r["n10"]} z') + td(arrow) + "</tr>")
        ftable = (f'<table width="100%" style="border-collapse:collapse;"><tr>{th("Hráč","left")}{th("Bodová série")}{th("Posledních 5")}'
                  f'{th("Posledních 10")}{th("Forma")}</tr>{frows}</table>'
                  f'<div style="font-size:11px;color:{C["mute"]};margin-top:8px;line-height:1.5;">Forma ▲ = posledních 5 zápasů lepší než sezónní průměr, '
                  f'▼ = horší. Série = zápasy v řadě aspoň s jedním bodem.</div>')
        form_html = sec("📈 Forma hráčů", f'<div style="overflow-x:auto;">{ftable}</div>', "#f472b6")

    # --- AHL v kostce
    ahl_html = ""
    if ex.get("ahl_sk") or ex.get("ahl_g"):
        pct = lambda v: (f'{float(v) * 100:.1f}'.replace(".", ",") + " %") if v is not None and float(v) <= 1 else (f'{v}' if v is not None else "–")
        arows = ""
        for r in ex.get("ahl_sk") or []:
            now = f' <span style="color:{C["win"]};font-size:10px;font-weight:800;">TEĎ V NHL</span>' if r.get("now_nhl") else ""
            arows += ("<tr>" + td(f'{FLAG.get(r["nat"], "")} <b>{e(r["name"])}</b>{now}', "left") + td(e(r["club"]), "left")
                      + td(e(tn(r["org"])) if r["org"] else "–", "left") + td(e(r["gp"])) + td(f'{r["g"]}+{r["a"]}') + td(f'<b>{r["p"]}</b>') + "</tr>")
        atab = (f'<table width="100%" style="border-collapse:collapse;"><tr>{th("Hráč","left")}{th("AHL klub","left")}{th("NHL org.","left")}'
                f'{th("Z")}{th("G+A")}{th("B")}</tr>{arows}</table>') if arows else ""
        grows = ""
        for r in ex.get("ahl_g") or []:
            gaa = f'{float(r["gaa"]):.2f}'.replace(".", ",") if r.get("gaa") is not None else "–"
            now = f' <span style="color:{C["win"]};font-size:10px;font-weight:800;">TEĎ V NHL</span>' if r.get("now_nhl") else ""
            grows += ("<tr>" + td(f'{FLAG.get(r["nat"], "")} <b>{e(r["name"])}</b>{now}', "left") + td(e(r["club"]), "left")
                      + td(e(r["gp"])) + td(e(r["w"])) + td(pct(r.get("sv"))) + td(gaa) + "</tr>")
        gtab = (f'<div style="font-size:11px;color:{C["mute"]};margin:12px 0 4px;text-transform:uppercase;letter-spacing:1px;">Brankáři</div>'
                f'<table width="100%" style="border-collapse:collapse;"><tr>{th("Hráč","left")}{th("AHL klub","left")}{th("Z")}{th("V")}'
                f'{th("Úspěšnost")}{th("GAA")}</tr>{grows}</table>') if grows else ""
        ahl_note = (f'<div style="font-size:11px;color:{C["mute"]};margin-top:8px;line-height:1.5;">Jen sezónní součty základní části, bez zápasů po zápasech. '
                    f'Seznam vychází z prospektů NHL klubů a hráčů, kteří byli v NHL soupisce, takže může chybět hráč bez NHL smlouvy.</div>')
        ahl_html = sec("🧊 AHL v kostce · sezóna", f'<div style="overflow-x:auto;">{atab}{gtab}</div>' + ahl_note, "#94a3b8")

    def team_row(abbr, score, win):
        nc = C["text"] if win else C["mute"]
        sc = C["win"] if win else C["mute"]
        return (f'<tr><td style="font-size:14px;font-weight:{700 if win else 500};color:{nc};padding:3px 0;">{e(tn(abbr))}</td>'
                f'<td align="right" style="font-size:20px;font-weight:800;color:{sc};padding:3px 0;">{e(score)}</td></tr>')

    cs = []
    for c in cards:
        a, h = num(c["as"]), num(c["hs"])
        a_win = c["done"] and a is not None and h is not None and a > h
        h_win = c["done"] and a is not None and h is not None and h > a
        cs.append(
            f'<td style="padding:6px;vertical-align:top;width:50%;"><div style="background:{C["bg"]};border:1px solid {C["line"]};border-radius:12px;padding:14px;">'
            f'<div style="font-size:11px;color:{C["win"]};text-transform:uppercase;font-weight:700;">{e(c["status"])}</div>'
            f'<div style="font-size:11px;color:{C["mute"]};margin-bottom:8px;">{e(c["time"])} (Praha)</div>'
            f'<table width="100%" style="border-collapse:collapse;">{team_row(c["away"], c["as"], a_win)}{team_row(c["home"], c["hs"], h_win)}</table>'
            f'<div style="font-size:12px;color:{C["mute"]};margin-top:8px;border-top:1px solid {C["line"]};padding-top:8px;">{e(c["scorers"])}</div></div></td>')
    grid = ""
    for i in range(0, len(cs), 2):
        grid += "<tr>" + cs[i] + (cs[i + 1] if i + 1 < len(cs) else '<td style="width:50%;"></td>') + "</tr>"
    night = sec("Noční program NHL", f'<table width="100%" style="border-collapse:collapse;">{grid}</table>', "#a78bfa")

    return (f'<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>'
            f'<body style="margin:0;background:{C["bg"]};font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;">'
            + preheader +
            f'<table width="100%" style="background:{C["bg"]};"><tr><td align="center" style="padding:24px 12px;">'
            f'<table width="100%" style="max-width:720px;border-collapse:collapse;">'
            + header + summary + moves_html + perf + adv_html + form_html + late_html + young_html + board + scorers_html + absent_html + line_html + week + today + night + ahl_html
            + f'<tr><td style="font-size:11px;color:{C["mute"]};text-align:center;padding-top:4px;">Data: veřejné NHL API · odesláno automaticky v {SEND_HOUR:02d}:{SEND_MINUTE:02d} (Europe/Prague)</td></tr>'
            f'</table></td></tr></table></body></html>')


def wait_for_data(game_date, deadline):
    sid = season_id(game_date)
    cz_teams = set()
    try:
        bbase = {"isAggregate": "false", "isGame": "false", "limit": "200"}
        bio_no_nat = f"gameTypeId=2 and {season_range(sid)}"
        for rep in ("skater/bios", "goalie/bios"):
            for p in stats_get_cz_sk(f"{STATS_URL}/{rep}", bbase, bio_no_nat):
                if p.get("currentTeamAbbrev"):
                    cz_teams.add(p["currentTeamAbbrev"])
    except (requests.RequestException, ValueError) as exc:
        print(f"[WARN] Čekání přeskočeno, soupisky ze stats API se nepodařilo načíst: {exc}", file=sys.stderr)
        return

    day_no_nat = f'gameTypeId=2 and gameDate>="{game_date}" and gameDate<="{game_date}" and {season_range(sid)}'
    base = {"isAggregate": "false", "isGame": "true", "limit": "100"}
    final_since = None
    while True:
        try:
            score = get_json(SCORE_URL + game_date)
            games = [g for g in score.get("games", [])
                     if g.get("gameDate") == game_date
                     and (g["awayTeam"]["abbrev"] in cz_teams or g["homeTeam"]["abbrev"] in cz_teams)]
            if not games:
                return
            now = dt.datetime.now(PRAGUE)
            if all(g.get("gameState") in ("OFF", "FINAL") for g in games):
                if final_since is None:
                    final_since = now
                have = set()
                try:
                    for rep in ("skater/summary", "goalie/summary"):
                        for p in stats_get_cz_sk(f"{STATS_URL}/{rep}", base, day_no_nat):
                            have.add(p.get("gameId"))
                except (requests.RequestException, ValueError):
                    print("[INFO] Všechny zápasy jsou dohrané (stats API nedostupné, použije se boxscore).")
                    return
                if all(g["id"] in have for g in games):
                    print("[INFO] Všechny zápasy jsou dohrané a statistiky jsou venku.")
                    return
                if now - final_since >= dt.timedelta(minutes=STATS_GRACE_MIN):
                    print("[INFO] Zápasy jsou dohrané, ale statistiky některých chybí; posílám, co je.")
                    return
            else:
                final_since = None
        except (requests.RequestException, ValueError, KeyError) as exc:
            print(f"[WARN] Kontrola dat selhala: {exc}", file=sys.stderr)
        if dt.datetime.now(PRAGUE) + dt.timedelta(seconds=POLL_SECONDS) > deadline:
            print("[INFO] Čas na čekání vypršel, posílám, co je k dispozici.")
            return
        print("[INFO] Čekám na dohrání zápasů / statistiky...")
        time.sleep(POLL_SECONDS)


def scheduled_time(now):
    target = now.replace(hour=SEND_HOUR, minute=SEND_MINUTE, second=0, microsecond=0)
    if target - now < dt.timedelta(minutes=2):
        return None
    return target.isoformat()


def send_mail(subject, html_body, plain, send_at=None, idem=None):
    to = (os.environ.get("MAIL_TO") or os.environ.get("GMAIL_USER") or "").strip()
    key = (os.environ.get("RESEND_API_KEY") or "").strip()
    if not key or not to:
        raise RuntimeError("Chybí RESEND_API_KEY nebo MAIL_TO/GMAIL_USER v env.")
    url = "https://api.resend.com/emails"
    headers = {"Authorization": f"Bearer {key}"}
    if idem:
        headers["Idempotency-Key"] = idem
    payload = {
        "from": "NHL Agent <onboarding@resend.dev>",
        "to": [to],
        "subject": subject,
        "html": html_body,
        "text": plain,
    }
    if send_at:
        payload["scheduled_at"] = send_at
    r = requests.post(url, headers=headers, json=payload, timeout=30)
    if r.status_code == 409:
        print(f"[INFO] Report s klíčem {idem} už byl odeslán nebo naplánován ({r.text}), neposílám znovu.")
        return False
    if not r.ok and send_at:
        print(f"[WARN] Plánované odeslání selhalo ({r.text}), posílám hned.", file=sys.stderr)
        payload.pop("scheduled_at")
        if idem:
            headers["Idempotency-Key"] = f"{idem}-now"
        r = requests.post(url, headers=headers, json=payload, timeout=30)
        if r.status_code == 409:
            print(f"[INFO] Report už byl odeslán ({r.text}), neposílám znovu.")
            return False
    if not r.ok:
        print(r.text, file=sys.stderr)
    r.raise_for_status()
    return True


def log_quick_check(rows, rs, rg, ss, sg, lb, top_scorers, line_of_week, expect_line, html_body):
    """Rychlá kontrola běhu: sezóna v tabulce, žebříčky TOP 5 / TOP 3 a lajna týdne (stdout, varování na stderr)."""
    def say(msg, warn=False):
        print(msg, file=sys.stderr if warn else sys.stdout)

    filled = [r for r in rows if r.get("season") not in (None, "", "–")]
    empty = [r["name"] for r in rows if r.get("season") in (None, "", "–")]
    say(f"[CHECK] Sezóna v tabulce: {len(filled)}/{len(rows)} hráčů má vyplněnou sezónu.")
    if empty:
        say(f"[CHECK][WARN] Bez sezóny zůstali: {', '.join(empty)}", warn=True)
    sk_have = sum(1 for p in rs if _has_sk(ss.get(p.get("playerId"))))
    g_have = sum(1 for p in rg if _has_g(sg.get(p.get("playerId"))))
    say(f"[CHECK] Sezónní data v mapách: bruslaři {sk_have}/{len(rs)}, brankáři {g_have}/{len(rg)}.")

    if lb:
        ok_html = "TOP 5 v sezóně" in html_body
        say(f"[CHECK] TOP 5 body: {len(lb)} řádků, v HTML: {'ano' if ok_html else 'NE'}.")
        if not ok_html:
            say("[CHECK][WARN] TOP 5 je v datech, ale chybí v HTML.", warn=True)
    else:
        say("[CHECK][WARN] TOP 5 body je PRÁZDNÝ (chybí sezónní data hráčů).", warn=True)
    if top_scorers:
        ok_html = "TOP 3 v sezóně" in html_body
        say(f"[CHECK] TOP 3 střelci: {len(top_scorers)} řádků, v HTML: {'ano' if ok_html else 'NE'}.")
        if not ok_html:
            say("[CHECK][WARN] TOP 3 je v datech, ale chybí v HTML.", warn=True)
    else:
        say("[CHECK][WARN] TOP 3 střelci je PRÁZDNÝ (chybí sezónní data hráčů).", warn=True)

    if line_of_week:
        ok_html = "Nejlepší lajna týdne" in html_body
        say(f"[CHECK] Lajna týdne: vygenerována ({len(line_of_week.get('forwards', []))}F + "
            f"{len(line_of_week.get('defense', []))}D + {len(line_of_week.get('goalies', []))}G), v HTML: {'ano' if ok_html else 'NE'}.")
        if not ok_html:
            say("[CHECK][WARN] Lajna týdne je v datech, ale chybí v HTML.", warn=True)
    elif expect_line:
        say("[CHECK][WARN] Lajna týdne se NEVYGENEROVALA (sobota/WEEKLY=1, ale chybí historie za 7 dní).", warn=True)
    else:
        say("[CHECK] Lajna týdne: nevygenerována (není sobota ani WEEKLY=1), to je v pořádku.")


def log_extras_check(extras, roster_ok, had_state, html_body):
    def say(msg, warn=False):
        print(msg, file=sys.stderr if warn else sys.stdout)

    form = extras.get("form") or []
    say(f"[CHECK] Forma hráčů: {len(form)} řádků, v HTML: {'ano' if 'Forma hráčů' in html_body else 'ne'}.")
    if not form:
        say("[CHECK][WARN] Forma hráčů je prázdná (chybí historie zápasů, nebo nikdo nesplňuje kritéria).", warn=True)
    say(f"[CHECK] Pokročilé údaje v HTML: {'ano' if 'Pokročilé údaje' in html_body else 'ne (nikdo nehrál)'}.")
    if not had_state:
        say("[CHECK] Přesuny NHL/AHL: žádný uložený stav (první běh nebo se stav neukládá), přesuny se začnou hlásit od příště.")
    elif not roster_ok:
        say("[CHECK][WARN] Přesuny NHL/AHL: soupisky se nenačetly kompletně, přesuny tento den nehlásím.", warn=True)
    else:
        say(f"[CHECK] Přesuny NHL/AHL: {len(extras.get('moves') or [])} zobrazených změn.")
    n_sk, n_g = len(extras.get("ahl_sk") or []), len(extras.get("ahl_g") or [])
    say(f"[CHECK] AHL přehled: {n_sk} bruslařů, {n_g} brankářů, v HTML: {'ano' if 'AHL v kostce' in html_body else 'ne'}.")
    if not (n_sk or n_g):
        say("[CHECK][WARN] AHL přehled je prázdný (seznam prospektů nebo landing nic nevrátil).", warn=True)


def main():
    now = dt.datetime.now(PRAGUE)
    if os.environ.get("SCHEDULED_SEND") == "1" and (now.hour, now.minute) >= LATE_CUTOFF:
        print(f"Automatické spuštění je po {LATE_CUTOFF[0]}:{LATE_CUTOFF[1]:02d}, report by přišel pozdě, neposílám.")
        return
    if os.environ.get("FORCE") != "1" and now.hour != 6:
        print(f"V Praze je {now:%H:%M}, čekám na 6. hodinu, nic neposílám.")
        return
    game_date = os.environ.get("DATE") or (now - dt.timedelta(days=1)).strftime("%Y-%m-%d")
    next_date = (dt.date.fromisoformat(game_date) + dt.timedelta(days=1)).isoformat()
    prev_date = (dt.date.fromisoformat(game_date) - dt.timedelta(days=1)).isoformat()
    sid = season_id(game_date)

    if os.environ.get("SCHEDULED_SEND") == "1" and not os.environ.get("DATE"):
        target = now.replace(hour=SEND_HOUR, minute=SEND_MINUTE, second=0, microsecond=0)
        wait_for_data(game_date, target - dt.timedelta(minutes=WAIT_MARGIN_MIN))

    score, skaters, goalies, rs, rg, ss, sg, rt, fo = fetch(game_date)
    rtm = index_rt(rt)
    fom = index_rt(fo)
    games, cards, rows, not_played = build(game_date, score, skaters, goalies, rs, rg, ss, sg, rtm, fom)
    if not games:
        print(f"Na {game_date} se nehrálo, e-mail neposílám.")
        return

    natmap = {p["playerId"]: p.get("nationalityCode") for p in rs + rg}
    fullname = {p["playerId"]: nm(p.get("skaterFullName") or p.get("goalieFullName") or "") for p in rs + rg}
    live = live_rows(games, natmap, fullname, ss, sg)
    if live:
        rows.extend(live)
        sort_rows(rows)
        print(f"[INFO] Rozehrané zápasy: přidáno {len(live)} hráčů s průběžným stavem.")

    centers = [r for r in rows if r.get("pos") == "C"]
    missing = [r["name"] for r in centers if r["faceoffs"] == "–"]
    print(f"[INFO] Buly: report vrátil {len(fo)} řádků, centrů {len(centers)}, bez dat o bulech {len(missing)} {missing}")
    faceoffs_from_boxscore(rows)

    info = {
        p["playerId"]: {
            "name": nm(p.get("skaterFullName") or ""),
            "team": p.get("currentTeamAbbrev") or "",
            "nat": p.get("nationalityCode") or "",
            "pos": p.get("positionCode") or "",
        }
        for p in rs
    }
    goalie_info = {
        p["playerId"]: {
            "name": nm(p.get("goalieFullName") or ""),
            "team": p.get("currentTeamAbbrev") or "",
            "nat": p.get("nationalityCode") or "",
        }
        for p in rg
    }
    last_night = {p["playerId"]: (p.get("points") or 0, p.get("goals") or 0) for p in skaters}

    sk_hist = fetch_history(game_date, "skater/summary")
    rt_hist = fetch_history(game_date, "skater/realtime")
    g_hist = fetch_history(game_date, "goalie/summary")
    if not sk_hist and info:
        print("[WARN] Historie bruslařů ze stats API je prázdná, skládám ji z api-web game-log.", file=sys.stderr)
        sk_hist = gamelog_history(list(info), False, game_date, info)
    if not g_hist and goalie_info:
        print("[WARN] Historie brankářů ze stats API je prázdná, skládám ji z api-web game-log.", file=sys.stderr)
        g_hist = gamelog_history(list(goalie_info), True, game_date, goalie_info)
    merge_season_from_history(ss, sg, sk_hist, g_hist)
    ensure_season_stats(ss, sg, rs, rg, game_date)
    for r in rows:
        pid = r["p"].get("playerId")
        r["season"] = season_str(pid, r["goalie"], ss, sg)
    by_player = group_history(sk_hist)
    hist_r = rating_history(sk_hist, rt_hist, g_hist)
    for r in rows:
        r["ctx"] = rating_context(r["p"].get("playerId"), hist_r, game_date, r["rating"])

    if not_played:
        scr = scratch_names(games)
        for x in not_played:
            x["scratch"] = norm(x["raw"]) in scr

    young = young_players(rows, rs + rg, game_date, sid)
    career = career_map(game_date)
    mile = milestone_facts(ss, career, info, last_night)[:3]

    lb = leaderboard(ss, info, last_night)
    top_scorers = top_goalscorers(ss, info, top=3)
    form = form_facts(by_player, info, game_date) if by_player else []
    is_saturday_week = os.environ.get("WEEKLY") == "1" or now.weekday() == 5
    is_week = is_saturday_week or now.weekday() == 6
    wk = weekly(by_player, ss, info, game_date) if (is_week and by_player) else None
    line_of_week = best_line_of_week(by_player, g_hist, info, goalie_info, game_date) if (is_saturday_week and by_player) else None

    attach_headshots(line_of_week, game_date)

    late = late_games_report(prev_date, natmap, fullname)
    if late:
        print(f"[INFO] Pozdní zápasy z minulé noci: {len(late)} řádků.")

    upcoming = upcoming_players(next_date, rs, rg, now.date())
    for u in upcoming:
        for x in u["players"]:
            pid = x.get("pid")
            x["season"] = season_str(pid, x["goalie"], ss, sg) if pid else "–"
            gms = by_player.get(pid) or []
            if gms and not x["goalie"]:
                l5 = [g_.get("points") or 0 for g_ in gms[-5:]]
                x["form"] = f"posl. {len(l5)} z: {sum(l5)} b"

    extras = {}
    state = load_state()
    today_iso = now.date().isoformat()
    roster_ok, current_nhl, moves_all, ahl_state, ahl_ids = False, {}, [], state.get("prospects") or {}, []
    try:
        current_nhl, roster_ok = nhl_roster_snapshot()
        moves_all, moves_new = detect_moves(current_nhl, roster_ok, state, today_iso, sid)
        new_ids = {m["pid"] for m in moves_new}
        today_d = now.date()
        extras["moves"] = [{**m, "is_new": m["pid"] in new_ids} for m in moves_all
                           if (today_d - dt.date.fromisoformat(m["date"])).days <= MOVES_SHOW_DAYS]
        extras["badges"] = {m["pid"]: "nově v NHL" for m in moves_all if m["type"] == "up"}
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] Přesuny NHL/AHL se nepodařilo zjistit: {exc}", file=sys.stderr)
    try:
        sk_a, g_a, ahl_ids, ahl_state = ahl_overview(state, current_nhl, sid, today_iso)
        extras["ahl_sk"], extras["ahl_g"] = sk_a, g_a
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] AHL přehled se nepodařilo sestavit: {exc}", file=sys.stderr)
    try:
        extras["form"] = form_table(by_player, info, game_date) if by_player else []
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] Forma hráčů se nepodařila sestavit: {exc}", file=sys.stderr)
    paras, facts = article(game_date, games, cards, rows, not_played)
    facts = (mile + form + facts)[:8]
    stats = {
        "games": len(games),
        "goals": sum((g["awayTeam"].get("score") or 0) + (g["homeTeam"].get("score") or 0) for g in games),
        "points": sum(r["b"] for r in rows if not r["goalie"] and isinstance(r["b"], int)),
    }
    compact = compact_text(game_date, rows, upcoming, lb, top_scorers, line_of_week)
    html_body = to_html(game_date, paras, facts, cards, rows, upcoming, stats, lb, wk, young, not_played,
                        late, prev_date, top_scorers, line_of_week, extras)
    subject = f"🏒 NHL report — {cz_date(game_date)}"
    log_quick_check(rows, rs, rg, ss, sg, lb, top_scorers, line_of_week, is_saturday_week, html_body)
    log_extras_check(extras, roster_ok, bool(state.get("roster")), html_body)
    if os.environ.get("DRY_RUN") == "1":
        open("preview.html", "w", encoding="utf-8").write(html_body)
        print(compact)
        print("Náhled uložen do preview.html")
        return
    scheduled = os.environ.get("SCHEDULED_SEND") == "1"
    send_at = scheduled_time(dt.datetime.now(PRAGUE)) if scheduled else None
    idem = f"nhl-report-{game_date}" if scheduled else None
    sent = send_mail(subject, html_body, compact, send_at, idem)
    if sent and not os.environ.get("DATE") and current_nhl:
        save_state({"roster": ({str(k): v for k, v in current_nhl.items()} if roster_ok else (state.get("roster") or {})),
                    "moves": moves_all, "prospects": ahl_state, "ahl_ids": ahl_ids, "updated": today_iso})
    if not sent:
        print("Report pro tento den už byl dříve odeslán nebo naplánován, nic dalšího se neposílá.")
    else:
        print(f"E-mail naplánován na {send_at}." if send_at else "E-mail odeslán.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        try:
            send_mail("⚠️ NHL report se nepodařilo sestavit",
                      f"<p>Report spadl na chybě: {_html.escape(str(exc))}</p>",
                      f"Report spadl na chybě: {exc}")
        except Exception as exc2:
            print(f"[ERROR] e-mail o chybě selhal: {exc2}", file=sys.stderr)
        raise
