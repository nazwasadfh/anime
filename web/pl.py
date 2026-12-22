#!/usr/bin/env python3
"""Polish (beta): Polish subtitles and audio, gathered from several places.

No Polish site hosts video itself: they link players on other hosts (cda.pl,
vk, dailymotion, sibnet, ...), and yt-dlp gets the video from those. Sources,
tried in this order:

  docchi   api.docchi.pl, a public catalogue of Polish fansub players,
           matched by the MyAnimeList id
  cda      a search on cda.pl for "<title> <episode>"
  youtube  a YouTube search (through yt-dlp), when nothing else was found

The searches are guesses: a result must carry the title and the episode
number and last 15 to 40 minutes. Not every anime has a Polish version.

Used by the web server (import) and by the `anime` script:

    pl.py search <query>               MyAnimeList id TAB title TAB episodes
    pl.py episodes <mal id>            episode numbers
    pl.py players <mal id> <episode>   source TAB host TAB group TAB url
    pl.py stream <mal id> <episode> [quality] [sub|dub] [pick]
                                       url TAB referer TAB user agent TAB label

Python standard library only; yt-dlp is needed to play.
SPDX-License-Identifier: GPL-3.0-or-later
"""

import html
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import hosts

DOCCHI = os.environ.get("ANIME_DOCCHI_URL") or "https://api.docchi.pl/v1"
CDA = os.environ.get("ANIME_CDA_URL") or "https://www.cda.pl"
ANILIST = os.environ.get("ANIME_ANILIST_URL") or "https://graphql.anilist.co"
AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
API_AGENT = "anime (https://github.com/nazwasadfh/anime)"
YOUTUBE = os.environ.get("ANIME_PL_YOUTUBE", "1") != "0"

# hosts in the order to try them; mega cannot be streamed
HOSTS = ["cda", "dailymotion", "vk", "sibnet", "rumble", "ok.ru", "voe", "vidara", "savefiles", "veev",
         "streamwish", "packed", "mp4upload", "streamtape", "lulustream", "gdrive", "youtube"]
# mega cannot be streamed; filemoon asks for a proof-of-work and browser checks;
# sibnet refuses everyone outside Russia ("forbidden by administrative rules")
SKIP = ("mega", "filemoon", "sibnet")
JUNK = re.compile(r"zwiastun|trailer|teaser|\bamv\b|opening|ending|\bop\b|\bed\b|reakcj|recenzj|podcast|"
                  r"review|reaction|\bpv\b|promo|shorts|\bost\b|cover|edit\b|fandub|parod|tutorial|piano|omówieni|omowieni|"
                  r"\bminut|gameplay|let.?s play|walkthrough|playthrough|nuzlocke|\bgra\b|\bgry\b|\brecap|streszcz", re.I)


class PLError(Exception):
    def __init__(self, msg, status=502):
        super().__init__(msg)
        self.status = status


def fetch(url, data=None, headers=None, timeout=20):
    h = {"User-Agent": API_AGENT}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(8 << 20).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise PLError(f"{urllib.parse.urlparse(url).hostname} answered HTTP {e.code}")
    except (urllib.error.URLError, OSError) as e:
        raise PLError(f"Could not reach {urllib.parse.urlparse(url).hostname}: {getattr(e, 'reason', e)}")


def fetch_json(url):
    text = fetch(url)
    if text is None:
        return None
    try:
        return json.loads(text)
    except ValueError:
        raise PLError(f"{urllib.parse.urlparse(url).hostname} sent an unexpected answer")


def norm(s):
    s = unicodedata.normalize("NFKD", (s or "").lower().replace("ł", "l"))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


# --- the anime ----------------------------------------------------------------

class Show:
    """what the sources need to know: MyAnimeList id, titles, episode count"""

    def __init__(self, mal, titles, count=0):
        self.mal = int(mal) if mal else 0
        seen, self.titles = set(), []
        for t in titles:
            if t and norm(t) and norm(t) not in seen:
                seen.add(norm(t))
                self.titles.append(t)
        self.count = int(count or 0)
        self.skipped = set()  # hosts of players that cannot be played

    @property
    def name(self):
        return self.titles[0] if self.titles else f"MAL {self.mal}"


def anilist_show(mal):
    q = """query($m:Int){ Media(idMal:$m, type:ANIME){ title { romaji english } synonyms episodes
           nextAiringEpisode { episode } } }"""
    text = fetch(ANILIST, json.dumps({"query": q, "variables": {"m": int(mal)}}).encode(),
                 {"Content-Type": "application/json", "Accept": "application/json"})
    m = ((json.loads(text or "{}").get("data") or {}).get("Media")) or {}
    if not m:
        raise PLError(f"No anime with the MyAnimeList id {mal}", 404)
    t = m["title"]
    count = m.get("episodes") or ((m.get("nextAiringEpisode") or {}).get("episode", 1) - 1)
    return Show(mal, [t.get("romaji"), t.get("english")] + (m.get("synonyms") or [])[:3], count)


def search(q):
    """AniList search: [(mal, title, episodes)]"""
    gq = """query($q:String){ Page(perPage:25){ media(search:$q, type:ANIME, isAdult:false){
            idMal title { romaji english } episodes } } }"""
    text = fetch(ANILIST, json.dumps({"query": gq, "variables": {"q": q}}).encode(),
                 {"Content-Type": "application/json", "Accept": "application/json"})
    media = (((json.loads(text or "{}").get("data") or {}).get("Page") or {}).get("media")) or []
    return [(m["idMal"], m["title"].get("english") or m["title"].get("romaji") or "?", m.get("episodes") or 0)
            for m in media if m.get("idMal")]


# --- docchi -----------------------------------------------------------------

_slugs = {}


def docchi_slug(show):
    if show.mal in _slugs:
        return _slugs[show.mal]
    slug = None
    keys = [str(show.mal)] if show.mal else []
    keys += show.titles[:3]
    for key in keys:
        try:
            items = fetch_json(f"{DOCCHI}/series/related/{urllib.parse.quote(key)}") or []
        except PLError:
            continue
        hit = next((i for i in items if isinstance(i, dict) and show.mal and i.get("mal_id") == show.mal), None)
        if hit:
            slug = hit["slug"]
            break
    _slugs[show.mal] = slug
    return slug


def docchi_episodes(show):
    slug = docchi_slug(show)
    if not slug:
        return []
    data = fetch_json(f"{DOCCHI}/episodes/count/{urllib.parse.quote(slug)}") or []
    return sorted({e["anime_episode_number"] for e in data if isinstance(e, dict) and e.get("anime_episode_number")})


def host_of(url, given=""):
    u = (urllib.parse.urlparse(url).hostname or "").lower()
    g = (given or "").lower().replace(" ", "")
    if "googledrive" in g or "gdrive" in g or "drive.google" in u:
        return "gdrive"
    if "youtu" in u:
        return "youtube"
    if "filemoon" in g or u.startswith("byse") or "filemoon" in u:
        return "filemoon"
    k = hosts.kind(url)
    if k:
        return {"savefiles": "bigwarp" if "bigwarp" in u else "savefiles", "packed": g or "packed"}.get(k, k)
    for h in HOSTS + list(SKIP):
        if h in u or h.replace(".", "") == g:
            return h
    return g or re.sub(r"^www\.|\..*$", "", u) or "?"


def docchi_players(show, num):
    slug = docchi_slug(show)
    if not slug:
        return []
    data = fetch_json(f"{DOCCHI}/episodes/find/{urllib.parse.quote(slug)}/{num}") or []
    out = []
    for p in data if isinstance(data, list) else []:
        url = (p.get("player") or "").strip()
        if not url.startswith(("http://", "https://", "//")):
            continue
        url = "https:" + url if url.startswith("//") else url
        m = re.match(r"https?://ebd\.cda\.pl/[^/]+/([0-9a-z]+)", url)
        if m:
            url = f"https://www.cda.pl/video/{m.group(1)}"
        host = host_of(url, p.get("player_hosting"))
        if host in SKIP:
            show.skipped.add(host)
            continue
        group = re.sub(r"\s+", " ", p.get("translator_title") or "").strip()
        out.append({"source": "docchi", "host": host, "group": group, "url": url, "audio": audio_of(group)})
    return out


# --- searches ---------------------------------------------------------------

def duration(text):
    parts = [int(x) for x in re.findall(r"\d+", text or "")]
    secs = 0
    for x in parts[-3:]:
        secs = secs * 60 + x
    return secs


# words that may stand between the title and the episode number
FILLER = {"odcinek", "odc", "ep", "episode", "e", "pl", "polski", "polska", "tv", "napisy", "dubbing", "dub", "lektor",
          "hd", "fhd", "sd", "sezon", "season", "seria", "cz", "czesc", "anime", "x264", "web", "dl"}


def matches(show, title, num, secs):
    """a search result is this episode: the title, then only words like "odcinek",
    "sezon 1" or "PL", then the episode number; and a plausible length"""
    if secs and not 15 * 60 <= secs <= 40 * 60:
        return False
    t = norm(title)
    if not t or JUNK.search(title):
        return False
    want = int(float(num))
    for name in show.titles:
        n = norm(name)
        i = t.find(n)
        if len(n) < 3 or i < 0:
            continue
        words = t[i + len(n):].split()
        marked = False  # "odcinek", "ep": then an episode title may follow the number
        for k, word in enumerate(words):
            m = re.fullmatch(r"s\d+e(\d+)|(ep|e|odc)?(\d+)", word)
            if m:
                ep = int(m.group(1) or m.group(3))
                if ep == want:
                    # a bare number right after the title: nothing but filler after it ("Dragonball 2 xenoverse")
                    return bool(m.group(1) or m.group(2) or marked or
                                all(w in FILLER or re.fullmatch(r"\d+p?", w) for w in words[k + 1:]))
                if word.startswith("s") or ep in (480, 720, 1080, 2160) or 1900 < ep < 2100 or ep < 10 and want > 9:
                    continue  # a season, a quality, a year
                if len(m.group(3) or "") <= 2:
                    continue  # "sezon 2", "cz 1"
                break
            if word not in FILLER and not re.fullmatch(r"\d+p", word):
                break
            marked = marked or word in ("odcinek", "odc", "ep", "episode", "e")
    return False


def audio_of(text):
    """dubbing, lektor (voice-over) or napisy (subtitles), from a title or a group name"""
    t = (text or "").lower()
    if re.search(r"dubbing|\bdub\b|pl ?dub|dubbingiem", t):
        return "dub"
    if re.search(r"lektor|voice.?over", t):
        return "lektor"
    return "sub"


def cda_page(q):
    q = re.sub(r"\s+", "_", norm(q))
    try:
        return fetch(f"{CDA}/video/show/{urllib.parse.quote(q)}", headers={"User-Agent": AGENT}) or ""
    except PLError:
        return ""


def cda_search(show, num):
    """cda.pl: the title and the episode, and the same with "dubbing" and "lektor" """
    queries = []
    for name in show.titles[:2]:
        queries += [f"{name} {num}", f"{name} odcinek {num} dubbing", f"{name} odcinek {num} lektor"]
    with ThreadPoolExecutor(6) as ex:
        pages = list(ex.map(cda_page, queries))
    out, seen = [], set()
    for page in pages:
        for m in re.finditer(r'<a[^>]*href="(/video/[0-9a-z]{6,})"[^>]*>(.*?)</a>', page, re.S):
            vid, inner = m.group(1), m.group(2)
            text = html.unescape(re.sub(r"<[^>]+>", " ", inner)).strip()
            if not text or vid in seen or re.fullmatch(r"[\d:\s]+|Nowość.*", text):
                continue
            # the length is in the card around the link
            around = page[max(0, m.start() - 1500):m.start()]
            times = re.findall(r'class="timeElem">\s*([\d:]+)', around)
            secs = duration(times[-1]) if times else 0
            if matches(show, text, num, secs):
                seen.add(vid)
                out.append({"source": "cda", "host": "cda", "group": text[:80], "url": CDA + vid,
                            "audio": audio_of(text)})
    return out[:6]


def yt_query(q):
    exe = shutil.which("yt-dlp")
    try:
        p = subprocess.run([exe, "-j", "--flat-playlist", "--no-warnings", f"ytsearch10:{q}"],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=40)
    except subprocess.TimeoutExpired:
        return []
    out = []
    for line in p.stdout.splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def youtube_search(show, num):
    """YouTube: Polish dubbing and voice-over of older series are mostly there"""
    if not shutil.which("yt-dlp") or not YOUTUBE or not show.titles:
        return []
    name = show.titles[0]
    with ThreadPoolExecutor(2) as ex:
        results = list(ex.map(yt_query, [f"{name} odcinek {num} dubbing pl", f"{name} odcinek {num} lektor pl"]))
    out, seen = [], set()
    for v in (x for r in results for x in r):
        title = v.get("title") or ""
        if v.get("id") in seen or not re.search(r"\bpl\b|polsk|dubbing|lektor|napisy", title, re.I):
            continue
        if matches(show, title, num, int(v.get("duration") or 0)):
            seen.add(v.get("id"))
            out.append({"source": "youtube", "host": "youtube", "group": title[:80], "audio": audio_of(title),
                        "url": v.get("url") or f"https://www.youtube.com/watch?v={v.get('id')}"})
    return out[:4]


# --- together ---------------------------------------------------------------

def episodes(show):
    """docchi's episode numbers and every other episode of the anime"""
    try:
        eps = docchi_episodes(show)
    except PLError:
        eps = []
    # the rest of the episodes too: the searches may find them
    eps = sorted(set(eps) | set(range(1, show.count + 1)))
    return [str(e) for e in eps]


def players(show, num):
    """every candidate for the episode, in the order to try them: dubbing first,
    then voice-over, then subtitles"""
    found, errors = [], []
    with ThreadPoolExecutor(3) as ex:
        jobs = [ex.submit(fn, show, num) for fn in (docchi_players, cda_search, youtube_search)]
        for j in jobs:
            try:
                found += j.result()
            except PLError as e:
                errors.append(str(e))
    if not found and errors:
        raise PLError("; ".join(errors))

    def key(p):
        return ({"dub": 0, "lektor": 1}.get(p.get("audio"), 2), {"docchi": 0, "cda": 1, "youtube": 2}[p["source"]],
                HOSTS.index(p["host"]) if p["host"] in HOSTS else len(HOSTS))
    return sorted(found, key=key)


AUDIO = {"dub": "Polish dub", "lektor": "Polish voice-over", "sub": "Polish subtitles"}


def label(p):
    parts = [p["host"]]
    if p["group"]:
        parts.append(p["group"])
    if p["source"] != "docchi":
        parts.append(f"{p['source']} search")
    return AUDIO.get(p.get("audio"), AUDIO["sub"]) + ": " + ", ".join(parts)


def height(q):
    m = re.search(r"\d+", q or "")
    return int(m.group(0)) if m else 0


def extract(url, quality="best"):
    """{video, referer, user_agent, origin, hls, dash}: hosts.py, else yt-dlp"""
    try:
        got = hosts.resolve(url)
    except hosts.HostError as e:
        raise PLError(str(e))
    if got:
        path = got["video"].split("?")[0]
        return dict(got, hls=".m3u8" in path, dash=path.endswith(".mpd"))
    exe = shutil.which("yt-dlp")
    if not exe:
        raise PLError("Polish needs yt-dlp to play the videos. Install it: https://github.com/yt-dlp/yt-dlp", 500)
    # one file or HLS: browsers cannot play DASH
    h = height(quality)
    nd = "[protocol!*=dash]"
    if quality == "worst":
        fmt = f"worst{nd}/worst"
    else:
        fmt = (f"best[height<={h}]{nd}/" if h else "") + f"best{nd}/best"
    try:
        p = subprocess.run([exe, "-j", "--no-playlist", "--no-warnings", "-f", fmt, url],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
    except subprocess.TimeoutExpired:
        raise PLError("yt-dlp took too long", 504)
    if p.returncode != 0:
        err = [ln for ln in p.stderr.splitlines() if ln.strip()]
        msg = re.sub(r"^ERROR:\s*(\[[^]]*\]\s*)?", "", err[-1]) if err else "yt-dlp failed"
        raise PLError(re.sub(r"\s*\(caused by .*$", "", msg)[:200], 502)
    info = json.loads(p.stdout.splitlines()[-1])
    if "requested_formats" in info and not info.get("url"):
        info = dict(info, **info["requested_formats"][0])
    hdr = info.get("http_headers") or {}
    proto = info.get("protocol") or ""
    path = info["url"].split("?")[0]
    return {"video": info["url"], "referer": hdr.get("Referer") or url, "user_agent": hdr.get("User-Agent") or AGENT,
            "origin": "", "hls": "m3u8" in proto or path.endswith(".m3u8"), "dash": "dash" in proto or ".mpd" in path}


def wanted(p, audio):
    """audio: sub = Japanese audio with Polish subtitles; dub = Polish audio (dubbing or voice-over)"""
    return (p.get("audio") in ("dub", "lektor")) == (audio == "dub")


def stream(show, num, quality="best", pick=None, tries=5, audio="sub", found=None):
    """the first player that works: (link, players, index); found: players(show, num) already"""
    ps = [p for p in (players(show, num) if found is None else found) if wanted(p, audio)]
    kind = "Polish dub" if audio == "dub" else "Polish subtitles"
    if not ps:
        if show.skipped and audio == "sub":
            raise PLError(f"Episode {num} has Polish players only on {', '.join(sorted(show.skipped))}, "
                          "which do not work (sibnet blocks everyone outside Russia, filemoon needs a browser, "
                          "mega cannot be streamed)", 404)
        raise PLError(f"No {kind} was found for episode {num}", 404)
    if pick is not None and not 0 <= pick < len(ps):
        raise PLError("No such player", 400)
    order = [pick] if pick is not None else list(range(min(tries, len(ps))))
    errors = []
    for i in order:
        try:
            link = dict(extract(ps[i]["url"], quality), label=label(ps[i]))
        except PLError as e:
            errors.append(f"{ps[i]['host']}: {str(e)[:90]}")
            continue
        return link, ps, i
    raise PLError("No player worked. " + "; ".join(errors), 502)


# --- command line -----------------------------------------------------------

def main(argv):
    if not argv:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    cmd, args = argv[0], argv[1:]
    try:
        if cmd == "search" and args:
            for mal, title, count in search(" ".join(args)):
                print(f"{mal}\t{title}\t{count}")
        elif cmd == "episodes" and args:
            print("\n".join(episodes(anilist_show(args[0]))))
        elif cmd == "players" and len(args) >= 2:
            for p in players(anilist_show(args[0]), args[1]):
                print("\t".join([p["source"], p["host"], p["group"], p["url"]]))
        elif cmd == "stream" and len(args) >= 2:
            audio = args[3] if len(args) > 3 and args[3] in ("sub", "dub") else "sub"
            pick = int(args[4]) if len(args) > 4 and args[4].isdigit() else None
            link, _, _ = stream(anilist_show(args[0]), args[1], args[2] if len(args) > 2 else "best", pick, audio=audio)
            print("\t".join([link["video"], link["referer"], link["user_agent"], link["label"]]))
        else:
            print(__doc__.strip(), file=sys.stderr)
            return 2
    except PLError as e:
        print(str(e), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
