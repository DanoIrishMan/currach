"""Currach: a daily Irish trivia voyage. Standard library only."""
import datetime as dt
import glob
import hashlib
import hmac
import http.cookies
import json
import os
import random
import re
import secrets
import shutil
import sqlite3
import threading
import time
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ROOT = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(ROOT, "static")
QFILE = os.path.join(ROOT, "questions.json")
DATA = os.environ.get("CURRACH_DATA", os.path.join(ROOT, "data"))
PORT = int(os.environ.get("PORT", "8090"))
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
LAUNCH = dt.date(2026, 12, 29)
SECONDS = 25
SESSION_SECONDS = 7 * 24 * 3600
PLAYER_SESSION_SECONDS = 90 * 24 * 3600

TIERS = {
    1: {"name": "Herring Gull", "emoji": "🐦", "km": 10, "odds": "1 in 5 players or more"},
    2: {"name": "Grey Seal", "emoji": "🦭", "km": 25, "odds": "about 1 in 10"},
    3: {"name": "Mackerel", "emoji": "🐟", "km": 40, "odds": "about 1 in 15"},
    4: {"name": "Bottlenose Dolphin", "emoji": "🐬", "km": 55, "odds": "about 1 in 30"},
    5: {"name": "Basking Shark", "emoji": "🦈", "km": 75, "odds": "about 1 in 100"},
    6: {"name": "Humpback Whale", "emoji": "🐋", "km": 100, "odds": "fewer than 1 in 200"},
}

CATEGORIES = [
    ("life", "Irish life"),
    ("geo", "Geography"),
    ("music", "Music & entertainment"),
    ("history", "History"),
    ("sport", "Sport"),
    ("culture", "Culture & language"),
    ("general", "General knowledge"),
]
CAT_NAMES = dict(CATEGORIES)

MARKS = [0, 120, 280, 450, 700]
ROUTES = [  # Monday .. Sunday
    ("The Kingdom Coast", ["Dingle Harbour", "Blasket Islands", "Skellig Michael", "Valentia Island", "Dursey Island"]),
    ("The Rebel Coast", ["Cobh", "Old Head of Kinsale", "Cape Clear", "Fastnet Rock", "Mizen Head"]),
    ("The Western Isles", ["Galway Bay", "Aran Islands", "Inishbofin", "Clare Island", "Achill Island"]),
    ("The Northern Passage", ["Lough Swilly", "Tory Island", "Malin Head", "Rathlin Island", "Giant's Causeway"]),
    ("The Irish Sea", ["Dublin Bay", "Ireland's Eye", "Lambay Island", "Carlingford Lough", "Strangford Lough"]),
    ("The Sunny South East", ["Waterford Harbour", "Hook Head", "Saltee Islands", "Tuskar Rock", "Wicklow Head"]),
    ("Out to the Atlantic", ["Killybegs", "Slieve League", "Arranmore", "Inishtrahull", "Rockall"]),
]

SUBS = {"st": "saint", "mt": "mount", "&": "and"}
ANSWER_RE = re.compile(r"^(.+):([1-6])$")


def tokens(text, optional=()):
    s = unicodedata.normalize("NFKD", text)
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = s.replace("&", " and ")
    s = re.sub(r"[’'`´]", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).split()
    s = [SUBS.get(t, t) for t in s]
    kept = [t for t in s if t not in optional and t != "the"]
    return kept or s


def key(text, optional=()):
    return "".join(tokens(text, optional))


def edit_distance(a, b, limit):
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        if min(cur) > limit:
            return limit + 1
        prev = cur
    return prev[-1]


class Question:
    def __init__(self, cat, raw):
        self.raw = raw
        self.cat = cat
        self.id = raw.get("id", "")
        self.retired = bool(raw.get("retired"))
        self.prompt = raw["q"]
        self.note = raw.get("note", "")
        self.people = raw.get("people", False)
        self.optional = set(raw.get("opt", []))
        self.answers = []
        self.keys = {}
        self.surnames = {}
        self.warnings = []
        for i, entry in enumerate(raw["a"]):
            m = ANSWER_RE.match(entry.strip())
            if not m:
                raise ValueError(f"Answer line needs a tier from 1 to 6 at the end, like 'Name:3': {entry}")
            names = [n.strip() for n in m.group(1).split("|") if n.strip()]
            if not names:
                raise ValueError(f"Answer line has no name: {entry}")
            self.answers.append({"name": names[0], "tier": int(m.group(2))})
            for n in names:
                k = key(n, self.optional)
                if k in self.keys and self.keys[k] != i:
                    self.warnings.append(f"'{n}' matches the same text as '{self.answers[self.keys[k]]['name']}'")
                self.keys.setdefault(k, i)
                toks = [t for t in tokens(n, self.optional) if t not in ("jr", "jnr", "snr", "sr")]
                if self.people and len(toks) > 1:
                    self.surnames.setdefault(toks[-1], set()).add(i)
        self.misses = {key(k, self.optional): v for k, v in raw.get("miss", {}).items()}

    def check(self, text):
        k = key(text, self.optional)
        if not k:
            return {"status": "empty"}
        if k in self.keys:
            return {"status": "correct", "index": self.keys[k]}
        if k in self.misses:
            return {"status": "nearmiss", "reason": self.misses[k]}
        if self.people and k in self.surnames:
            found = self.surnames[k]
            if len(found) == 1:
                return {"status": "correct", "index": next(iter(found))}
            return {"status": "ambiguous", "reason": "More than one person on the list has that surname. Add a first name."}
        if len(k) >= 4:
            limit = 1 if len(k) < 8 else 2
            scored = []
            for cand, idx in self.keys.items():
                d = edit_distance(k, cand, limit)
                if d <= limit:
                    scored.append((d, idx))
            seen, options = set(), []
            for _, idx in sorted(scored):
                if idx not in seen:
                    seen.add(idx)
                    options.append(self.answers[idx]["name"])
            if options:
                return {"status": "suggest", "options": options[:3]}
        return {"status": "wrong"}


# ---------- Question bank ----------

BANK_LOCK = threading.RLock()


def dump_bank(raw):
    cats = [c for c, _ in CATEGORIES]
    out = ["{"]
    for ci, cat in enumerate(cats):
        qs = raw.get(cat, [])
        out.append(f"{json.dumps(cat)}: [")
        for qi, q in enumerate(qs):
            out.append(" " + json.dumps(q, ensure_ascii=False) + ("," if qi < len(qs) - 1 else ""))
        out.append("]" + ("," if ci < len(cats) - 1 else ""))
    out.append("}")
    return "\n".join(out) + "\n"


def write_bank(raw):
    backups = os.path.join(DATA, "backups")
    os.makedirs(backups, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    shutil.copyfile(QFILE, os.path.join(backups, f"questions-{stamp}.json"))
    for old in sorted(glob.glob(os.path.join(backups, "questions-*.json")))[:-50]:
        os.remove(old)
    text = dump_bank(raw)
    json.loads(text)
    # Written in place: questions.json is a single-file bind mount, so it can't be replaced by rename.
    with open(QFILE, "w", encoding="utf-8") as f:
        f.write(text)


def load_raw():
    with open(QFILE, encoding="utf-8") as f:
        raw = json.load(f)
    changed = False
    for cat, _ in CATEGORIES:
        qs = raw.setdefault(cat, [])
        used = {q.get("id") for q in qs}
        n = 1
        for q in qs:
            if not q.get("id"):
                while f"{cat}-{n:03d}" in used:
                    n += 1
                q["id"] = f"{cat}-{n:03d}"
                used.add(q["id"])
                changed = True
    return raw, changed


def build(raw):
    bank = {cat: [Question(cat, q) for q in raw[cat]] for cat, _ in CATEGORIES}
    by_id = {q.id: q for qs in bank.values() for q in qs}
    return bank, by_id


os.makedirs(DATA, exist_ok=True)
RAW, _ids_added = load_raw()
BANK, BY_ID = build(RAW)


# ---------- Time ----------

def ireland_now():
    now = dt.datetime.now(dt.timezone.utc)

    def last_sunday(month):
        d = dt.date(now.year, month, 31)
        while d.weekday() != 6:
            d -= dt.timedelta(days=1)
        return dt.datetime.combine(d, dt.time(1), tzinfo=dt.timezone.utc)

    summer = last_sunday(3) <= now < last_sunday(10)
    return now + dt.timedelta(hours=1 if summer else 0)


def today_number():
    return (ireland_now().date() - LAUNCH).days + 1


def seconds_to_reset():
    now = ireland_now()
    midnight = dt.datetime.combine(now.date() + dt.timedelta(days=1), dt.time(0), tzinfo=now.tzinfo)
    return int((midnight - now).total_seconds())


def day_date(n):
    return LAUNCH + dt.timedelta(days=n - 1)


# ---------- Database ----------

DB_LOCK = threading.Lock()
DB = sqlite3.connect(os.path.join(DATA, "currach.db"), check_same_thread=False)


def db(sql, args=(), write=False, many=False):
    with DB_LOCK:
        cur = DB.executemany(sql, args) if many else DB.execute(sql, args)
        rows = cur.fetchall()
        if write:
            DB.commit()
        return rows


db("CREATE TABLE IF NOT EXISTS schedule (day INTEGER, slot INTEGER, qid TEXT, PRIMARY KEY (day, slot))", write=True)
db("CREATE TABLE IF NOT EXISTS guesses (day INTEGER, slot INTEGER, qid TEXT, gkey TEXT, text TEXT, count INTEGER,"
   " PRIMARY KEY (day, slot, gkey))", write=True)

SCHEDULE = {}
for _d, _s, _q in db("SELECT day, slot, qid FROM schedule ORDER BY day, slot"):
    SCHEDULE.setdefault(_d, [None] * 7)[_s] = _q


def legacy_ids(n):
    """The original rotation, used to keep days already played before scheduling was stored."""
    ids = []
    for cat, _ in CATEGORIES:
        pool = BANK[cat]
        cycle, pos = divmod(n - 1, len(pool))
        order = list(range(len(pool)))
        random.Random(f"currach-{cat}-{cycle}").shuffle(order)
        ids.append(pool[order[pos]].id)
    return ids


def pick_ids(n):
    last = {}
    for d, qids in SCHEDULE.items():
        if d < n:
            for q in qids:
                last[q] = max(last.get(q, 0), d)
    ids = []
    for cat, _ in CATEGORIES:
        pool = [q for q in BANK[cat] if not q.retired]
        pool.sort(key=lambda q: (last.get(q.id, 0), random.Random(f"{n}-{q.id}").random()))
        ids.append(pool[0].id)
    return ids


def store_schedule(n, ids):
    SCHEDULE[n] = ids
    db("INSERT OR REPLACE INTO schedule VALUES (?,?,?)", [(n, i, q) for i, q in enumerate(ids)], write=True, many=True)


def ensure_schedule(n):
    with BANK_LOCK:
        d = max(SCHEDULE, default=0)
        while d < n:
            d += 1
            store_schedule(d, pick_ids(d))


if not SCHEDULE:
    for _n in range(1, today_number() + 1):
        store_schedule(_n, legacy_ids(_n))

if _ids_added:
    write_bank(RAW)

_cols = [r[1] for r in db("PRAGMA table_info(plays)")]
if _cols and "qid" not in _cols:
    _old = db("SELECT day, slot, player, answer, ts FROM plays")
    db("ALTER TABLE plays RENAME TO plays_v1", write=True)
db("CREATE TABLE IF NOT EXISTS plays (day INTEGER, slot INTEGER, player TEXT, qid TEXT, answer TEXT,"
   " tier INTEGER, km INTEGER, ts INTEGER, PRIMARY KEY (day, slot, player))", write=True)
if _cols and "qid" not in _cols:
    _rows = []
    for _d, _s, _p, _a, _t in _old:
        _q = BY_ID[SCHEDULE[_d][_s]]
        if _a is not None and _a >= 0:
            _ans = _q.answers[_a]
            _rows.append((_d, _s, _p, _q.id, _ans["name"], _ans["tier"], TIERS[_ans["tier"]]["km"], _t))
        else:
            _rows.append((_d, _s, _p, _q.id, None, 0, 0, _t))
    db("INSERT OR IGNORE INTO plays VALUES (?,?,?,?,?,?,?,?)", _rows, write=True, many=True)

db("CREATE TABLE IF NOT EXISTS players (id TEXT PRIMARY KEY, name TEXT, created INTEGER)", write=True)
db("CREATE TABLE IF NOT EXISTS leagues (code TEXT PRIMARY KEY, name TEXT, owner TEXT, created INTEGER)", write=True)
db("CREATE TABLE IF NOT EXISTS league_members (code TEXT, player TEXT, joined INTEGER, PRIMARY KEY (code, player))", write=True)
db("CREATE TABLE IF NOT EXISTS admins (username TEXT PRIMARY KEY, salt TEXT, pw TEXT, created INTEGER)", write=True)
db("CREATE TABLE IF NOT EXISTS accounts (email TEXT PRIMARY KEY, player TEXT UNIQUE, salt TEXT, pw TEXT, created INTEGER)", write=True)
db("CREATE TABLE IF NOT EXISTS player_sessions (token TEXT PRIMARY KEY, player TEXT, exp INTEGER)", write=True)
db("CREATE TABLE IF NOT EXISTS suggestions (id INTEGER PRIMARY KEY AUTOINCREMENT, player TEXT, name TEXT,"
   " text TEXT, category TEXT, created INTEGER, status TEXT)", write=True)


def questions_for(n):
    ensure_schedule(n)
    with BANK_LOCK:
        return [BY_ID[q] for q in SCHEDULE[n]]


# ---------- Public API ----------

def day_payload(n):
    date = day_date(n)
    name, stops = ROUTES[date.weekday()]
    return {
        "day": n,
        "date": date.isoformat(),
        "today": today_number(),
        "nextReset": seconds_to_reset(),
        "seconds": SECONDS,
        "route": {"name": name, "stops": stops, "marks": MARKS},
        "tiers": TIERS,
        "questions": [
            {"slot": i, "cat": q.cat, "category": CAT_NAMES[q.cat], "prompt": q.prompt, "note": q.note}
            for i, q in enumerate(questions_for(n))
        ],
    }


def play_info(row):
    if row is None or row[0] is None:
        return {"status": "miss"}
    answer, tier, km = row
    return {"status": "correct", "answer": answer, "tier": tier, "km": km}


PLAYER_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")


def valid_day(n):
    return isinstance(n, int) and 1 <= n <= today_number()


def my_play(n, slot, player):
    rows = db("SELECT answer, tier, km FROM plays WHERE day=? AND slot=? AND player=?", (n, slot, player))
    return rows[0] if rows else None


def handle_guess(body):
    n, slot, player = body.get("day"), body.get("slot"), body.get("player", "")
    text = str(body.get("text", ""))[:80]
    if not valid_day(n) or slot not in range(7) or not PLAYER_RE.match(player):
        return 400, {"error": "bad request"}
    q = questions_for(n)[slot]
    result = q.check(text)
    # Keep every rejected guess, including spelling suggestions, so admin can add the ones that should count.
    if result["status"] in ("wrong", "nearmiss", "suggest", "ambiguous") and key(text, q.optional):
        db("INSERT INTO guesses VALUES (?,?,?,?,?,1) ON CONFLICT(day, slot, gkey) DO UPDATE SET count = count + 1",
           (n, slot, q.id, key(text, q.optional), text.strip()), write=True)
    prior = my_play(n, slot, player)
    if prior:
        return 200, {**play_info(prior), "locked": True}
    if result["status"] != "correct":
        return 200, result
    a = q.answers[result["index"]]
    km = TIERS[a["tier"]]["km"]
    db("INSERT OR IGNORE INTO plays VALUES (?,?,?,?,?,?,?,?)",
       (n, slot, player, q.id, a["name"], a["tier"], km, int(time.time())), write=True)
    return 200, play_info(my_play(n, slot, player))


def handle_miss(body):
    n, slot, player = body.get("day"), body.get("slot"), body.get("player", "")
    if not valid_day(n) or slot not in range(7) or not PLAYER_RE.match(player):
        return 400, {"error": "bad request"}
    q = questions_for(n)[slot]
    db("INSERT OR IGNORE INTO plays VALUES (?,?,?,?,?,?,?,?)",
       (n, slot, player, q.id, None, 0, 0, int(time.time())), write=True)
    return 200, play_info(my_play(n, slot, player))


def answer_counts(n, slot, q):
    counts = {}
    missed = 0
    for answer, tier, count in db(
            "SELECT answer, MAX(tier), COUNT(*) FROM plays WHERE day=? AND slot=? GROUP BY answer", (n, slot)):
        if answer is None:
            missed = count
        else:
            counts[answer] = (tier, count)
    answers = [{"name": a["name"], "tier": a["tier"], "count": counts.pop(a["name"], (0, 0))[1]} for a in q.answers]
    answers += [{"name": name, "tier": tier, "count": count} for name, (tier, count) in counts.items()]
    answers.sort(key=lambda a: (-a["count"], a["tier"], a["name"]))
    players = sum(a["count"] for a in answers) + missed
    return answers, missed, players


def handle_results(n, player):
    if not valid_day(n) or not PLAYER_RE.match(player or ""):
        return 400, {"error": "bad request"}
    mine = {s: (a, t, k) for s, a, t, k in db("SELECT slot, answer, tier, km FROM plays WHERE day=? AND player=?", (n, player))}
    if n == today_number() and len(mine) < 7:
        return 403, {"error": "Finish today's voyage first."}
    out = []
    for slot, q in enumerate(questions_for(n)):
        answers, missed, players = answer_counts(n, slot, q)
        out.append({
            "slot": slot,
            "prompt": q.prompt,
            "players": players,
            "missed": missed,
            "yours": play_info(mine[slot]) if slot in mine else None,
            "answers": answers,
        })
    return 200, {"day": n, "results": out, "spread": day_spread(n, player)}


def day_spread(n, player):
    scores = []
    mine = None
    for pid, km, count in db(
            "SELECT player, SUM(km), COUNT(*) FROM plays WHERE day=? GROUP BY player", (n,)):
        if count == 7:
            scores.append(km)
            if pid == player:
                mine = km
    if mine is None or not scores:
        return {"players": len(scores), "betterThan": None, "scores": scores}
    below = sum(1 for km in scores if km < mine)
    return {"players": len(scores), "betterThan": round(100 * below / len(scores)), "scores": scores}


def handle_suggest(body):
    pid = body.get("player", "")
    text = re.sub(r"\s+", " ", str(body.get("text", ""))).strip()
    category = str(body.get("category", "")).strip()
    day = body.get("day")
    if not PLAYER_RE.match(pid) or not valid_day(day):
        return 400, {"error": "bad request"}
    if not player_name(pid):
        return 400, {"error": "Pick a name first."}
    played = db("SELECT COUNT(*) FROM plays WHERE day=? AND player=?", (day, pid))[0][0]
    if played < 7:
        return 400, {"error": "Finish the voyage before suggesting a question."}
    if not 8 <= len(text) <= 180:
        return 400, {"error": "Suggestions need 8 to 180 characters."}
    if category and category not in CAT_NAMES:
        return 400, {"error": "Pick a category, or leave it blank."}
    recent = db("SELECT COUNT(*) FROM suggestions WHERE player=? AND created>?",
                (pid, int(time.time()) - 86400))[0][0]
    if recent >= 5:
        return 400, {"error": "That's enough suggestions for today."}
    db("INSERT INTO suggestions (player, name, text, category, created, status) VALUES (?,?,?,?,?,?)",
       (pid, player_name(pid), text, category, int(time.time()), "open"), write=True)
    return 200, {"ok": True}


def admin_suggestions():
    rows = db("SELECT id, name, text, category, created, status FROM suggestions ORDER BY id DESC")
    return 200, {"suggestions": [
        {"id": i, "name": n, "text": t, "category": CAT_NAMES.get(c, ""), "created": ts, "status": st}
        for i, n, t, c, ts, st in rows
    ]}


def admin_suggestion_status(body):
    sid, action = body.get("id"), body.get("action")
    if not db("SELECT 1 FROM suggestions WHERE id=?", (sid,)):
        return 404, {"error": "No such suggestion."}
    if action == "dismiss":
        db("UPDATE suggestions SET status=? WHERE id=?", ("dismissed", sid), write=True)
    elif action == "restore":
        db("UPDATE suggestions SET status=? WHERE id=?", ("open", sid), write=True)
    else:
        return 400, {"error": "Unknown action."}
    return 200, {"ok": True}


def handle_archive():
    today = today_number()
    days = []
    for n in range(today, 0, -1):
        date = day_date(n)
        days.append({"day": n, "date": date.isoformat(), "route": ROUTES[date.weekday()][0]})
    return 200, {"today": today, "days": days}


# ---------- Players and leagues ----------

NAME_RE = re.compile(r"^[\w .'\-]{2,24}$", re.UNICODE)
LEAGUE_NAME_RE = re.compile(r"^[\w .'\-&!]{2,32}$", re.UNICODE)
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
MAX_LEAGUES = 20
MAX_MEMBERS = 50


def clean_name(text, pattern=NAME_RE):
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if not pattern.fullmatch(s):
        return None
    if s.lower() in {"admin", "currach"}:
        return None
    return s


def player_name(pid):
    rows = db("SELECT name FROM players WHERE id=?", (pid,))
    return rows[0][0] if rows else None


def handle_me(pid):
    if not PLAYER_RE.match(pid or ""):
        return 400, {"error": "bad request"}
    return 200, {"name": player_name(pid)}


def handle_set_name(body):
    pid = body.get("player", "")
    name = clean_name(body.get("name"))
    if not PLAYER_RE.match(pid):
        return 400, {"error": "bad request"}
    if not name:
        return 400, {"error": "Use 2 to 24 letters, numbers or spaces."}
    clash = db(
        "SELECT 1 FROM league_members mine JOIN league_members other ON other.code=mine.code"
        " JOIN players p ON p.id=other.player WHERE mine.player=? AND other.player<>? AND lower(p.name)=lower(?)",
        (pid, pid, name))
    if clash:
        return 400, {"error": "Someone in one of your leagues already uses that name."}
    db("INSERT INTO players (id, name, created) VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name",
       (pid, name, int(time.time())), write=True)
    return 200, {"name": name}


def handle_progress(n, player):
    if not valid_day(n) or not PLAYER_RE.match(player or ""):
        return 400, {"error": "bad request"}
    plays = []
    for slot, answer, tier, km in db(
            "SELECT slot, answer, tier, km FROM plays WHERE day=? AND player=? ORDER BY slot", (n, player)):
        plays.append({"slot": slot, **play_info((answer, tier, km))})
    return 200, {"day": n, "plays": plays}


def handle_stats(player):
    if not PLAYER_RE.match(player or ""):
        return 400, {"error": "bad request"}
    scores = {}
    for day, km, ts, n in db(
            "SELECT day, SUM(km), MAX(ts), COUNT(*) FROM plays WHERE player=? GROUP BY day", (player,)):
        if n == 7 and ireland_date_of(ts) == day_date(day):
            scores[str(day)] = km
    return 200, {"scores": scores}


def ireland_date_of(ts):
    utc = dt.datetime.fromtimestamp(ts, dt.timezone.utc)

    def last_sunday(month):
        d = dt.date(utc.year, month, 31)
        while d.weekday() != 6:
            d -= dt.timedelta(days=1)
        return dt.datetime.combine(d, dt.time(1), tzinfo=dt.timezone.utc)

    summer = last_sunday(3) <= utc < last_sunday(10)
    return (utc + dt.timedelta(hours=1 if summer else 0)).date()


def finished_scores(days):
    """day -> {player: km} for voyages finished on the day they belong to."""
    if not days:
        return {}
    marks = ",".join("?" * len(days))
    out = {d: {} for d in days}
    for day, player, km, ts, n in db(
            f"SELECT day, player, SUM(km), MAX(ts), COUNT(*) FROM plays WHERE day IN ({marks})"
            " GROUP BY day, player", days):
        if n == 7 and ireland_date_of(ts) == day_date(day):
            out[day][player] = km
    return out


def period_days(period):
    today = ireland_now().date()
    if period == "day":
        start = today
    elif period == "week":
        start = today - dt.timedelta(days=today.weekday())
    elif period == "month":
        start = today.replace(day=1)
    else:
        return None
    days = []
    d = start
    while d <= today:
        n = (d - LAUNCH).days + 1
        if n >= 1:
            days.append(n)
        d += dt.timedelta(days=1)
    return days


def new_code():
    for _ in range(20):
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
        if not db("SELECT 1 FROM leagues WHERE code=?", (code,)):
            return code
    raise RuntimeError("could not make a league code")


def member_of(code, pid):
    return bool(db("SELECT 1 FROM league_members WHERE code=? AND player=?", (code, pid)))


def league_list(pid):
    rows = db(
        "SELECT l.code, l.name, l.owner, (SELECT COUNT(*) FROM league_members m2 WHERE m2.code=l.code)"
        " FROM league_members m JOIN leagues l ON l.code=m.code WHERE m.player=? ORDER BY m.joined", (pid,))
    return [{"code": c, "name": n, "owner": o == pid, "members": k} for c, n, o, k in rows]


def handle_leagues(pid):
    if not PLAYER_RE.match(pid or ""):
        return 400, {"error": "bad request"}
    return 200, {"name": player_name(pid), "leagues": league_list(pid)}


def handle_create_league(body):
    pid = body.get("player", "")
    name = clean_name(body.get("name"), LEAGUE_NAME_RE)
    if not PLAYER_RE.match(pid):
        return 400, {"error": "bad request"}
    if not player_name(pid):
        return 400, {"error": "Pick a name first."}
    if not name:
        return 400, {"error": "League names are 2 to 32 letters, numbers or spaces."}
    if len(league_list(pid)) >= MAX_LEAGUES:
        return 400, {"error": "You're already in 20 leagues."}
    code = new_code()
    now = int(time.time())
    db("INSERT INTO leagues VALUES (?,?,?,?)", (code, name, pid, now), write=True)
    db("INSERT INTO league_members VALUES (?,?,?)", (code, pid, now), write=True)
    return 200, {"code": code, "name": name}


def handle_join_league(body):
    pid = body.get("player", "")
    code = str(body.get("code", "")).strip().upper()
    if not PLAYER_RE.match(pid):
        return 400, {"error": "bad request"}
    if not player_name(pid):
        return 400, {"error": "Pick a name first."}
    league = db("SELECT name FROM leagues WHERE code=?", (code,))
    if not league:
        return 404, {"error": "No league with that code."}
    if member_of(code, pid):
        return 200, {"code": code, "name": league[0][0], "already": True}
    if len(league_list(pid)) >= MAX_LEAGUES:
        return 400, {"error": "You're already in 20 leagues."}
    count = db("SELECT COUNT(*) FROM league_members WHERE code=?", (code,))[0][0]
    if count >= MAX_MEMBERS:
        return 400, {"error": "That league is full."}
    taken = {n.lower() for (n,) in db(
        "SELECT p.name FROM league_members m JOIN players p ON p.id=m.player WHERE m.code=?", (code,))}
    if player_name(pid).lower() in taken:
        return 400, {"error": "Someone in that league already uses your name. Change yours first."}
    db("INSERT INTO league_members VALUES (?,?,?)", (code, pid, int(time.time())), write=True)
    return 200, {"code": code, "name": league[0][0]}


def handle_leave_league(body):
    pid = body.get("player", "")
    code = str(body.get("code", "")).strip().upper()
    if not PLAYER_RE.match(pid) or not member_of(code, pid):
        return 400, {"error": "You're not in that league."}
    db("DELETE FROM league_members WHERE code=? AND player=?", (code, pid), write=True)
    left = db("SELECT player FROM league_members WHERE code=? ORDER BY joined", (code,))
    if not left:
        db("DELETE FROM leagues WHERE code=?", (code,), write=True)
    else:
        owner = db("SELECT owner FROM leagues WHERE code=?", (code,))
        if owner and owner[0][0] == pid:
            db("UPDATE leagues SET owner=? WHERE code=?", (left[0][0], code), write=True)
    return 200, {"ok": True}


def handle_league(code, pid, period):
    code = (code or "").upper()
    if not PLAYER_RE.match(pid or ""):
        return 400, {"error": "bad request"}
    league = db("SELECT name, owner FROM leagues WHERE code=?", (code,))
    if not league:
        return 404, {"error": "No league with that code."}
    if not member_of(code, pid):
        return 403, {"error": "Join the league to see its table."}
    days = period_days(period)
    if days is None:
        return 400, {"error": "Pick today, this week or this month."}
    today = today_number()
    viewer_done = pid in finished_scores([today]).get(today, {})
    # Today's scores stay hidden until the viewer has finished, so the day can't be spoiled.
    scored_days = [d for d in days if d != today or viewer_done]
    scores = finished_scores(scored_days)
    members = db(
        "SELECT m.player, p.name FROM league_members m JOIN players p ON p.id=m.player WHERE m.code=? ORDER BY m.joined",
        (code,))
    wins = {p: 0 for p, _ in members}
    for day_scores in scores.values():
        in_league = {p: km for p, km in day_scores.items() if p in wins}
        if len(in_league) < 2:
            continue
        best = max(in_league.values())
        for p, km in in_league.items():
            if km == best:
                wins[p] += 1
    rows = []
    questions = questions_for(today) if viewer_done else []
    for p, name in members:
        played = sum(1 for d in scored_days if p in scores.get(d, {}))
        km = sum(scores.get(d, {}).get(p, 0) for d in scored_days)
        today_km = scores.get(today, {}).get(p) if viewer_done else None
        row = {"name": name, "you": p == pid, "km": km, "played": played,
               "wins": wins[p], "todayKm": today_km}
        if viewer_done:
            given = {s: (a, t, k) for s, a, t, k in db(
                "SELECT slot, answer, tier, km FROM plays WHERE day=? AND player=?", (today, p))}
            if len(given) == 7 and ireland_date_of(db(
                    "SELECT MAX(ts) FROM plays WHERE day=? AND player=?", (today, p))[0][0]) == day_date(today):
                row["answers"] = [
                    {"prompt": questions[s].prompt,
                     "answer": given[s][0],
                     "tier": given[s][1],
                     "km": given[s][2]}
                    for s in range(7)
                ]
            else:
                row["answers"] = None
        rows.append(row)
    rows.sort(key=lambda r: (-r["km"], -r["wins"], r["name"].lower()))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return 200, {
        "code": code,
        "name": league[0][0],
        "owner": league[0][1] == pid,
        "period": period,
        "todayHidden": not viewer_done and today in days,
        "rows": rows,
    }


# ---------- Player accounts ----------

EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")
PLAYER_FAILED = {}


def clean_email(text):
    email = str(text or "").strip().lower()
    if not EMAIL_RE.fullmatch(email) or len(email) > 120:
        return None
    return email


def account_for_player(pid):
    rows = db("SELECT email FROM accounts WHERE player=?", (pid,))
    return rows[0][0] if rows else None


def new_player_session(pid):
    token = secrets.token_urlsafe(32)
    exp = int(time.time()) + PLAYER_SESSION_SECONDS
    db("DELETE FROM player_sessions WHERE exp<?", (int(time.time()),), write=True)
    db("INSERT INTO player_sessions VALUES (?,?,?)", (token, pid, exp), write=True)
    return token


def player_from_token(token):
    if not token:
        return None
    rows = db("SELECT player, exp FROM player_sessions WHERE token=?", (token,))
    if not rows or rows[0][1] < time.time():
        if rows:
            db("DELETE FROM player_sessions WHERE token=?", (token,), write=True)
        return None
    return rows[0][0]


def account_payload(pid):
    email = account_for_player(pid) if pid else None
    return {
        "signedIn": bool(email),
        "email": email,
        "player": pid if email else None,
        "name": player_name(pid) if email else None,
    }


def too_many_attempts(bucket, ip):
    now = time.time()
    recent = [t for t in bucket.get(ip, []) if now - t < 900]
    bucket[ip] = recent
    return len(recent) >= 8


def note_failure(bucket, ip):
    bucket.setdefault(ip, []).append(time.time())


def handle_account_register(body, ip):
    if too_many_attempts(PLAYER_FAILED, ip):
        return 429, {"error": "Too many attempts. Try again in 15 minutes."}, None
    pid = body.get("player", "")
    email = clean_email(body.get("email"))
    password = str(body.get("password", ""))
    if not PLAYER_RE.match(pid):
        return 400, {"error": "bad request"}, None
    if not player_name(pid):
        return 400, {"error": "Pick a name first."}, None
    if not email:
        return 400, {"error": "Enter a valid email address."}, None
    if not password_ok(password):
        return 400, {"error": "Passwords need at least 8 characters."}, None
    if account_for_player(pid):
        return 400, {"error": "This player already has an account. Sign in instead."}, None
    if db("SELECT 1 FROM accounts WHERE email=?", (email,)):
        return 400, {"error": "That email already has an account. Sign in instead."}, None
    salt, digest = hash_password(password)
    db("INSERT INTO accounts VALUES (?,?,?,?,?)", (email, pid, salt, digest, int(time.time())), write=True)
    return 200, account_payload(pid), new_player_session(pid)


def handle_account_login(body, ip):
    if too_many_attempts(PLAYER_FAILED, ip):
        return 429, {"error": "Too many attempts. Try again in 15 minutes."}, None
    email = clean_email(body.get("email"))
    password = str(body.get("password", ""))
    row = db("SELECT player, salt, pw FROM accounts WHERE email=?", (email,)) if email else None
    ok = False
    if row:
        _, digest = hash_password(password, row[0][1])
        ok = hmac.compare_digest(digest, row[0][2])
    if not ok:
        note_failure(PLAYER_FAILED, ip)
        return 401, {"error": "Wrong email or password."}, None
    pid = row[0][0]
    return 200, account_payload(pid), new_player_session(pid)


def handle_account_logout(token):
    if token:
        db("DELETE FROM player_sessions WHERE token=?", (token,), write=True)
    return 200, {"ok": True}


def handle_account_password(body, pid):
    if not pid or not account_for_player(pid):
        return 401, {"error": "Sign in first."}
    current = str(body.get("current", ""))
    new = str(body.get("password", ""))
    if not password_ok(new):
        return 400, {"error": "Passwords need at least 8 characters."}
    row = db("SELECT salt, pw FROM accounts WHERE player=?", (pid,))
    _, digest = hash_password(current, row[0][0])
    if not hmac.compare_digest(digest, row[0][1]):
        return 401, {"error": "Current password is wrong."}
    salt, digest = hash_password(new)
    db("UPDATE accounts SET salt=?, pw=? WHERE player=?", (salt, digest, pid), write=True)
    return 200, {"ok": True}


# ---------- Admin ----------

SESSIONS = {}
FAILED_LOGINS = {}
ADMIN_USER_RE = re.compile(r"^[A-Za-z0-9._-]{2,24}$")
PBKDF_ROUNDS = 200_000


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), PBKDF_ROUNDS).hex()
    return salt, digest


def password_ok(password):
    return isinstance(password, str) and 8 <= len(password) <= 72


def seed_owner():
    if db("SELECT 1 FROM admins LIMIT 1") or not ADMIN_PASSWORD:
        return
    salt, digest = hash_password(ADMIN_PASSWORD)
    db("INSERT INTO admins VALUES (?,?,?,?)", ("admin", salt, digest, int(time.time())), write=True)


def admin_login(body, ip):
    now = time.time()
    recent = [t for t in FAILED_LOGINS.get(ip, []) if now - t < 900]
    FAILED_LOGINS[ip] = recent
    if len(recent) >= 5:
        return 429, {"error": "Too many attempts. Try again in 15 minutes."}, None
    username = str(body.get("username", "")).strip()
    password = str(body.get("password", ""))
    row = db("SELECT salt, pw FROM admins WHERE username=?", (username,))
    ok = False
    if row:
        _, digest = hash_password(password, row[0][0])
        ok = hmac.compare_digest(digest, row[0][1])
    if not ok:
        recent.append(now)
        return 401, {"error": "Wrong username or password."}, None
    token = secrets.token_urlsafe(32)
    SESSIONS[token] = {"user": username, "exp": now + SESSION_SECONDS}
    return 200, {"ok": True, "username": username}, token


def admin_users():
    rows = db("SELECT username, created FROM admins ORDER BY username")
    return 200, {"users": [{"username": u, "created": c} for u, c in rows]}


def admin_add_user(body):
    username = str(body.get("username", "")).strip()
    password = str(body.get("password", ""))
    if not ADMIN_USER_RE.fullmatch(username):
        return 400, {"error": "Usernames are 2 to 24 letters, numbers, dots, dashes or underscores."}
    if not password_ok(password):
        return 400, {"error": "Passwords need at least 8 characters."}
    if db("SELECT 1 FROM admins WHERE username=?", (username,)):
        return 400, {"error": "That username is already an admin."}
    salt, digest = hash_password(password)
    db("INSERT INTO admins VALUES (?,?,?,?)", (username, salt, digest, int(time.time())), write=True)
    return 200, {"ok": True}


def admin_remove_user(body, actor):
    username = str(body.get("username", "")).strip()
    if username == actor:
        return 400, {"error": "You can't remove your own account."}
    if not db("SELECT 1 FROM admins WHERE username=?", (username,)):
        return 404, {"error": "No admin with that username."}
    if db("SELECT COUNT(*) FROM admins")[0][0] <= 1:
        return 400, {"error": "Keep at least one admin."}
    db("DELETE FROM admins WHERE username=?", (username,), write=True)
    for token, sess in list(SESSIONS.items()):
        if sess.get("user") == username:
            SESSIONS.pop(token, None)
    return 200, {"ok": True}


def admin_change_password(body, actor):
    current = str(body.get("current", ""))
    new = str(body.get("password", ""))
    if not password_ok(new):
        return 400, {"error": "Passwords need at least 8 characters."}
    row = db("SELECT salt, pw FROM admins WHERE username=?", (actor,))
    if not row:
        return 401, {"error": "Log in first."}
    _, digest = hash_password(current, row[0][0])
    if not hmac.compare_digest(digest, row[0][1]):
        return 401, {"error": "Current password is wrong."}
    salt, digest = hash_password(new)
    db("UPDATE admins SET salt=?, pw=? WHERE username=?", (salt, digest, actor), write=True)
    return 200, {"ok": True}


seed_owner()


def admin_overview():
    today = today_number()
    ensure_schedule(today)
    stats = {d: (p, f or 0, a) for d, p, f, a in db(
        "SELECT day, COUNT(*), SUM(n = 7), AVG(CASE WHEN n = 7 THEN km END) FROM"
        " (SELECT day, player, COUNT(*) AS n, SUM(km) AS km FROM plays GROUP BY day, player) GROUP BY day")}
    days = []
    for n in range(today, 0, -1):
        p, f, a = stats.get(n, (0, 0, None))
        date = day_date(n)
        days.append({"day": n, "date": date.isoformat(), "route": ROUTES[date.weekday()][0],
                     "players": p, "finished": f, "avgKm": round(a) if a is not None else None})
    with BANK_LOCK:
        tomorrow = [BY_ID[q] for q in pick_ids(today + 1)]
        used = {q for qids in SCHEDULE.values() for q in qids}
        cats = [{"cat": c, "name": name,
                 "active": sum(not q.retired for q in BANK[c]),
                 "unused": sum(not q.retired and q.id not in used for q in BANK[c])} for c, name in CATEGORIES]
    total_players = db("SELECT COUNT(DISTINCT player) FROM plays")[0][0]
    return 200, {
        "today": today,
        "totalPlayers": total_players,
        "days": days,
        "categories": cats,
        "tomorrow": [{"id": q.id, "category": CAT_NAMES[q.cat], "prompt": q.prompt} for q in tomorrow],
    }


def admin_day(n):
    if not valid_day(n):
        return 404, {"error": "No voyage that day."}
    out = []
    for slot, q in enumerate(questions_for(n)):
        answers, missed, players = answer_counts(n, slot, q)
        guesses = []
        for text, count in db("SELECT text, count FROM guesses WHERE day=? AND slot=? ORDER BY count DESC, text",
                              (n, slot)):
            if q.check(text)["status"] != "correct":
                guesses.append({"text": text, "count": count, "nearMiss": key(text, q.optional) in q.misses})
        out.append({"slot": slot, "id": q.id, "category": CAT_NAMES[q.cat], "prompt": q.prompt,
                    "players": players, "missed": missed, "answers": answers, "guesses": guesses})
    date = day_date(n)
    return 200, {"day": n, "date": date.isoformat(), "route": ROUTES[date.weekday()][0], "questions": out}


def admin_questions():
    today = today_number()
    with BANK_LOCK:
        uses, last = {}, {}
        for d, qids in SCHEDULE.items():
            for q in qids:
                uses[q] = uses.get(q, 0) + 1
                last[q] = max(last.get(q, 0), d)
        tomorrow = set(pick_ids(today + 1))
        out = []
        for cat, name in CATEGORIES:
            for q in BANK[cat]:
                out.append({**q.raw, "cat": cat, "category": name, "answerCount": len(q.answers),
                            "uses": uses.get(q.id, 0), "lastUsed": last.get(q.id), "tomorrow": q.id in tomorrow,
                            "warnings": q.warnings})
    return 200, {"today": today, "categories": [{"cat": c, "name": n} for c, n in CATEGORIES], "questions": out}


def clean_question(body):
    prompt = str(body.get("q", "")).strip()
    if not prompt:
        raise ValueError("The question needs some text.")
    answers = [str(a).strip() for a in body.get("a", []) if str(a).strip()]
    if not answers:
        raise ValueError("Add at least one answer.")
    raw = {"q": prompt}
    note = str(body.get("note", "")).strip()
    if note:
        raw["note"] = note
    if body.get("people"):
        raw["people"] = True
    opt = [w for w in (key(str(o)) for o in body.get("opt", [])) if w]
    if opt:
        raw["opt"] = opt
    miss = {str(k).strip(): str(v).strip() for k, v in (body.get("miss") or {}).items() if str(k).strip() and str(v).strip()}
    if miss:
        raw["miss"] = miss
    raw["a"] = answers
    return raw


def rebuild():
    global BANK, BY_ID
    BANK, BY_ID = build(RAW)


def admin_save_question(body):
    qid = body.get("id")
    with BANK_LOCK:
        if qid:
            if qid not in BY_ID:
                return 404, {"error": "No such question."}
            cat = BY_ID[qid].cat
        else:
            cat = body.get("cat")
            if cat not in CAT_NAMES:
                return 400, {"error": "Pick a category."}
        try:
            raw = clean_question(body)
            if qid:
                old = BY_ID[qid].raw
                raw = {"id": qid, **({"retired": True} if old.get("retired") else {}), **raw}
            else:
                n = 1
                while f"{cat}-{n:03d}" in BY_ID:
                    n += 1
                raw = {"id": f"{cat}-{n:03d}", **raw}
            q = Question(cat, raw)
        except (ValueError, KeyError) as e:
            return 400, {"error": str(e)}
        qs = RAW[cat]
        if qid:
            qs[[x["id"] for x in qs].index(qid)] = raw
        else:
            qs.append(raw)
        write_bank(RAW)
        rebuild()
        return 200, {"ok": True, "id": raw["id"], "warnings": q.warnings}


def admin_question_status(body):
    qid, action = body.get("id"), body.get("action")
    with BANK_LOCK:
        if qid not in BY_ID:
            return 404, {"error": "No such question."}
        q = BY_ID[qid]
        qs = RAW[q.cat]
        raw = qs[[x["id"] for x in qs].index(qid)]
        used = any(qid in qids for qids in SCHEDULE.values())
        active_left = sum(not x.retired for x in BANK[q.cat]) - (0 if q.retired else 1)
        if action in ("retire", "delete") and active_left < 1:
            return 400, {"error": "Each category needs at least one active question."}
        if action == "retire":
            raw["retired"] = True
        elif action == "restore":
            raw.pop("retired", None)
        elif action == "delete":
            if used:
                return 400, {"error": "It's already been played, so it can only be retired."}
            qs.remove(raw)
        else:
            return 400, {"error": "Unknown action."}
        write_bank(RAW)
        rebuild()
        return 200, {"ok": True}


def admin_add_answer(body):
    qid, text, tier = body.get("id"), str(body.get("text", "")).strip(), body.get("tier")
    if not text or tier not in range(1, 7):
        return 400, {"error": "Give an answer and a tier from 1 to 6."}
    with BANK_LOCK:
        if qid not in BY_ID:
            return 404, {"error": "No such question."}
        q = BY_ID[qid]
        if q.check(text)["status"] == "correct":
            return 400, {"error": "That already counts as a right answer."}
        qs = RAW[q.cat]
        raw = qs[[x["id"] for x in qs].index(qid)]
        raw["a"].append(f"{text.replace(':', ' ')}:{tier}")
        write_bank(RAW)
        rebuild()
    return 200, {"ok": True}


# ---------- HTTP ----------

TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png",
         ".ico": "image/x-icon", ".json": "application/json"}


class Handler(BaseHTTPRequestHandler):
    server_version = "Currach/1.1"

    def log_message(self, fmt, *args):
        pass

    def client_ip(self):
        fwd = self.headers.get("X-Forwarded-For")
        return fwd.split(",")[0].strip() if fwd else self.client_address[0]

    def is_admin(self):
        cookie = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
        token = cookie["currach_admin"].value if "currach_admin" in cookie else ""
        sess = SESSIONS.get(token)
        return bool(sess and sess.get("exp", 0) > time.time())

    def admin_user(self):
        cookie = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
        token = cookie["currach_admin"].value if "currach_admin" in cookie else ""
        sess = SESSIONS.get(token) or {}
        return sess.get("user")

    def player_token(self):
        cookie = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
        return cookie["currach_player"].value if "currach_player" in cookie else ""

    def signed_player(self):
        return player_from_token(self.player_token())

    def send_json(self, code, obj, cookie=None):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def session_cookie(self, token, max_age):
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
        return f"currach_admin={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={max_age}{secure}"

    def player_cookie(self, token, max_age):
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
        return f"currach_player={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}{secure}"

    def do_GET(self):
        url = urlparse(self.path)
        path = url.path
        qs = parse_qs(url.query)
        if path.startswith("/api/admin/"):
            if not self.is_admin():
                return self.send_json(401, {"error": "Log in first."})
            if path == "/api/admin/me":
                return self.send_json(200, {"ok": True, "username": self.admin_user()})
            if path == "/api/admin/users":
                return self.send_json(*admin_users())
            if path == "/api/admin/overview":
                return self.send_json(*admin_overview())
            if path == "/api/admin/questions":
                return self.send_json(*admin_questions())
            if path == "/api/admin/suggestions":
                return self.send_json(*admin_suggestions())
            m = re.fullmatch(r"/api/admin/day/(\d+)", path)
            if m:
                return self.send_json(*admin_day(int(m.group(1))))
            return self.send_json(404, {"error": "not found"})
        if path == "/api/today":
            return self.send_json(200, day_payload(today_number()))
        m = re.fullmatch(r"/api/day/(\d+)", path)
        if m:
            n = int(m.group(1))
            if not valid_day(n):
                return self.send_json(404, {"error": "No voyage that day."})
            return self.send_json(200, day_payload(n))
        m = re.fullmatch(r"/api/results/(\d+)", path)
        if m:
            return self.send_json(*handle_results(int(m.group(1)), qs.get("player", [""])[0]))
        if path == "/api/archive":
            return self.send_json(*handle_archive())
        if path == "/api/me":
            return self.send_json(*handle_me(qs.get("player", [""])[0]))
        if path == "/api/account":
            return self.send_json(200, account_payload(self.signed_player()))
        m = re.fullmatch(r"/api/progress/(\d+)", path)
        if m:
            return self.send_json(*handle_progress(int(m.group(1)), qs.get("player", [""])[0]))
        if path == "/api/stats":
            return self.send_json(*handle_stats(qs.get("player", [""])[0]))
        if path == "/api/leagues":
            return self.send_json(*handle_leagues(qs.get("player", [""])[0]))
        m = re.fullmatch(r"/api/league/([A-Za-z0-9]{4,8})", path)
        if m:
            return self.send_json(*handle_league(m.group(1), qs.get("player", [""])[0], qs.get("period", ["day"])[0]))
        self.serve_static(path)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > 256 * 1024:
            return self.send_json(413, {"error": "too large"})
        if "application/json" not in self.headers.get("Content-Type", ""):
            return self.send_json(415, {"error": "JSON only"})
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self.send_json(400, {"error": "bad json"})
        path = urlparse(self.path).path
        if path == "/api/guess":
            return self.send_json(*handle_guess(body))
        if path == "/api/miss":
            return self.send_json(*handle_miss(body))
        if path == "/api/me":
            return self.send_json(*handle_set_name(body))
        if path == "/api/account/register":
            code, obj, token = handle_account_register(body, self.client_ip())
            return self.send_json(code, obj, self.player_cookie(token, PLAYER_SESSION_SECONDS) if token else None)
        if path == "/api/account/login":
            code, obj, token = handle_account_login(body, self.client_ip())
            return self.send_json(code, obj, self.player_cookie(token, PLAYER_SESSION_SECONDS) if token else None)
        if path == "/api/account/logout":
            handle_account_logout(self.player_token())
            return self.send_json(200, {"ok": True}, self.player_cookie("", 0))
        if path == "/api/account/password":
            return self.send_json(*handle_account_password(body, self.signed_player()))
        if path == "/api/suggest":
            return self.send_json(*handle_suggest(body))
        if path == "/api/leagues":
            return self.send_json(*handle_create_league(body))
        if path == "/api/leagues/join":
            return self.send_json(*handle_join_league(body))
        if path == "/api/leagues/leave":
            return self.send_json(*handle_leave_league(body))
        if path == "/api/admin/login":
            code, obj, token = admin_login(body, self.client_ip())
            return self.send_json(code, obj, self.session_cookie(token, SESSION_SECONDS) if token else None)
        if path == "/api/admin/logout":
            cookie = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
            if "currach_admin" in cookie:
                SESSIONS.pop(cookie["currach_admin"].value, None)
            return self.send_json(200, {"ok": True}, self.session_cookie("", 0))
        if path.startswith("/api/admin/"):
            if not self.is_admin():
                return self.send_json(401, {"error": "Log in first."})
            if path == "/api/admin/question":
                return self.send_json(*admin_save_question(body))
            if path == "/api/admin/question-status":
                return self.send_json(*admin_question_status(body))
            if path == "/api/admin/add-answer":
                return self.send_json(*admin_add_answer(body))
            if path == "/api/admin/users":
                return self.send_json(*admin_add_user(body))
            if path == "/api/admin/users/remove":
                return self.send_json(*admin_remove_user(body, self.admin_user()))
            if path == "/api/admin/password":
                return self.send_json(*admin_change_password(body, self.admin_user()))
            if path == "/api/admin/suggestion-status":
                return self.send_json(*admin_suggestion_status(body))
        self.send_json(404, {"error": "not found"})

    def serve_static(self, path):
        if path in ("/", "/index.html"):
            path = "/index.html"
        elif path in ("/admin", "/admin/"):
            path = "/admin.html"
        full = os.path.normpath(os.path.join(STATIC, path.lstrip("/")))
        if not full.startswith(STATIC) or not os.path.isfile(full):
            full = os.path.join(STATIC, "index.html")
        with open(full, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", TYPES.get(os.path.splitext(full)[1], "application/octet-stream"))
        self.send_header("Cache-Control", "no-store")
        if full.endswith("admin.html"):
            self.send_header("X-Robots-Tag", "noindex")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    total = sum(len(v) for v in BANK.values())
    ensure_schedule(today_number())
    print(f"Currach on :{PORT} - {total} questions, journey #{today_number()}"
          f"{'' if db('SELECT 1 FROM admins LIMIT 1') else ' (admin disabled: no admin accounts)'}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
