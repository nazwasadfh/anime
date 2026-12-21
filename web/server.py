#!/usr/bin/env python3
"""anime web: a Jellyfin-like browser for ani-cli on localhost.

Metadata (posters, descriptions, trending lists) comes from AniList. Searching,
episode lists and stream links come from the installed ani-cli, through
`anime --api`. Episodes play in the browser (streams go through this server,
which adds the headers the hosts require) or in mpv/vlc via ani-cli.

Python standard library only. SPDX-License-Identifier: GPL-3.0-or-later
"""

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import oa  # noqa: E402  (OglądajAnime, the second source)
ANILIST = os.environ.get("ANIME_ANILIST_URL") or "https://graphql.anilist.co"
AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
SECRET = secrets.token_bytes(32)
ANIME = "anime"  # path of the anime script, set in main()
LOOPBACK_ONLY = True  # listening on 127.0.0.1 only: accept only localhost names

STATE_DIR = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "anime")
STATE_FILE = os.path.join(STATE_DIR, "web.json")
CONFIG_FILE = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "anime", "config")
HIST_DIR = os.environ.get("ANI_CLI_HIST_DIR") or os.path.join(
    os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "ani-cli")
HISTFILE = os.path.join(HIST_DIR, "ani-hsts")

CONFIG_DEFAULTS = {"mode": "sub", "quality": "best", "player": "auto", "skip": "0", "menu": "fzf",
                   "download_dir": "", "port": "8686", "host": "127.0.0.1", "open": "1",
                   "source": "ani-cli", "oa_lang": "dub", "oa_login": "", "oa_pass": ""}


TERMUX = bool(os.environ.get("TERMUX_VERSION")) or "/com.termux/" in os.environ.get("PREFIX", "")


def open_browser(url):
    """a browser tab; on Termux through Android (termux-open-url)"""
    if TERMUX:
        try:
            subprocess.Popen(["termux-open-url", url], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except OSError:
            pass
    webbrowser.open(url)


class ApiError(Exception):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


# --- small helpers ------------------------------------------------------------

class Cache:
    def __init__(self):
        self.data, self.lock = {}, threading.Lock()

    def get(self, key):
        with self.lock:
            v = self.data.get(key)
            if v and v[0] > time.time():
                return v[1]
            return None

    def put(self, key, value, ttl):
        with self.lock:
            if len(self.data) > 2000:
                self.data.clear()
            self.data[key] = (time.time() + ttl, value)
        return value


cache = Cache()
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|\r")


def run_api(*args, timeout=60):
    """runs `anime --api ...` and returns its stdout"""
    try:
        p = subprocess.run([ANIME, "--api", *[str(a) for a in args]], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ApiError("ani-cli took too long to answer")
    if p.returncode != 0:
        err = [ln.strip() for ln in ANSI.sub("", p.stderr).splitlines() if ln.strip()]
        raise ApiError(err[-1] if err else f"ani-cli failed ({args[0]})", 404 if p.returncode == 1 else 502)
    return p.stdout


class State:
    """web.json: anime ids, titles, watched episodes and playback positions"""

    def __init__(self):
        self.lock = threading.Lock()
        try:
            with open(STATE_FILE) as f:
                self.d = json.load(f)
        except (OSError, ValueError):
            self.d = {}
        for k in ("ids", "titles", "watched", "progress"):
            self.d.setdefault(k, {})

    def save(self):
        os.makedirs(STATE_DIR, exist_ok=True)
        tmp = STATE_FILE + ".new"
        with open(tmp, "w") as f:
            json.dump(self.d, f)
        os.replace(tmp, STATE_FILE)

    def update(self, fn):
        with self.lock:
            r = fn(self.d)
            self.save()
            return r

    def get(self, *path, default=None):
        with self.lock:
            v = self.d
            for p in path:
                if not isinstance(v, dict) or p not in v:
                    return default
                v = v[p]
            return json.loads(json.dumps(v))


state = None


def read_config():
    cfg = dict(CONFIG_DEFAULTS)
    try:
        with open(CONFIG_FILE) as f:
            for line in f:
                line = line.rstrip("\n")
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    if k in cfg:
                        cfg[k] = v
    except OSError:
        pass
    return cfg


def write_config(changes):
    cfg = read_config()
    for k, v in changes.items():
        if k in cfg:
            cfg[k] = re.sub(r"[\r\n]", "", str(v))
    os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
    old = os.umask(0o077)  # it can hold the OglądajAnime password
    try:
        f = open(CONFIG_FILE + ".new", "w")
    finally:
        os.umask(old)
    with f:
        f.write("# anime settings: edit here or with `anime --settings`\n")
        for k, v in cfg.items():
            f.write(f"{k}={v}\n")
    os.replace(CONFIG_FILE + ".new", CONFIG_FILE)
    return cfg


def public_config(cfg=None):
    """the settings for the page: no password; "mode" is the active source's"""
    cfg = dict(cfg or read_config())
    cfg["oa_account"] = bool(cfg.pop("oa_pass", "")) and bool(cfg.get("oa_login"))
    if cfg.get("source") == "oa":
        cfg["mode"] = cfg.get("oa_lang") or "dub"
    return cfg


def is_oa(cfg=None):
    return (cfg or read_config()).get("source") == "oa"


def oa_call(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except oa.OAError as e:
        raise ApiError(str(e), e.status)


def oa_slug(al, meta=None):
    """OglądajAnime's slug of an AniList id, matched by the MyAnimeList id"""
    al = str(al)
    slug = state.get("oa_ids", al)
    if slug:
        return slug
    meta = meta or media_detail(al)
    tt = meta["title"]
    titles = [tt.get("romaji"), tt.get("english")] + (meta.get("synonyms") or [])[:2]
    seen, checked, fallback = set(), 0, None
    for title in titles:
        if not title or title.lower() in seen:
            continue
        seen.add(title.lower())
        for r in oa_call(oa.search, title)[:6]:
            if fallback is None and r["title"].lower() in seen:
                fallback = r["slug"]
            if meta.get("idMal") and checked < 10:
                checked += 1
                try:
                    if oa.mal_id(r["slug"]) == meta["idMal"]:
                        slug = r["slug"]
                        break
                except oa.OAError:
                    continue
        if slug:
            break
    slug = slug or (fallback if not meta.get("idMal") else None)
    if not slug:
        raise ApiError("This anime was not found on OglądajAnime", 404)
    state.update(lambda d: d.setdefault("oa_ids", {}).__setitem__(al, slug))
    return slug


def oa_episodes(slug):
    key = "oaeps:" + slug
    hit = cache.get(key)
    if hit is None:
        hit = cache.put(key, oa_call(oa.episodes, slug), 600)
    return hit


def read_history():
    """ani-cli history, newest first: [{al, ep, title}]"""
    out, seen = [], set()
    try:
        with open(HISTFILE, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return out
    for line in reversed(lines):
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        al = parts[1].removeprefix("al:").split(":")[0]
        if al.isdigit() and al not in seen:
            seen.add(al)
            out.append({"al": int(al), "ep": parts[0], "title": parts[2]})
    return out


def remove_history(al):
    try:
        with open(HISTFILE, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return
    keep = [ln for ln in lines if len(ln.split("\t")) < 2 or ln.split("\t")[1].removeprefix("al:").split(":")[0] != str(al)]
    with open(HISTFILE + ".new", "w", encoding="utf-8") as f:
        f.write("".join(ln + "\n" for ln in keep))
    os.replace(HISTFILE + ".new", HISTFILE)


# --- AniList ----------------------------------------------------------------

CARD = """id idMal title { romaji english native userPreferred } coverImage { extraLarge large color }
bannerImage format status episodes duration season seasonYear averageScore popularity genres
nextAiringEpisode { episode airingAt } startDate { year month day } isAdult"""


def anilist(query, variables=None, ttl=900):
    body = json.dumps({"query": query, "variables": variables or {}})
    key = "al:" + hashlib.sha1(body.encode()).hexdigest()
    hit = cache.get(key)
    if hit is not None:
        return hit
    req = urllib.request.Request(ANILIST, data=body.encode(), headers={
        "Content-Type": "application/json", "Accept": "application/json", "User-Agent": "anime-web"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise ApiError("AniList rate limit reached, try again in a minute", 503)
        try:
            msg = json.load(e)["errors"][0]["message"]
        except (ValueError, KeyError, IndexError, TypeError):
            msg = f"HTTP {e.code}"
        raise ApiError(f"AniList: {msg}", 404 if e.code == 404 else 502)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise ApiError(f"AniList is not reachable: {e}")
    if data.get("errors") and not data.get("data"):
        raise ApiError("AniList: " + data["errors"][0].get("message", "error"))
    return cache.put(key, data["data"], ttl)


def season_now():
    t = time.gmtime()
    return ["WINTER", "WINTER", "WINTER", "SPRING", "SPRING", "SPRING",
            "SUMMER", "SUMMER", "SUMMER", "FALL", "FALL", "FALL"][t.tm_mon - 1], t.tm_year


def media_by_ids(ids):
    ids = [int(i) for i in ids if str(i).isdigit()][:50]
    if not ids:
        return {}
    q = "query($ids:[Int]){ Page(perPage:50){ media(id_in:$ids, type:ANIME){ %s } } }" % CARD
    return {m["id"]: m for m in anilist(q, {"ids": ids})["Page"]["media"]}


def media_detail(al):
    q = """query($id:Int){ Media(id:$id, type:ANIME){ %s description(asHtml:false) synonyms
      studios(isMain:true){ nodes { name } } trailer { id site }
      streamingEpisodes { title thumbnail }
      relations { edges { relationType node { %s type } } }
      recommendations(perPage:14, sort:RATING_DESC){ nodes { mediaRecommendation { %s } } } } }""" % (CARD, CARD, CARD)
    m = anilist(q, {"id": int(al)}, ttl=3600)["Media"]
    if not m:
        raise ApiError("Not found on AniList", 404)
    return m


# --- ani-cli side -----------------------------------------------------------

def remember(pairs):
    """stores anime id and title of search results ([(anime_id, title)])"""
    def fn(d):
        for aid, title in pairs:
            al = aid.split(":")[0]
            d["ids"][al] = aid
            d["titles"][al] = title
    state.update(fn)


def search(q):
    key = "search:" + q.lower()
    hit = cache.get(key)
    if hit is not None:
        return hit
    pairs = []
    for line in run_api("search", q).splitlines():
        if "\t" in line:
            aid, title = line.split("\t", 1)
            if aid.split(":")[0].isdigit():
                pairs.append((aid, title))
    remember(pairs)
    return cache.put(key, pairs, 600)


def resolve(al, meta=None):
    """ani-cli's anime id ("<anilist>:<id>:<mal>") of an AniList id"""
    al = str(al)
    aid = state.get("ids", al)
    if aid:
        return aid
    titles = []
    t = state.get("titles", al)
    if t:
        titles.append(t)
    if meta is None:
        try:
            meta = media_detail(al)
        except ApiError:
            meta = None
    if meta:
        tt = meta["title"]
        titles += [tt.get("english"), tt.get("romaji"), tt.get("userPreferred")] + (meta.get("synonyms") or [])[:2]
    seen = set()
    for title in titles:
        if not title or title.lower() in seen:
            continue
        seen.add(title.lower())
        try:
            for aid, _ in search(title):
                if aid.split(":")[0] == al:
                    return aid
        except ApiError:
            continue
    raise ApiError("This anime was not found by ani-cli's source", 404)


def episodes(aid):
    key = "eps:" + aid
    hit = cache.get(key)
    if hit is not None:
        return hit
    eps = [e.strip() for e in run_api("episodes", aid).splitlines() if e.strip()]
    return cache.put(key, eps, 600)


def title_of(al, meta=None):
    t = state.get("titles", str(al))
    if t:
        return t
    if meta:
        return meta["title"].get("english") or meta["title"].get("romaji") or str(al)
    return str(al)


def parse_links(text):
    """ani-cli link lines: '<quality> <server> >video|referer|origin|hls|audio|subs'"""
    out = []
    for line in text.splitlines():
        if ">" not in line:
            continue
        f = line.split("|")
        head = f[0]
        q, _, rest = head.partition(" ")
        server, _, video = rest.partition(" ")
        f += [""] * (6 - len(f))
        out.append({"quality": q, "server": server, "video": video.lstrip(">"), "referer": f[1],
                    "origin": f[2], "hls": f[3] == "1", "audio": f[4], "subs": f[5]})
    return out


def choose_link(links, quality, server):
    if not links:
        return None
    pool = [l for l in links if l["server"].lower() == server.lower()] if server else []
    pool = pool or links
    if quality == "worst":
        num = [l for l in pool if l["quality"].isdigit()]
        return (num or pool)[-1]
    if quality not in ("", "best"):
        for l in pool:
            if quality in l["quality"]:
                return l
    return pool[0]


def mark_watched(al, ep, watched=True):
    def fn(d):
        eps = set(d["watched"].get(str(al), []))
        (eps.add if watched else eps.discard)(str(ep))
        d["watched"][str(al)] = sorted(eps, key=lambda x: float(x) if re.match(r"^\d+(\.\d+)?$", x) else 0)
    state.update(fn)


# --- streaming through this server -----------------------------------------

STREAMS = {}  # token -> link dict (+ cached vtt)
STREAMS_LOCK = threading.Lock()


def sign(*parts):
    return hmac.new(SECRET, "\n".join(parts).encode(), hashlib.sha256).hexdigest()[:32]


def proxy_url(url, referer, origin):
    return "/p?" + urllib.parse.urlencode({"u": url, "r": referer, "o": origin, "s": sign(url, referer, origin)})


def upstream(url, referer, origin, rng=None, timeout=20):
    h = {"User-Agent": AGENT, "Accept": "*/*"}
    if referer:
        h["Referer"] = referer
    if origin:
        h["Origin"] = origin
    if rng:
        h["Range"] = rng
    return urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout)


def rewrite_m3u8(body, base, referer, origin):
    out = []
    for line in body.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("#"):
            out.append(re.sub(r'URI="([^"]+)"', lambda m: 'URI="%s"' % proxy_url(
                urllib.parse.urljoin(base, m.group(1)), referer, origin), s))
        else:
            out.append(proxy_url(urllib.parse.urljoin(base, s), referer, origin))
    return "\n".join(out) + "\n"


def ass_time(t):
    h, m, s = t.strip().split(":")
    sec, _, frac = s.partition(".")
    ms = int((frac + "000")[:3]) if frac else 0
    return "%02d:%02d:%02d.%03d" % (int(h), int(m), int(sec), ms)


def ass_to_vtt(text):
    fmt, cues, events = None, [], False
    for line in text.splitlines():
        l = line.strip()
        if l.startswith("["):
            events = l.lower() == "[events]"
            continue
        if not events:
            continue
        low = l.lower()
        if low.startswith("format:"):
            fmt = [x.strip().lower() for x in l[7:].split(",")]
        elif low.startswith("dialogue:") and fmt:
            vals = l[9:].split(",", len(fmt) - 1)
            d = dict(zip(fmt, vals))
            raw = d.get("text", "")
            if re.search(r"\\p[1-9]", raw):  # vector drawings
                continue
            txt = re.sub(r"\{[^}]*\}", "", raw).replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ").strip()
            if not txt:
                continue
            try:
                cues.append((ass_time(d["start"]), ass_time(d["end"]), txt))
            except (KeyError, ValueError):
                continue
    cues.sort()
    esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return "WEBVTT\n\n" + "".join(f"{a} --> {b}\n{esc(t)}\n\n" for a, b, t in cues)


def to_vtt(text):
    text = text.lstrip("\ufeff")
    if "[Script Info]" in text[:2000] or "[Events]" in text:
        return ass_to_vtt(text)
    if text.lstrip().startswith("WEBVTT"):
        return text
    # SRT: comma decimals, no header
    text = re.sub(r"(\d\d:\d\d:\d\d),(\d\d\d)", r"\1.\2", text.replace("\r", ""))
    return "WEBVTT\n\n" + text


# --- HTTP -------------------------------------------------------------------

STATIC = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8"), "/icon.svg": ("icon.svg", "image/svg+xml"),
          "/vendor/hls.min.js": ("vendor/hls.min.js", "text/javascript; charset=utf-8"),
          "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
          "/icon-192.png": ("icon-192.png", "image/png"), "/icon-512.png": ("icon-512.png", "image/png")}


class Handler(BaseHTTPRequestHandler):
    server_version = "anime-web"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        if os.environ.get("ANIME_WEB_DEBUG"):
            sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    # responses
    def send(self, status, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        if isinstance(body, str):
            body = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def body_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(min(n, 1 << 20)))
        except ValueError:
            raise ApiError("Bad JSON", 400)

    def same_origin(self):
        """blocks other web sites from driving this server from the user's browser"""
        o = self.headers.get("Origin")
        return not o or urllib.parse.urlparse(o).netloc == self.headers.get("Host")

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def do_DELETE(self):
        self.route("DELETE")

    def route(self, method):
        u = urllib.parse.urlparse(self.path)
        q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
        path = u.path
        try:
            if LOOPBACK_ONLY and self.headers.get("Host", "").rsplit(":", 1)[0] not in ("localhost", "127.0.0.1", "[::1]"):
                # DNS rebinding: another site's name pointing at this computer
                raise ApiError("Forbidden host", 403)
            if method != "GET" and not self.same_origin():
                raise ApiError("Forbidden", 403)
            if method == "GET" and path in STATIC:
                name, ctype = STATIC[path]
                with open(os.path.join(HERE, name), "rb") as f:
                    return self.send(200, f.read(), ctype)
            if path == "/p":
                return self.proxy(q)
            m = re.match(r"^/hls/([\w-]+)/master\.m3u8$", path)
            if m:
                return self.master(m.group(1))
            m = re.match(r"^/subs/([\w-]+)\.vtt$", path)
            if m:
                return self.subs(m.group(1))
            if path.startswith("/api/"):
                return self.send(200, self.api(method, path[5:], q))
            if method == "GET" and not path.startswith("/api"):
                # client-side routes: serve the app
                with open(os.path.join(HERE, "index.html"), "rb") as f:
                    return self.send(200, f.read(), "text/html; charset=utf-8")
            raise ApiError("Not found", 404)
        except ApiError as e:
            self.send(e.status, {"error": str(e)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # keep the server up, report the error
            sys.stderr.write(f"error on {self.path}: {e!r}\n")
            try:
                self.send(500, {"error": f"Internal error: {e}"})
            except OSError:
                pass

    # JSON api
    def api(self, method, path, q):
        parts = path.strip("/").split("/")
        name = parts[0]

        if name == "home" and method == "GET":
            season, year = season_now()
            qry = """query($season:MediaSeason,$year:Int){
              trending: Page(perPage:24){ media(sort:TRENDING_DESC, type:ANIME, isAdult:false){ %s description(asHtml:false) } }
              season: Page(perPage:24){ media(season:$season, seasonYear:$year, sort:POPULARITY_DESC, type:ANIME, isAdult:false){ %s } }
              popular: Page(perPage:24){ media(sort:POPULARITY_DESC, type:ANIME, isAdult:false){ %s } }
              top: Page(perPage:24){ media(sort:SCORE_DESC, type:ANIME, isAdult:false){ %s } } }""" % ((CARD,) * 4)
            data = anilist(qry, {"season": season, "year": year})
            return {"rows": [
                {"key": "trending", "title": "Trending now", "items": data["trending"]["media"]},
                {"key": "season", "title": f"Popular this season ({season.title()} {year})", "items": data["season"]["media"]},
                {"key": "popular", "title": "All-time popular", "items": data["popular"]["media"]},
                {"key": "top", "title": "Top rated", "items": data["top"]["media"]},
            ], "continue": self.continue_items()}

        if name == "continue" and method == "GET":
            return {"items": self.continue_items()}

        if name == "search" and method == "GET":
            text = q.get("q", "").strip()
            if not text:
                return {"items": []}
            if is_oa():
                qry = "query($q:String){ Page(perPage:30){ media(search:$q, type:ANIME, isAdult:false){ %s } } }" % CARD
                return {"items": anilist(qry, {"q": text})["Page"]["media"]}
            pairs = search(text)
            meta = {}
            try:
                meta = media_by_ids([p[0].split(":")[0] for p in pairs])
            except ApiError:
                pass
            items = []
            for aid, title in pairs:
                al = int(aid.split(":")[0])
                m = meta.get(al) or {"id": al, "title": {"userPreferred": title}, "coverImage": {}}
                m = dict(m, sourceTitle=title)
                items.append(m)
            return {"items": items}

        if name == "browse" and method == "GET":
            page = int(q.get("page") or 1)
            sort = q.get("sort") or "POPULARITY_DESC"
            if sort not in ("POPULARITY_DESC", "TRENDING_DESC", "SCORE_DESC", "START_DATE_DESC", "FAVOURITES_DESC"):
                sort = "POPULARITY_DESC"
            v = {"page": page, "sort": [sort], "genre": q.get("genre") or None,
                 "year": int(q["year"]) if q.get("year", "").isdigit() else None,
                 "format": q.get("format") or None, "status": q.get("status") or None}
            qry = """query($page:Int,$sort:[MediaSort],$genre:String,$year:Int,$format:MediaFormat,$status:MediaStatus){
              Page(page:$page, perPage:36){ pageInfo { hasNextPage }
                media(type:ANIME, isAdult:false, sort:$sort, genre:$genre, seasonYear:$year, format:$format, status:$status){ %s } } }""" % CARD
            data = anilist(qry, v)["Page"]
            return {"items": data["media"], "next": data["pageInfo"]["hasNextPage"]}

        if name == "genres" and method == "GET":
            g = anilist("query{ GenreCollection }", ttl=86400)["GenreCollection"]
            return {"genres": [x for x in g if x != "Hentai"]}

        if name == "anime" and len(parts) >= 2 and parts[1].isdigit():
            al = parts[1]
            sub = parts[2] if len(parts) > 2 else ""
            if sub == "" and method == "GET":
                m = media_detail(al)
                return {"media": m, "watched": state.get("watched", al, default=[]),
                        "progress": {k.split(":", 1)[1]: v for k, v in state.get("progress", default={}).items()
                                     if k.split(":", 1)[0] == al},
                        "history": next((h for h in read_history() if str(h["al"]) == al), None),
                        "settings": public_config()}
            if sub == "episodes" and method == "GET":
                if is_oa():
                    slug = oa_slug(al)
                    return {"episodes": [e["num"] for e in oa_episodes(slug)], "id": "oa:" + slug, "source": "oa"}
                aid = resolve(al)
                return {"episodes": episodes(aid), "id": aid}
            if sub == "watched" and method == "POST":
                b = self.body_json()
                eps = b.get("eps") or [b.get("ep")]
                for ep in eps:
                    if ep is not None:
                        mark_watched(al, ep, bool(b.get("watched", True)))
                if b.get("watched", True) and eps and eps[-1] is not None:
                    self.history_add(al, eps[-1])
                return {"watched": state.get("watched", al, default=[])}
            if sub == "history" and method == "DELETE":
                remove_history(al)
                state.update(lambda d: [d["progress"].pop(k) for k in list(d["progress"]) if k.startswith(al + ":")])
                return {"ok": True}

        if name == "play" and method == "POST":
            b = self.body_json()
            al, ep = str(b.get("al", "")), str(b.get("ep", ""))
            if not al.isdigit() or not ep:
                raise ApiError("al and ep are required", 400)
            cfg = read_config()
            if is_oa(cfg):
                link, _, _ = oa_call(oa.stream, oa_slug(al), ep, b.get("mode") or cfg["oa_lang"],
                                     b.get("quality") or cfg["quality"])
                run_api("oa-play", link["video"], link["referer"], link["user_agent"],
                        f"{title_of(al, media_detail(al))} - episode {ep}", timeout=60)
                mark_watched(al, ep)
                return {"ok": True}
            aid = resolve(al)
            run_api("play", aid, title_of(al), ep, b.get("mode") or cfg["mode"], b.get("quality") or cfg["quality"], timeout=120)
            mark_watched(al, ep)
            return {"ok": True}

        if name == "stream" and method == "GET":
            return self.stream(q)

        if name == "progress" and method == "POST":
            b = self.body_json()
            al, ep = str(b.get("al", "")), str(b.get("ep", ""))
            pos, dur = float(b.get("pos") or 0), float(b.get("dur") or 0)
            if not al.isdigit() or not ep:
                raise ApiError("al and ep are required", 400)
            done = dur > 0 and pos / dur > 0.88

            def fn(d):
                key = f"{al}:{ep}"
                if done:
                    d["progress"].pop(key, None)
                else:
                    d["progress"][key] = {"pos": round(pos, 1), "dur": round(dur, 1), "t": int(time.time())}
                if len(d["progress"]) > 500:
                    for k in sorted(d["progress"], key=lambda k: d["progress"][k]["t"])[:100]:
                        d["progress"].pop(k)
            state.update(fn)
            if done and ep not in state.get("watched", al, default=[]):
                mark_watched(al, ep)
                self.history_add(al, ep)
            elif pos > 30 and not done:
                # counts as started for ani-cli's "continue" from the first minute
                hist = next((h for h in read_history() if str(h["al"]) == al), None)
                if not hist or hist["ep"] != ep:
                    self.history_add(al, ep)
            return {"ok": True, "watched": done}

        if name == "settings":
            if method == "GET":
                return dict(public_config(), termux=TERMUX, ytdlp=bool(shutil.which("yt-dlp")))
            if method == "POST":
                b = self.body_json()
                allowed = {k: v for k, v in b.items() if k in ("mode", "quality", "player", "skip", "download_dir",
                                                                "source", "oa_lang", "oa_login", "oa_pass")}
                if "mode" in allowed and is_oa() and "source" not in allowed:
                    allowed["oa_lang"] = allowed.pop("mode")
                if allowed.get("source") not in (None, "ani-cli", "oa"):
                    raise ApiError("Unknown source", 400)
                for k in ("mode", "oa_lang"):
                    if allowed.get(k) not in (None, "sub", "dub"):
                        raise ApiError("Unknown audio", 400)
                if allowed.get("oa_pass"):
                    # check the account before saving it
                    oa_call(oa.get_client().login, allowed.get("oa_login") or read_config()["oa_login"], allowed["oa_pass"])
                elif "oa_login" in allowed:
                    oa.get_client().jar.clear()
                out = public_config(write_config(allowed))
                return dict(out, termux=TERMUX, ytdlp=bool(shutil.which("yt-dlp")))

        if name == "history" and method == "GET":
            return {"items": read_history()}

        raise ApiError("Not found", 404)

    def history_add(self, al, ep):
        if is_oa():
            return  # ani-cli's history holds ani-cli's ids only
        def job():
            try:
                run_api("history-add", resolve(al), title_of(al), ep, timeout=30)
            except ApiError as e:
                sys.stderr.write(f"history: {e}\n")
        threading.Thread(target=job, daemon=True).start()

    def continue_items(self):
        hist = read_history()[:30]
        prog = state.get("progress", default={})
        latest = {}
        for k, v in prog.items():
            al, ep = k.split(":", 1)
            if al not in latest or v["t"] > latest[al][1]["t"]:
                latest[al] = (ep, v)
        try:
            meta = media_by_ids([h["al"] for h in hist] + [int(a) for a in latest])
        except ApiError:
            meta = {}
        items, seen = [], set()
        # in-progress episodes first (by time), then the rest of the history
        for al, (ep, v) in sorted(latest.items(), key=lambda kv: -kv[1][1]["t"]):
            m = meta.get(int(al))
            if m:
                seen.add(int(al))
                items.append({"media": m, "ep": ep, "pos": v["pos"], "dur": v["dur"], "state": "progress"})
        for h in hist:
            if h["al"] in seen:
                continue
            m = meta.get(h["al"]) or {"id": h["al"], "title": {"userPreferred": h["title"]}, "coverImage": {}}
            items.append({"media": m, "ep": h["ep"], "state": "watched"})
        return items

    def stream(self, q):
        al, ep = q.get("al", ""), q.get("ep", "")
        if not al.isdigit() or not ep:
            raise ApiError("al and ep are required", 400)
        cfg = read_config()
        if is_oa(cfg):
            return self.oa_stream(q, al, ep, cfg)
        mode = q.get("mode") or cfg["mode"]
        aid = resolve(al)
        key = f"links:{aid}:{ep}:{mode}"
        links = cache.get(key)
        if links is None:
            links = cache.put(key, parse_links(run_api("links", aid, ep, mode, timeout=90)), 300)
        if not links:
            raise ApiError(f"No {mode} sources for episode {ep}", 404)
        if q.get("pick", "").isdigit() and int(q["pick"]) < len(links):
            link = links[int(q["pick"])]
        else:
            link = choose_link(links, q.get("quality") or cfg["quality"], q.get("server", ""))
        # a stream without separate subtitles: take them from another server's line
        subs = link["subs"] or next((l["subs"] for l in links if l["subs"]), "")
        token = secrets.token_urlsafe(9)
        with STREAMS_LOCK:
            if len(STREAMS) > 300:
                STREAMS.clear()
            STREAMS[token] = dict(link, subs=subs, subs_line=next((l for l in links if l["subs"] == subs), link))
        if link["hls"] and link["audio"]:
            src = f"/hls/{token}/master.m3u8"
        else:
            src = proxy_url(link["video"], link["referer"], link["origin"])
        return {"src": src, "hls": link["hls"], "subs": f"/subs/{token}.vtt" if subs else "",
                "mode": mode, "title": title_of(al),
                "options": [{"i": i, "label": f'{l["quality"]}{"p" if l["quality"].isdigit() else ""}, {l["server"]}'}
                            for i, l in enumerate(links)],
                "selected": links.index(link)}

    def oa_stream(self, q, al, ep, cfg):
        lang = q.get("mode") if q.get("mode") in ("sub", "dub") else cfg["oa_lang"]
        quality = q.get("quality") or cfg["quality"]
        slug = oa_slug(al)
        pick = int(q["pick"]) if q.get("pick", "").isdigit() else None
        key = f"oalink:{slug}:{ep}:{lang}:{quality}:{pick}"
        hit = cache.get(key)
        if hit is None:
            hit = cache.put(key, oa_call(oa.stream, slug, ep, lang, quality, pick), 600)
        link, ranked, i = hit
        if pick is not None and pick >= len(ranked):
            raise ApiError("No such player", 400)
        src = proxy_url(link["video"], link["referer"], "")
        return {"src": src, "hls": link["hls"], "subs": "", "mode": lang, "title": title_of(al, media_detail(al)),
                "options": [{"i": n, "label": oa.label(p)} for n, p in enumerate(ranked)], "selected": i}

    def master(self, token):
        s = STREAMS.get(token)
        if not s:
            raise ApiError("Stream expired, reload the page", 404)
        body = ("#EXTM3U\n#EXT-X-VERSION:3\n"
                f'#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud",NAME="Audio",DEFAULT=YES,AUTOSELECT=YES,URI="{proxy_url(s["audio"], s["referer"], s["origin"])}"\n'
                '#EXT-X-STREAM-INF:BANDWIDTH=3000000,AUDIO="aud"\n'
                f'{proxy_url(s["video"], s["referer"], s["origin"])}\n')
        self.send(200, body, "application/vnd.apple.mpegurl")

    def subs(self, token):
        s = STREAMS.get(token)
        if not s or not s["subs"]:
            raise ApiError("No subtitles", 404)
        if "vtt" not in s:
            line = s["subs_line"]
            try:
                with upstream(s["subs"], line["referer"], line["origin"]) as r:
                    raw = r.read(8 << 20)
            except (urllib.error.URLError, OSError) as e:
                raise ApiError(f"Could not download the subtitles: {e}")
            s["vtt"] = to_vtt(raw.decode("utf-8", errors="replace"))
        self.send(200, s["vtt"], "text/vtt; charset=utf-8")

    def proxy(self, q):
        url, ref, org = q.get("u", ""), q.get("r", ""), q.get("o", "")
        if not url.startswith(("http://", "https://")) or not hmac.compare_digest(q.get("s", ""), sign(url, ref, org)):
            raise ApiError("Forbidden", 403)
        try:
            r = upstream(url, ref, org, self.headers.get("Range"))
        except urllib.error.HTTPError as e:
            raise ApiError(f"Stream host answered HTTP {e.code}", e.code if e.code in (403, 404, 410) else 502)
        except (urllib.error.URLError, OSError) as e:
            raise ApiError(f"Stream host not reachable: {e}")
        with r:
            ctype = r.headers.get("Content-Type", "")
            first = r.read(7)
            if "mpegurl" in ctype.lower() or first.startswith(b"#EXTM3U") or urllib.parse.urlparse(url).path.endswith(".m3u8"):
                text = (first + r.read(16 << 20)).decode("utf-8", errors="replace")
                if text.startswith("#EXTM3U"):
                    return self.send(200, rewrite_m3u8(text, r.geturl(), ref, org), "application/vnd.apple.mpegurl")
                body = text.encode()
                return self.send(r.status, body, ctype or "application/octet-stream")
            # media: hosts disguise segments as images
            if ctype.startswith("image/") or ctype.startswith("text/"):
                ctype = "application/octet-stream"
            self.send_response(r.status)
            self.send_header("Content-Type", ctype or "application/octet-stream")
            for h in ("Content-Length", "Content-Range", "Accept-Ranges"):
                if r.headers.get(h):
                    self.send_header(h, r.headers[h])
            if not r.headers.get("Content-Length"):
                self.send_header("Connection", "close")
                self.close_connection = True
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command == "HEAD":
                return
            self.wfile.write(first)
            while True:
                chunk = r.read(64 << 10)
                if not chunk:
                    break
                self.wfile.write(chunk)


def main():
    global ANIME, AGENT, LOOPBACK_ONLY, state
    ap = argparse.ArgumentParser(description="anime web browser")
    ap.add_argument("--anime", default="anime", help="path of the anime script")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8686)
    ap.add_argument("--open", action="store_true", help="open a browser tab")
    a = ap.parse_args()
    ANIME = a.anime
    LOOPBACK_ONLY = a.host in ("127.0.0.1", "localhost", "::1")
    state = State()
    try:
        AGENT = run_api("agent", timeout=15).strip() or AGENT
    except ApiError as e:
        sys.exit(f"anime web: {e}")
    try:
        httpd = ThreadingHTTPServer((a.host, a.port), Handler)
    except OSError as e:
        sys.exit(f"anime web: cannot listen on {a.host}:{a.port}: {e.strerror}. Choose another port with --port.")
    httpd.daemon_threads = True
    shown = "localhost" if a.host in ("127.0.0.1", "0.0.0.0", "::") else a.host
    url = f"http://{shown}:{a.port}/"
    print(f"\033[1;34manime web browser: {url}\033[0m  (ctrl+c to stop)", flush=True)
    if TERMUX:
        print("Termux: keep Termux running in the background while you watch (its notification stays on).", flush=True)
    if a.host == "0.0.0.0":
        print("Other devices on your network can open it with this computer's IP address and the same port.", flush=True)
    if a.open:
        threading.Timer(0.6, lambda: open_browser(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        print("\nanime web browser stopped", flush=True)


if __name__ == "__main__":
    main()
