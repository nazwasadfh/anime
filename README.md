<h1 align="center">anime</h1>

<p align="center">
  <b>An easier front end for <a href="https://github.com/pystardust/ani-cli">ani-cli</a>, with a Jellyfin-like browser on localhost.</b>
</p>

<p align="center">
  <img alt="License: GPL-3.0" src="https://img.shields.io/badge/license-GPL--3.0-blue">
  <img alt="POSIX sh" src="https://img.shields.io/badge/shell-POSIX%20sh-4EAA25">
  <img alt="Python 3 stdlib" src="https://img.shields.io/badge/web-python3%20stdlib-3776AB">
</p>

---

`anime` wraps the ani-cli you already have:

- **A web browser for your anime**, served on `localhost`: trending and seasonal rows,
  posters, descriptions, genres, a filterable catalogue, episode lists with watched
  marks, "continue watching" with resume positions, and a player in the browser. Any
  episode can also open in mpv/vlc with one click.
- **A menu** for everything ani-cli can do: search, continue, history, downloads,
  next-episode countdown, settings and updates. No flags to remember.
- **Saved settings**: sub or dub, quality, player, skip intro, download folder.
- **Everything else works as in ani-cli**: unknown options and queries are passed to it.

History is shared with ani-cli, so `ani-cli -c` and `anime` continue from the same place.

## Requirements

- [ani-cli](https://github.com/pystardust/ani-cli) (tested with 5.2.4)
- `curl`, `sed`, `grep`, `awk`, `tar`
- [fzf](https://github.com/junegunn/fzf) (or `rofi` / `dmenu`) for the menus
- [mpv](https://mpv.io) (or vlc / iina) to play in a player
- `python3` for the web browser (standard library only, nothing to `pip install`)
- For Polish only: `python3` and [yt-dlp](https://github.com/yt-dlp/yt-dlp)

## Installation

Install [ani-cli](https://github.com/pystardust/ani-cli#install) first, then:

```sh
curl -fsSL https://raw.githubusercontent.com/nazwasadfh/anime/main/install.sh | sh
```

The installer updates ani-cli (`ani-cli -U`, with `sudo` only if its folder isn't
writable), installs `anime` into `/usr/local/bin` (`$PREFIX/bin` on Termux) and the web files into
`/usr/local/share/anime`, then checks that your ani-cli version is supported. It
also removes the old `ani-subdub` if it finds it.

Without root, into your home directory:

```sh
curl -fsSL https://raw.githubusercontent.com/nazwasadfh/anime/main/install.sh | BIN_DIR="$HOME/.local/bin" sh -s -- --skip-ani-cli-update
```

From a git checkout: `sh install.sh --local`. Or run `./anime` straight from the checkout.

Update: `anime -U` (updates ani-cli and anime).
Uninstall: `... install.sh | sh -s -- --uninstall` (settings and history are kept).

### Termux (Android)

`anime` detects Termux by itself:

```sh
pkg install curl fzf python termux-tools yt-dlp   # plus ani-cli, see its install guide for Android
curl -fsSL https://raw.githubusercontent.com/nazwasadfh/anime/main/install.sh | sh
termux-setup-storage                        # lets ani-cli pass headers and subtitles to mpv-android
anime --check
```

- It installs into `$PREFIX/bin` without `sudo`.
- Episodes open in the **mpv-android** app (or **VLC for Android**, chosen in the settings).
  mpv-android needs `include="/storage/emulated/0/mpv/mpv.config.mp4"` in its `mpv.conf`;
  `anime --check` tells you if it's missing.
- `anime --web` opens the browser on your phone (`termux-open-url`) and keeps Termux
  awake while the server runs. Playing in the phone's browser needs no player app at all.

## Usage

```sh
anime                        # the menu
anime --web                  # the web browser: http://localhost:8686
anime frieren -e 1           # like ani-cli: search and play episode 1
anime --dub -q 720 blue lock # dub, 720p
anime -c                     # continue (ani-cli -c)
anime --settings             # change the saved settings
anime --pack frieren         # the whole series, English dub, in one zip
```

| Option | Description |
| ------ | ----------- |
| `-w`, `--web` | Start the web browser |
| `--port <n>` | Port of the web browser (default 8686) |
| `--host <address>` | `0.0.0.0` to open it from your TV or phone on the same network |
| `--no-open` | Don't open a browser tab |
| `-m`, `--menu` | Show the menu |
| `--settings` | Change the settings |
| `-H`, `--history` | Watched series: next episode, replay, remove |
| `--sub`, `--dub` | Japanese audio with English subtitles, or English audio, for this run |
| `--pl`, `--pl-dub` | Polish subtitles, or Polish dubbing and voice-over (beta), for this run |
| `-z`, `--pack <query>` | Download a whole series into one zip (see below) |
| `-U`, `--update` | Update anime and ani-cli |
| `--check` | Check that the web browser supports the installed ani-cli |
| `-V`, `--version`, `-h`, `--help`, `--ani-help` | Versions, help, ani-cli's help |

Any other option goes to ani-cli: `-e`, `-q`, `-S`, `-d` (download), `-v` (vlc),
`-s` (syncplay), `--skip`, `-N`, `--rofi`, ...

### A whole series in a zip

```sh
anime --pack frieren                 # English dub, 480p, every episode
anime --pack -q 360 -r 1-12 one piece   # smaller, episodes 1 to 12
anime --pack --sub -o ~/Videos frieren  # Japanese audio, into ~/Videos
```

The episodes come at 480p (`-q 360` for smaller files) when the site has that size,
as they are. Some anime are there at 1080p only: each episode is then made smaller with
ffmpeg right after it downloads, while the next ones keep downloading, to about 100 MB
for 24 minutes at 480p. That uses the graphics chip on a Mac (well under a minute an
episode) and x264 at a fast preset elsewhere (a few minutes an episode); `-k` keeps the
site's files instead. Three episodes download at once (`-j`), each in eight parallel
pieces when yt-dlp is installed (else ffmpeg). The zip only stores the videos, since
video does not compress further. An episode that fails is listed at the end; run again
with `-r` for it. Needs python3 and ffmpeg; yt-dlp makes it faster.

## Polish (beta)

A third language next to Japanese and the English dub: Polish subtitles or Polish
dubbing. Pick it on an anime's page in the web browser, in the settings, or for one run:

```sh
anime --pl frieren -e 3
```

No Polish site hosts the videos itself; they link players on cda.pl, vk, Dailymotion,
sibnet, filemoon and others. `anime` gathers those players from several places and
plays the first that works. Most hosts are read with yt-dlp; voe, veev, vidara,
bigwarp/savefiles and streamwish are read by `anime` itself (yt-dlp does not support
them). Filemoon is skipped (it asks for a proof-of-work and browser checks), and so is
sibnet: it refuses every connection from outside Russia.

Where the players come from:

1. [docchi.pl](https://docchi.pl)'s public catalogue of Polish fansubs, matched by the
   MyAnimeList id. Most players come from here.
2. A search on cda.pl for the title and the episode number, also with "dubbing" and
   "lektor".
3. A YouTube search for Polish dubbing and voice-over.

Each player is marked Polish dub, Polish voice-over (lektor) or Polish subtitles, and
dubbing comes first. Free Polish dubbing exists mostly for older series; newer dubs are
on paid services only, so most anime have subtitles.

The searches are guesses: a result must carry the title and the episode number and
last 15 to 40 minutes. Not every anime has a Polish version, and old links die. In the
web browser, the list under the video shows every player found, with its host and
translation group; pick another one if the first does not play.

Sites behind a captcha or a Cloudflare check (ogladajanime.pl, naszeanime.pl) are not
used: `anime` does not get past those.

## The web browser

```sh
anime --web
```

| Page | What's there |
| ---- | ------------ |
| Home | Continue watching (with progress), trending, popular this season, all-time popular, top rated |
| Browse | The whole catalogue by genre, year, format, status and sort order, with endless scrolling |
| Anime | Banner, poster, score, studio, genres, description, related series, recommendations, episodes with thumbnails and watched marks, sub/dub switch, a play button that resumes or goes to the next episode |
| Player | Plays in the browser with English subtitles, quality/server choice, sub/dub switch, resume, next-episode countdown. Keys: space, ←/→, `f`, `c` (subtitles), `N`/`P` (next/previous) |
| History | Everything you watched here or with ani-cli |
| Settings | Audio and subtitles, quality, player, skip intro, download folder |

The menu is a sidebar: on a phone it opens from the menu button, on a wide screen the button folds it to icons. Turning the phone sideways during an
episode switches to full screen. The browser can add the page to the home screen as an
app, and the lock screen shows the title with play, pause and next-episode buttons.

How it works:

- Posters, descriptions and lists come from [AniList](https://anilist.co).
- Searching, episode lists and stream links come from your ani-cli. Its scraping
  functions are loaded at runtime, so when ani-cli fixes its scraper, `anime` gets the
  fix too. If an ani-cli update changes those functions, `anime --check` tells you,
  and the menus keep working.
- In the browser, the streams go through the local server, which adds the headers the
  video hosts require. Subtitles in ASS or SRT are converted to WebVTT.
- "Open in player" plays the episode with ani-cli's own player code (mpv, vlc, iina,
  syncplay; skip intro if enabled).

The server listens on `127.0.0.1` only, unless you choose `--host 0.0.0.0`. It
relays only stream URLs it issued itself, and it refuses requests from other web sites.

## Files

| Path | Content |
| ---- | ------- |
| `~/.config/anime/config` | Settings (`key=value`), shared by the menu and the web browser |
| `~/.local/state/anime/web.json` | Watched episodes and playback positions of the web browser |
| `~/.local/state/ani-cli/ani-hsts` | ani-cli's history (shared) |

Environment variables: `ANI_CLI_PATH`, `ANIME_WEB_DIR`, and ani-cli's own
`ANI_CLI_*` variables, which take precedence over the saved settings.

## License

GPL-3.0-or-later. Parts adapted from ani-cli (GPL-3.0). `web/vendor/hls.min.js` is
[hls.js](https://github.com/video-dev/hls.js) (Apache-2.0, see `web/vendor/hls.js-LICENSE`).
