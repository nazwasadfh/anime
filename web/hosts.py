"""Video hosts that yt-dlp does not read: the address of the video in an embed.

resolve(url) -> {video, referer, user_agent, origin} or None when the host is
not one of these (then yt-dlp is tried). Raises HostError when it is one of
these but the video is gone.

Python standard library only.
SPDX-License-Identifier: GPL-3.0-or-later
"""

import base64
import binascii
import json
import re
import urllib.error
import urllib.parse
import urllib.request

AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


class HostError(Exception):
    pass


def get(url, data=None, headers=None, timeout=20):
    h = {"User-Agent": AGENT, "Accept-Language": "en-US,en;q=0.9"}
    h.update(headers or {})
    if isinstance(data, dict):
        data = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=data, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(4 << 20).decode("utf-8", errors="replace"), r.geturl()
    except urllib.error.HTTPError as e:
        body = e.read(4000).decode("utf-8", errors="replace")
        if "ddos-guard" in body.lower() or "cf-chl" in body or "Just a moment" in body:
            raise HostError(f"{urllib.parse.urlparse(url).hostname} asks for a browser check, skipped")
        raise HostError(f"{urllib.parse.urlparse(url).hostname} answered HTTP {e.code}")
    except (urllib.error.URLError, OSError) as e:
        raise HostError(f"could not reach {urllib.parse.urlparse(url).hostname}: {getattr(e, 'reason', e)}")


def origin(url):
    p = urllib.parse.urlparse(url)
    return f"{p.scheme}://{p.netloc}"


def link(video, page, extra_origin=True):
    return {"video": video, "referer": page, "user_agent": AGENT, "origin": origin(page) if extra_origin else ""}


def media_id(url):
    path = urllib.parse.urlparse(url).path.rstrip("/")
    return re.sub(r"\.html?$", "", path.split("/")[-1])


# --- packed JavaScript: eval(function(p,a,c,k,e,d){...}('...',a,c,'..'.split('|')))

_DIGITS = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"


def unpack(html):
    out = []
    for m in re.finditer(r"}\s*\(\s*'((?:[^'\\]|\\.)*)'\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*'((?:[^'\\]|\\.)*)'\.split\('\|'\)", html):
        payload, radix, count, words = m.group(1), int(m.group(2)), int(m.group(3)), m.group(4).split("|")
        payload = payload.replace("\\'", "'").replace("\\\\", "\\")

        def word(w):
            n = 0
            for ch in w.group(0):
                d = _DIGITS.find(ch)
                if d < 0 or d >= radix:
                    return w.group(0)
                n = n * radix + d
            return words[n] if n < len(words) and n < count and words[n] else w.group(0)
        out.append(re.sub(r"\b\w+\b", word, payload))
    return "\n".join(out)


def jw_source(text):
    """the first stream in a JW Player setup: sources:[{file:"..."}] or "hls2":"..." """
    m = re.search(r'var\s+links\s*=\s*(\{[^}]+\})', text)
    if m:
        try:
            links = json.loads(m.group(1))
            src = links.get("hls4") or links.get("hls2") or next(iter(links.values()), None)
            if src:
                return src
        except ValueError:
            pass
    m = re.search(r'''sources\s*:\s*\[\s*\{\s*["']?file["']?\s*:\s*["']([^"']+)''', text)
    if m:
        return m.group(1)
    m = re.search(r'''["']?file["']?\s*:\s*["']([^"']+\.(?:m3u8|mp4)[^"']*)''', text)
    return m.group(1) if m else None


# --- voe ----------------------------------------------------------------------

def voe_decode(s):
    s = s.translate(str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
                                  "NOPQRSTUVWXYZABCDEFGHIJKLMnopqrstuvwxyzabcdefghijklm"))
    for pat in ("@$", "^^", "~@", "%?", "*~", "!!", "#&"):
        s = s.replace(pat, "_")
    s = s.replace("_", "")
    s = base64.b64decode(s + "=" * (-len(s) % 4)).decode("latin-1")
    s = "".join(chr(ord(c) - 3) for c in s)[::-1]
    return json.loads(base64.b64decode(s + "=" * (-len(s) % 4)).decode("latin-1"))


def voe(url):
    page, final = get(url)
    m = re.search(r"window\.location\.href\s*=\s*'([^']+)'", page[:3000])
    if m:
        page, final = get(m.group(1), headers={"Referer": url})
    m = re.search(r'<script type="application/json">\s*\["(.*?)"\]\s*</script>', page, re.S)
    if not m:
        raise HostError("voe: the video is gone")
    try:
        data = voe_decode(m.group(1))
    except (ValueError, binascii.Error, UnicodeDecodeError):
        raise HostError("voe: the page changed")
    mp4 = next((f.get("file") for f in data.get("fallback") or [] if isinstance(f, dict)
                and str(f.get("type", "")).lower() == "mp4" and f.get("file")), None)
    video = mp4 or data.get("source") or data.get("direct_access_url")
    if not video:
        raise HostError("voe: no video in the page")
    return link(urllib.parse.urljoin(final, video), final, False)


# --- veev ---------------------------------------------------------------------

def veev_lzw(text):
    out, lut, n, c = [text[0]], {}, 256, text[0]
    for ch in text[1:]:
        code = ord(ch)
        nc = ch if code < 256 else lut.get(code, c + c[0])
        out.append(nc)
        lut[n] = c + nc[0]
        n += 1
        c = nc
    return "".join(out)


def veev_steps(key):
    digits = [int(x) if x.isdigit() else 0 for x in key]
    count = digits.pop(0) if digits else 0
    steps = []
    for _ in range(count):
        if digits:
            steps.insert(0, digits.pop(0))
    return steps


def veev(url):
    vid = media_id(url)
    page_url = f"{origin(url)}/e/{vid}"
    page, final = get(page_url)
    vid = media_id(final) or vid
    tokens = re.findall(r'''[\.\s'](?:fc|_vvto\[[^\]]*)(?:['\]]*)?\s*[:=]\s*['"]([^'"]+)''', page)
    for tok in reversed(tokens):
        key = veev_lzw(tok)
        if key == tok:
            continue
        q = urllib.parse.urlencode({"op": "player_api", "cmd": "gi", "file_code": vid, "ch": key, "ie": 1})
        text, _ = get(urllib.parse.urljoin(final, "/dl") + "?" + q, headers={"Referer": final})
        try:
            f = json.loads(text).get("file") or {}
        except ValueError:
            continue
        if f.get("file_status") != "OK" or not f.get("dv"):
            continue
        s = veev_lzw(f["dv"][0].get("s") or "")
        for step in veev_steps(key):
            if step == 1:
                s = s[::-1]
            s = binascii.unhexlify(s).decode("utf-8").replace("dXRmOA==", "")
        if s.startswith("http"):
            return link(s, final, False)
    raise HostError("veev: the video is gone")


# --- vidara / streamix ----------------------------------------------------------

def vidara(url):
    host = origin(url)
    api = f"{host}/ajax/stream" if "stmix" in host or "streamix" in host else f"{host}/api/stream"
    text, _ = get(api, json.dumps({"filecode": media_id(url), "device": "web"}).encode(),
                  {"Referer": url, "Origin": host, "Content-Type": "application/json"})
    try:
        video = json.loads(text).get("streaming_url")
    except ValueError:
        video = None
    if not video:
        raise HostError("vidara: the video is gone")
    return link(video, url)


# --- savefiles / bigwarp / streamhg -----------------------------------------------

def savefiles(url):
    host = origin(url)
    text, _ = get(f"{host}/dl", {"op": "embed", "file_code": media_id(url), "auto": "0"},
                  {"Referer": url, "Origin": host})
    video = jw_source(text + unpack(text))
    if not video:
        raise HostError(f"{urllib.parse.urlparse(url).hostname}: the video is gone")
    return link(urllib.parse.urljoin(host, video), host + "/")


# --- streamwish and its mirrors, and other packed JW Player pages -------------------

WISH_MIRRORS = ["hanerix.com", "vibuxer.com", "audinifer.com"]


def packed_page(url, mirrors=()):
    vid = media_id(url)
    tried = []
    for page_url in [url] + [f"https://{m}/e/{vid}" for m in mirrors]:
        try:
            page, final = get(page_url, headers={"Referer": origin(page_url) + "/"})
        except HostError as e:
            tried.append(str(e))
            continue
        video = jw_source(page + "\n" + unpack(page))
        if video:
            return link(urllib.parse.urljoin(final, video), final)
    raise HostError(f"{urllib.parse.urlparse(url).hostname}: the video is gone" + (f" ({tried[-1]})" if tried else ""))


# --- which host -------------------------------------------------------------------

def kind(url):
    h = (urllib.parse.urlparse(url).hostname or "").lower()
    if h.startswith("www."):
        h = h[4:]
    if re.match(r"(voe\.sx|voeunblock\d*\.com)$", h) or "voe" in h.split(".")[0]:
        return "voe"
    if h in ("veev.to", "poophq.com", "doods.to"):
        return "veev"
    if "vidara" in h or h in ("vidavaca.cc", "streamix.so", "stmix.io", "viewdara.com", "vidchampions.com"):
        return "vidara"
    if "bigwarp" in h or h in ("savefiles.com", "bgwp.cc", "streamhls.to", "hglink.to"):
        return "savefiles"
    if "wish" in h or h in ("hgcloud.to", "dhcplay.com", "hgbazooka.com", "ghbrisk.com", "iplayerhls.com",
                            "swdyu.com", "cybervynx.com", "davioad.com") or h in WISH_MIRRORS:
        return "streamwish"
    if any(x in h for x in ("vidhide", "earnvid", "filelions", "lulu", "rpmvid", "vidguard", "turbovid")):
        return "packed"
    return None


def too_short(got):
    """some hosts send a short clip in place of the episode: an mp4 under 20 MB"""
    if ".mp4" not in got["video"].split("?")[0]:
        return False
    req = urllib.request.Request(got["video"], method="HEAD", headers={"User-Agent": AGENT, "Referer": got["referer"]})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            size = int(r.headers.get("Content-Length") or 0)
    except (urllib.error.URLError, OSError, ValueError):
        return False
    return 0 < size < 20 << 20


def resolve(url):
    got = _resolve(url)
    if got and too_short(got):
        raise HostError(f"{urllib.parse.urlparse(url).hostname} sent a short clip, not the episode")
    return got


def _resolve(url):
    k = kind(url)
    if k == "voe":
        return voe(url)
    if k == "veev":
        return veev(url)
    if k == "vidara":
        return vidara(url)
    if k == "savefiles":
        return savefiles(url)
    if k == "streamwish":
        return packed_page(url, WISH_MIRRORS)
    if k == "packed":
        return packed_page(url)
    return None


if __name__ == "__main__":
    import sys
    for u in sys.argv[1:]:
        try:
            print(u, resolve(u))
        except HostError as e:
            print(u, "ERROR", e)
