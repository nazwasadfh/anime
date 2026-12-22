#!/usr/bin/env python3
"""Download a whole series (English dub by default) into one .tar.gz.

    pack.py --anime <anime script> --id <anime id> --title <title> --episodes "1 2 3"
            [--mode dub] [--quality 480] [--jobs 3] [--out <folder>]

Speed and size: the episodes come at a low resolution as they are (no
re-encoding) when the site has them; when it has only larger ones, each is made smaller
with ffmpeg after it downloads (the graphics chip on a Mac, x264 at a fast preset
elsewhere) while the next ones download. Several episodes come at once, each in many parallel
pieces (yt-dlp); the archive compresses lightly (video does not compress further).
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
import tarfile
from concurrent.futures import ThreadPoolExecutor, as_completed

AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
lock = threading.Lock()


def say(text):
    with lock:
        print(text, file=sys.stderr, flush=True)


def links(anime, aid, ep, mode):
    """ani-cli's links: [{quality, server, video, referer, origin, hls, audio}]"""
    p = subprocess.run([anime, "--api", "links", aid, ep, mode], capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=120)
    out = []
    for line in p.stdout.splitlines():
        if ">" not in line:
            continue
        f = line.split("|") + [""] * 6
        q, _, rest = f[0].partition(" ")
        server, _, video = rest.partition(" ")
        out.append({"quality": q, "server": server, "video": video.lstrip(">"), "referer": f[1],
                    "origin": f[2], "hls": f[3] == "1", "audio": f[4]})
    if not out:
        err = [ln for ln in p.stderr.splitlines() if ln.strip()]
        raise RuntimeError(re.sub(r"\x1b\[[0-9;]*m", "", err[-1]) if err else f"no {mode} sources")
    return out


def choose(found, height):
    """the largest picture at or under the height; an HLS stream (any picture size, chosen
    later) before a too large file; the smallest file when nothing else is left"""
    num = [l for l in found if l["quality"].isdigit()]
    fit = sorted((l for l in num if int(l["quality"]) <= height), key=lambda l: int(l["quality"]))
    if fit:
        return fit[-1]
    hls = [l for l in found if l["hls"] or not l["quality"].isdigit()]
    if hls:
        return hls[0]
    return min(num, key=lambda l: int(l["quality"]))


def headers(link):
    h = {"User-Agent": AGENT}
    if link["referer"]:
        h["Referer"] = link["referer"]
    if link["origin"]:
        h["Origin"] = link["origin"]
    return h


def variant(url, hdr, height):
    """an HLS master playlist's stream at or under the height (for ffmpeg, which has no choice)"""
    try:
        text = urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=30).read().decode("utf-8", "replace")
    except OSError:
        return url
    if "#EXT-X-STREAM-INF" not in text:
        return url
    best, small = None, None
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if not line.startswith("#EXT-X-STREAM-INF"):
            continue
        m = re.search(r"RESOLUTION=\d+x(\d+)", line)
        h = int(m.group(1)) if m else 0
        uri = next((u for u in lines[i + 1:] if u and not u.startswith("#")), None)
        if not uri:
            continue
        uri = urllib.parse.urljoin(url, uri)
        if h <= height and (best is None or h > best[0]):
            best = (h, uri)
        if small is None or h < small[0]:
            small = (h, uri)
    return (best or small or (0, url))[1]


_picky = None


def picky(ffmpeg):
    """the sites hide HLS pieces under names like .jpg; newer ffmpeg refuses them unless
    told not to (ani-cli does the same)"""
    global _picky
    if _picky is None:
        p = subprocess.run([ffmpeg, "-hide_banner", "-h", "demuxer=hls"], capture_output=True, text=True)
        _picky = ["-extension_picky", "0"] if "extension_picky" in p.stdout else []
    return _picky


def fetch(link, dest, height):
    """one episode to dest (.mp4); yt-dlp when there is one (parallel pieces), else ffmpeg"""
    hdr = headers(link)
    ytdlp, ffmpeg = shutil.which("yt-dlp"), shutil.which("ffmpeg")
    if ytdlp and not link["audio"]:
        cmd = [ytdlp, "--no-warnings", "--quiet", "--no-part", "-N", "8", "--retries", "5", "--fragment-retries", "10",
               "--no-skip-unavailable-fragments",
               "-f", f"b[height<={height}]/bv*[height<={height}]+ba/w", "-o", dest, "--user-agent", hdr["User-Agent"]]
        if ffmpeg:
            cmd += ["--remux-video", "mp4"]
        for k in ("Referer", "Origin"):
            if k in hdr:
                cmd += ["--add-header", f"{k}:{hdr[k]}"]
        p = subprocess.run(cmd + [link["video"]], capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if p.returncode == 0:
            return
        err = [ln for ln in p.stderr.splitlines() if ln.strip()]
        ytdlp_err = "yt-dlp: " + (err[-1] if err else "failed")
        if os.path.exists(dest):
            os.remove(dest)
        if not ffmpeg:
            raise RuntimeError(ytdlp_err)
    else:
        ytdlp_err = ""
    if not ffmpeg:
        raise RuntimeError("needs yt-dlp or ffmpeg")
    head = "".join(f"{k}: {v}\r\n" for k, v in hdr.items())
    src = variant(link["video"], hdr, height) if link["hls"] or ".m3u8" in link["video"] else link["video"]
    cmd = [ffmpeg, "-nostdin", "-loglevel", "error", "-y", *picky(ffmpeg), "-headers", head, "-i", src]
    if link["audio"]:
        cmd += [*picky(ffmpeg), "-headers", head, "-i", link["audio"], "-map", "0:v:0", "-map", "1:a:0"]
    p = subprocess.run(cmd + ["-c", "copy", "-movflags", "+faststart", dest], capture_output=True, text=True)
    if p.returncode != 0:
        err = "ffmpeg: " + (p.stderr.strip().splitlines() or ["failed"])[-1]
        raise RuntimeError(f"{ytdlp_err}; {err}" if ytdlp_err else err)


# --- making it smaller ----------------------------------------------------------

encode_lock = threading.Lock()  # one encode at a time: each uses every processor core
_encoder = None


def probe_height(path):
    exe = shutil.which("ffprobe")
    if not exe:
        return 0
    p = subprocess.run([exe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=height",
                        "-of", "csv=p=0", path], capture_output=True, text=True)
    try:
        return int(p.stdout.strip().splitlines()[0])
    except (ValueError, IndexError):
        return 0


def encoder(ffmpeg):
    """the fastest H.264 encoder there is: the graphics chip's on a Mac, else x264 at a fast preset"""
    global _encoder
    if _encoder is None:
        have = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
        if sys.platform == "darwin" and "h264_videotoolbox" in have:
            _encoder = "h264_videotoolbox"
        elif "libx264" in have:
            _encoder = "libx264"
        else:
            _encoder = "h264"
    return _encoder


def shrink(src, dest, height):
    """src scaled down to the height, about 1.5 kbit/s a line (480p: 720 kbit/s, ~110 MB for 24 minutes)"""
    ffmpeg = shutil.which("ffmpeg")
    rate = int(height * 1.5)
    enc = encoder(ffmpeg)
    video = ["-c:v", enc, "-b:v", f"{rate}k", "-maxrate", f"{int(rate * 1.4)}k", "-bufsize", f"{rate * 2}k"]
    if enc == "libx264":
        video = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
                 "-maxrate", f"{rate}k", "-bufsize", f"{rate * 2}k"]
    cmd = [ffmpeg, "-nostdin", "-loglevel", "error", "-y", "-i", src, "-map", "0:v:0", "-map", "0:a:0?",
           "-vf", f"scale=-2:{height}", *video, "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "96k", "-ac", "2", "-movflags", "+faststart", dest]
    with encode_lock:
        p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError("making it smaller failed: " + (p.stderr.strip().splitlines() or ["ffmpeg"])[-1])


def safe(name):
    name = re.sub(r"\s*:\s*", " - ", name)
    return re.sub(r"\s+", " ", re.sub(r'[\\/*?"<>|]+', " ", name)).strip(" -") or "anime"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--anime", required=True)
    ap.add_argument("--id", required=True)
    ap.add_argument("--title", required=True)
    ap.add_argument("--episodes", required=True)
    ap.add_argument("--mode", default="dub")
    ap.add_argument("--quality", type=int, default=1080)
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--out", default=".")
    ap.add_argument("--shrink", action="store_true", help="re-encode episodes larger than --quality")
    a = ap.parse_args()

    eps = a.episodes.split()
    title = safe(a.title)
    width = max(2, len(str(len(eps))))
    zpath = os.path.join(a.out, f"{title} ({'English dub' if a.mode == 'dub' else a.mode}, {a.quality}p).tar.gz")
    tmp = tempfile.mkdtemp(prefix="anime-pack-", dir=a.out)
    done, failed, total = {}, [], 0

    def one(ep):
        name = f"{title} - E{ep.zfill(width) if ep.isdigit() else ep}.mp4"
        dest = os.path.join(tmp, name)
        found = links(a.anime, a.id, ep, a.mode)
        first = choose(found, a.quality)
        errors = []
        # the best fit first, then the other servers
        for link in [first] + [l for l in found if l is not first]:
            try:
                fetch(link, dest, a.quality)
                break
            except RuntimeError as e:
                errors.append(f"{link['server']}: {e}")
        else:
            raise RuntimeError("; ".join(errors))
        h = probe_height(dest)
        note = ""
        # the site had nothing at the height: make it smaller here (the next episodes
        # keep downloading meanwhile)
        if h > a.quality + 40 and a.shrink and shutil.which("ffmpeg"):
            big = os.path.getsize(dest)
            small = dest + ".small.mp4"
            try:
                shrink(dest, small, a.quality)
            finally:
                if os.path.exists(small) and os.path.getsize(small) >= big:
                    os.remove(small)  # no gain: keep the original
            if os.path.exists(small):
                os.replace(small, dest)
                note = f" (the site had {h}p only, {big / 1e6:.0f} MB; made smaller)"
        elif h > a.quality + 40:
            note = f" ({h}p: the site had no smaller one)"
        return name, dest, note

    say(f"Downloading {len(eps)} episodes of {a.title}, {a.mode}, up to {a.quality}p, {a.jobs} at a time")
    try:
        with ThreadPoolExecutor(max(1, a.jobs)) as ex, tarfile.open(zpath, "w:gz", compresslevel=1) as z:
            jobs = {ex.submit(one, ep): ep for ep in eps}
            for j in as_completed(jobs):
                ep = jobs[j]
                try:
                    name, dest, note = j.result()
                except Exception as e:  # one episode failing does not stop the rest
                    failed.append(ep)
                    say(f"  episode {ep}: failed ({str(e)[:120]})")
                    continue
                size = os.path.getsize(dest)
                total += size
                # into the archive right away, so the disk holds each episode once
                z.add(dest, f"{title}/{name}")
                os.remove(dest)
                done[ep] = size
                say(f"  [{len(done) + len(failed)}/{len(eps)}] episode {ep}: {size / 1e6:.0f} MB{note}")
    except KeyboardInterrupt:
        say("Stopped.")
        shutil.rmtree(tmp, ignore_errors=True)
        return 130
    shutil.rmtree(tmp, ignore_errors=True)
    if not done:
        os.remove(zpath)
        say("Nothing was downloaded.")
        return 1
    say(f"Saved {zpath}: {len(done)} episodes, {total / 1e6:.0f} MB "
        f"({total / len(done) / 1e6:.0f} MB an episode)")
    if failed:
        say(f"Failed: episodes {' '.join(sorted(failed, key=lambda e: float(e) if e.replace('.', '').isdigit() else 0))}. "
            "Run it again with -r for those.")
    print(zpath)
    return 0


if __name__ == "__main__":
    sys.exit(main())
