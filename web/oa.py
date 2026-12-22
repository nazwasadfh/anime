#!/usr/bin/env python3
"""OglądajAnime (ogladajanime.pl): Polish audio and Polish subtitles.

The site needs an account: episode and player lists are shown only after
logging in. It hosts no video itself; each player is an embed on another host
(cda.pl, sibnet, vk, dailymotion, ...), and yt-dlp gets the video from it.

Used by the web server (import) and by the `anime` script:

    oa.py search <query>                 slug TAB title TAB type
    oa.py episodes <slug>                number TAB episode id TAB title TAB language
    oa.py players <slug> <episode id> [number]
                                         player id TAB host TAB audio TAB subs TAB quality TAB group
    oa.py stream <slug> <number> [dub|sub] [quality]
                                         url TAB referer TAB user agent TAB label
    oa.py login                          checks the login and password

Login and password: OA_LOGIN / OA_PASS, or oa_login= / oa_pass= in
~/.config/anime/config. Python standard library only.
SPDX-License-Identifier: GPL-3.0-or-later
"""

import html
import http.cookiejar
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get("ANIME_OA_URL") or "https://ogladajanime.pl"
AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
STATE_DIR = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "anime")
COOKIES = os.path.join(STATE_DIR, "oa-cookies.txt")
DEBUG = bool(os.environ.get("ANIME_OA_DEBUG"))
CONFIG_FILE = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "anime", "config")

# hosts yt-dlp handles well, best first; others are tried last
HOSTS = ["cda", "sibnet", "vk", "dailymotion", "mp4upload", "rumble", "streamtape", "lulustream", "voe"]


class OAError(Exception):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


def credentials():
    login, pw = os.environ.get("OA_LOGIN", ""), os.environ.get("OA_PASS", "")
    if login and pw:
        return login, pw
    try:
        with open(CONFIG_FILE) as f:
            for line in f:
                k, _, v = line.rstrip("\n").partition("=")
                if k == "oa_login" and not login:
                    login = v
                elif k == "oa_pass" and not pw:
                    pw = v
    except OSError:
        pass
    return login, pw


class Client:
    def __init__(self):
        self.lock = threading.RLock()
        self.jar = http.cookiejar.MozillaCookieJar(COOKIES)
        try:
            self.jar.load(ignore_discard=True, ignore_expires=True)
        except (OSError, http.cookiejar.LoadError):
            pass
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def save(self):
        os.makedirs(STATE_DIR, exist_ok=True)
        old = os.umask(0o077)
        try:
            self.jar.save(ignore_discard=True, ignore_expires=True)
        finally:
            os.umask(old)

    def request(self, path, data=None, referer="/", ajax=False, timeout=25):
        h = {"User-Agent": AGENT, "Accept-Language": "pl,en;q=0.7"}
        if ajax:
            h.update({"X-Requested-With": "XMLHttpRequest", "Origin": BASE, "Referer": BASE + referer,
                      "Accept": "application/json, text/javascript, */*; q=0.01"})
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        if body is not None:
            h["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
        try:
            with self.opener.open(urllib.request.Request(BASE + path, body, h), timeout=timeout) as r:
                text = r.read(16 << 20).decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            raise OAError(f"OglądajAnime answered HTTP {e.code}", 502)
        except (urllib.error.URLError, OSError) as e:
            raise OAError(f"OglądajAnime is not reachable: {e}", 502)
        if DEBUG:
            sys.stderr.write(f"[oa] {'POST' if body else 'GET'} {path} {dict(data or {}) if 'pass' not in (data or {}) else '(login)'}"
                             f" -> {r.status} {r.geturl()} {len(text)}b: {text[:300]!r}\n")
        if "/error/" in r.geturl():
            raise OAError("OglądajAnime refused the request (" + r.geturl().split("/error/", 1)[1] + ")", 502)
        return text

    def command(self, action, data, referer="/", in_body=False):
        if in_body:
            text = self.request("/manager.php", dict(data, action=action), referer, ajax=True)
        else:
            text = self.request("/manager.php?action=" + action, data, referer, ajax=True)
        try:
            obj = json.loads(text)
        except ValueError:
            raise OAError(f"OglądajAnime sent an unexpected answer to {action}", 502)
        return obj.get("data") if isinstance(obj, dict) else obj

    def ensure_session(self):
        if not any(c.name == "PHPSESSID" for c in self.jar):
            self.request("/")

    def logged_in(self):
        return any(c.name == "user_key" and c.value for c in self.jar)

    def login(self, user=None, pw=None):
        if not (user and pw):
            user, pw = credentials()
        if not user or not pw:
            raise OAError("OglądajAnime needs an account. Set your login and password in the settings "
                          "(oa_login and oa_pass in ~/.config/anime/config).", 401)
        with self.lock:
            self.jar.clear()
            self.request("/")  # session cookie
            res = self.command("login", {"login": user, "pass": pw})
            if res != "OK" or not self.logged_in():
                raise OAError(f"OglądajAnime login failed: {strip_tags(str(res or 'no answer'))}", 401)
            self.save()

    def ensure_login(self):
        if not self.logged_in():
            self.login()


client = None


def get_client():
    global client
    if client is None:
        client = Client()
    return client


def strip_tags(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def attrs(tag):
    return {k.lower(): html.unescape(v) for k, v in re.findall(r'([\w-]+)\s*=\s*"([^"]*)"', tag)}


# --- catalogue --------------------------------------------------------------

def search(query):
    """[{slug, id, title, type, image}]"""
    c = get_client()
    c.ensure_session()
    data = c.command("get_search", {"page": 1, "search_type": "name", "search": query})
    if not isinstance(data, str):
        return []
    out, seen = [], set()
    for block in re.split(r'class="[^"]*anime-item', data)[1:]:
        m = re.search(r"loadAnimePage\((\d+),\s*'([^']+)'\)", block)
        if not m or m.group(2) in seen:
            continue
        seen.add(m.group(2))
        alt = re.search(r'alt="([^"]*)"', block)
        h5 = re.search(r'<h5[^>]*>(.*?)</h5>', block, re.S)
        typ = re.search(r'badge[^"]*">([^<]+)<', block)
        img = re.search(r"src='([^']+)'", block)
        out.append({"slug": m.group(2), "id": int(m.group(1)),
                    "title": html.unescape(alt.group(1)) if alt and alt.group(1) else strip_tags(h5.group(1) if h5 else m.group(2)),
                    "type": typ.group(1).strip() if typ else "", "image": img.group(1) if img else ""})
    return out


def anime_page(slug, need_episodes=True):
    c = get_client()
    if need_episodes:
        c.ensure_login()
    page = c.request("/anime/" + urllib.parse.quote(slug))
    if need_episodes and 'id="ep_list"' not in page:
        # the session expired: log in again once
        c.login()
        page = c.request("/anime/" + urllib.parse.quote(slug))
    return page


def mal_id(slug):
    m = re.search(r"myanimelist\.net/anime/(\d+)", anime_page(slug, need_episodes=False))
    return int(m.group(1)) if m else None


def parse_episodes(page):
    m = re.search(r'<ul[^>]*id="ep_list"[^>]*>(.*?)</ul>', page, re.S)
    if not m:
        return []
    eps = []
    for li in re.finditer(r"<li\b([^>]*)>(.*?)</li>", m.group(1), re.S):
        a = attrs(li.group(1))
        if not a.get("ep_id"):
            continue
        try:
            num = float(a.get("value", ""))
        except ValueError:
            continue
        if num <= 0:  # trailers
            continue
        body = li.group(2)
        lang = re.search(r'<img[^>]*alt="([^"]*)"', body)
        text = strip_tags(" ".join(re.findall(r"<p[^>]*>(.*?)</p>", body, re.S))) or a.get("title", "")
        eps.append({"num": ("%g" % num), "id": a["ep_id"], "title": text,
                    "lang": (lang.group(1) if lang else "").lower()})
    eps.sort(key=lambda e: float(e["num"]))
    return eps


def episodes(slug):
    eps = parse_episodes(anime_page(slug))
    if not eps:
        raise OAError("OglądajAnime lists no episodes for this anime", 404)
    return eps


def parse_players(data):
    inner = json.loads(data) if isinstance(data, str) else data
    return [{"id": str(p["id"]), "host": host_of(p.get("url") or ""), "audio": (p.get("audio") or "").lower(),
             "sub": (p.get("sub") or "").lower(), "quality": str(p.get("quality") or ""),
             "group": (p.get("sub_group") or "").strip()} for p in inner["players"]]


def episode_path(slug, num):
    return f"/anime/{urllib.parse.quote(slug)}/{num}" if num is not None else "/anime/" + urllib.parse.quote(slug)


def players(slug, ep_id, num=None):
    """[{id, host, audio, sub, quality, group}]"""
    c = get_client()
    c.ensure_login()
    page = episode_path(slug, num)
    data = None
    for attempt in (0, 1):
        if attempt:
            c.login()
        c.request(page)
        data = c.command("get_player_list", {"id": ep_id}, page)
        try:
            return parse_players(data)
        except (ValueError, TypeError, KeyError, AttributeError):
            if isinstance(data, str) and "Odśwież" in data:
                # since late 2026 the site asks for a Cloudflare Turnstile check
                # (a captcha) before every player list; anime does not get past it
                raise OAError("OglądajAnime now asks for a captcha (Cloudflare Turnstile) before it lists "
                              "the players, so anime cannot play from it. Use ani-cli, or the site in a browser.", 503)
    raise OAError(f"OglądajAnime: {strip_tags(str(data))[:200] or 'no player list'}"
                  " (run with ANIME_OA_DEBUG=1 to see the answers)", 502)


def host_of(url):
    u = url.lower()
    if "//" in u:
        u = urllib.parse.urlparse(u).hostname or u
    for h in HOSTS:
        if h in u:
            return h
    return re.sub(r"^www\.|\..*$", "", u) or "?"


def embed(slug, player_id, num=None):
    c = get_client()
    c.ensure_login()
    data = c.command("change_player_url", {"id": player_id}, episode_path(slug, num))
    if not isinstance(data, str) or not data.startswith(("http", "//")):
        raise OAError(f"OglądajAnime gave no player address: {strip_tags(str(data))[:200]}", 502)
    return "https:" + data if data.startswith("//") else data


# --- choosing and extracting ------------------------------------------------

def height(q):
    m = re.search(r"\d+", q or "")
    return int(m.group(0)) if m else 0


def wanted(p, lang):
    """lang: dub = Polish audio (dubbing or voice-over), sub = Polish subtitles"""
    if lang == "dub":
        return p["audio"] == "pl"
    return p["sub"] == "pl" and p["audio"] != "pl"


def label(p):
    kind = "Polish audio" if p["audio"] == "pl" else ("Polish subtitles" if p["sub"] == "pl" else
                                                       f"audio {p['audio'] or '?'}, subtitles {p['sub'] or 'none'}")
    parts = [p["host"]]
    if p["quality"]:
        parts.append(p["quality"] if p["quality"].endswith("p") or not p["quality"].isdigit() else p["quality"] + "p")
    if p["group"]:
        parts.append(p["group"])
    return ", ".join(parts) + f" ({kind})"


def rank(ps, lang, quality="best"):
    """players in the order to try them; the other language only if none match"""
    pool = [p for p in ps if wanted(p, lang)] or [p for p in ps if p["audio"] == "pl" or p["sub"] == "pl"] or ps
    target = height(quality)

    def key(p):
        hi = HOSTS.index(p["host"]) if p["host"] in HOSTS else len(HOSTS)
        h = height(p["quality"])
        if quality == "worst":
            qk = h
        elif target:
            qk = abs(h - target) if h else 9999
        else:
            qk = -h
        return (hi, qk)
    return sorted(pool, key=key)


def ytdlp():
    exe = shutil.which("yt-dlp")
    if not exe:
        raise OAError("OglądajAnime needs yt-dlp to play the videos. Install it: https://github.com/yt-dlp/yt-dlp", 500)
    return exe


def extract(url, quality="best"):
    """yt-dlp: {video, referer, user_agent, hls}"""
    h = height(quality)
    fmt = "best" if not h else f"best[height<={h}]/best"
    if quality == "worst":
        fmt = "worst"
    try:
        p = subprocess.run([ytdlp(), "-j", "--no-playlist", "--no-warnings", "-f", fmt, url],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
    except subprocess.TimeoutExpired:
        raise OAError("yt-dlp took too long", 504)
    if p.returncode != 0:
        err = [ln for ln in p.stderr.splitlines() if ln.strip()]
        raise OAError(err[-1][:300] if err else "yt-dlp failed", 502)
    info = json.loads(p.stdout.splitlines()[-1])
    if "requested_formats" in info and not info.get("url"):
        info = dict(info, **info["requested_formats"][0])
    hdr = info.get("http_headers") or {}
    proto = info.get("protocol") or ""
    return {"video": info["url"], "referer": hdr.get("Referer") or url, "user_agent": hdr.get("User-Agent") or AGENT,
            "hls": "m3u8" in proto or ".m3u8" in info["url"].split("?")[0]}


def stream(slug, num, lang="dub", quality="best", pick=None, tries=4):
    """the first player that works: (link dict, ranked players, index tried)"""
    ep = next((e for e in episodes(slug) if e["num"] == str(num) or float(e["num"]) == float(num)), None)
    if not ep:
        raise OAError(f"Episode {num} is not on OglądajAnime", 404)
    ranked = rank(players(slug, ep["id"], ep["num"]), lang, quality)
    if not ranked:
        raise OAError(f"No players for episode {num}", 404)
    order = [pick] if pick is not None else list(range(min(tries, len(ranked))))
    errors = []
    for i in order:
        p = ranked[i]
        try:
            link = extract(embed(slug, p["id"], ep["num"]), quality)
            return dict(link, label=label(p)), ranked, i
        except OAError as e:
            errors.append(f"{p['host']}: {e}")
    raise OAError("No player worked. " + "; ".join(errors), 502)


# --- command line -----------------------------------------------------------

def main(argv):
    if not argv:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    cmd, args = argv[0], argv[1:]
    try:
        if cmd == "search" and args:
            for r in search(" ".join(args)):
                print(f"{r['slug']}\t{r['title']}\t{r['type']}")
        elif cmd == "episodes" and args:
            for e in episodes(args[0]):
                print(f"{e['num']}\t{e['id']}\t{e['title']}\t{e['lang']}")
        elif cmd == "players" and len(args) >= 2:
            for p in players(args[0], args[1], args[2] if len(args) > 2 else None):
                print("\t".join([p["id"], p["host"], p["audio"], p["sub"], p["quality"], p["group"]]))
        elif cmd == "stream" and len(args) >= 2:
            link, _, _ = stream(args[0], args[1], args[2] if len(args) > 2 else "dub",
                                args[3] if len(args) > 3 else "best")
            print("\t".join([link["video"], link["referer"], link["user_agent"], link["label"]]))
        elif cmd == "login":
            get_client().login()
            print("Logged in")
        else:
            print(__doc__.strip(), file=sys.stderr)
            return 2
    except OAError as e:
        print(str(e), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
