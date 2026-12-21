#!/bin/sh
# anime installer
#
#   curl -fsSL https://raw.githubusercontent.com/nazwasadfh/anime/main/install.sh | sh
#
# 1. requires ani-cli to be installed
# 2. updates ani-cli (ani-cli -U, with sudo when needed)
# 3. installs `anime` to $BIN_DIR (default /usr/local/bin, on Termux
#    $PREFIX/bin) and the web browser files to $SHARE_DIR (default
#    <BIN_DIR>/../share/anime)
#
# Options (after `sh -s --`):
#   --uninstall              remove anime (settings and history are kept)
#   --skip-ani-cli-update    do not update ani-cli
#   --local                  install from the folder this script is in (a git checkout)
#
# SPDX-License-Identifier: GPL-3.0-or-later

set -u

repo="nazwasadfh/anime"
branch="${ANIME_BRANCH:-main}"
# Termux (Android): everything lives under $PREFIX, no sudo
termux=0
{ [ -n "${TERMUX_VERSION:-}" ] || case "${PREFIX:-}" in */com.termux/*) true ;; *) false ;; esac; } && termux=1
if [ "$termux" = 1 ]; then
    bin_dir="${BIN_DIR:-$PREFIX/bin}"
else
    bin_dir="${BIN_DIR:-/usr/local/bin}"
fi
share_dir="${SHARE_DIR:-$(dirname "$bin_dir")/share/anime}"

die() {
    printf "\033[1;31mError: %s\033[0m\n" "$*" >&2
    exit 1
}
info() { printf "\033[1;34m==> %s\033[0m\n" "$*"; }
warn() { printf "\033[1;33mWarning: %s\033[0m\n" "$*" >&2; }

# run with sudo only when the directory $1 is not writable
as_owner() {
    _dir="$1" && shift
    if [ -w "$_dir" ]; then
        "$@"
    else
        command -v sudo >/dev/null || die "$_dir is not writable and sudo is missing"
        sudo "$@"
    fi
}

# nearest existing parent of a path
existing_parent() {
    _p="$1"
    while [ ! -d "$_p" ]; do _p="$(dirname "$_p")"; done
    printf "%s" "$_p"
}

is_ours() { [ -f "$1" ] && grep -q '^repo="nazwasadfh/anime"$' "$1"; }

# the old ani-subdub tool and its `anime` link
remove_legacy() {
    if [ -L "$bin_dir/anime" ] && [ "$(readlink "$bin_dir/anime")" = "ani-subdub" ]; then
        as_owner "$bin_dir" rm -f "$bin_dir/anime"
    fi
    if [ -f "$bin_dir/ani-subdub" ] && grep -q 'ani-subdub' "$bin_dir/ani-subdub"; then
        info "Removing the old ani-subdub"
        as_owner "$bin_dir" rm -f "$bin_dir/ani-subdub"
    fi
}

uninstall() {
    info "Removing anime from $bin_dir and $share_dir"
    if is_ours "$bin_dir/anime"; then
        as_owner "$bin_dir" rm -f "$bin_dir/anime"
    elif [ -e "$bin_dir/anime" ]; then
        warn "$bin_dir/anime is not this tool, left in place"
    fi
    [ -d "$share_dir" ] && [ -f "$share_dir/web/server.py" ] && as_owner "$(dirname "$share_dir")" rm -rf "$share_dir"
    remove_legacy
    info "Done. ani-cli, your settings (~/.config/anime) and history were left untouched."
    exit 0
}

update_ani_cli=1 local_src=""
for _arg in "$@"; do
    case "$_arg" in
        --uninstall) uninstall ;;
        --skip-ani-cli-update) update_ani_cli=0 ;;
        --local) local_src="$(cd "$(dirname "$0")" && pwd -P)" ;;
        *) die "unknown option: $_arg" ;;
    esac
done

# 1. ani-cli must be there
ani_cli="${ANI_CLI_PATH:-$(command -v ani-cli || true)}"
[ -n "$ani_cli" ] && [ -f "$ani_cli" ] ||
    die "ani-cli is not installed. Install it first: https://github.com/pystardust/ani-cli#install"

command -v curl >/dev/null || die "curl is required"
command -v tar >/dev/null || die "tar is required"
if [ "$termux" = 1 ]; then
    info "Termux detected: installing to $bin_dir"
    _missing=""
    for _dep in fzf python3 termux-open-url; do
        command -v "$_dep" >/dev/null || _missing="$_missing $_dep"
    done
    [ -n "$_missing" ] && warn "missing:$_missing. Install with: pkg install fzf python termux-tools (and yt-dlp for OglądajAnime)"
    warn "To play in a player, install the mpv-android (or VLC) app, run termux-setup-storage, and see 'anime --check'"
else
    for _dep in mpv fzf python3; do
        command -v "$_dep" >/dev/null && continue
        case "$_dep" in
            mpv) warn "mpv not found: needed to play in a player (vlc and iina work too)" ;;
            fzf) warn "fzf not found: the terminal menus need it (or rofi/dmenu)" ;;
            python3) warn "python3 not found: the web browser (anime --web) needs it" ;;
        esac
    done
fi

# 2. update ani-cli
if [ "$update_ani_cli" = 1 ]; then
    info "Updating ani-cli ($ani_cli)"
    command -v patch >/dev/null || warn "'patch' is missing, ani-cli -U will fail"
    as_owner "$(dirname "$ani_cli")" "$ani_cli" -U || warn "ani-cli update failed; continuing with the installed version"
else
    info "Skipping the ani-cli update"
fi

# 3. get the files
tmp="$(mktemp -d)" || die "mktemp failed"
trap 'rm -rf "$tmp"' EXIT
trap 'exit 130' INT HUP TERM
if [ -n "$local_src" ]; then
    src="$local_src"
    info "Installing from $src"
else
    info "Downloading anime ($repo, $branch)"
    curl -fsSL "https://codeload.github.com/$repo/tar.gz/refs/heads/$branch" | tar xz -C "$tmp" ||
        die "could not download https://github.com/$repo"
    src="$(find "$tmp" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
fi
[ -f "$src/anime" ] && [ -f "$src/web/server.py" ] && is_ours "$src/anime" ||
    die "the downloaded files are not anime"
new_version="$(sed -nE 's/^version_number="([^"]+)"$/\1/p' "$src/anime")"

# 4. install
for _d in "$bin_dir" "$share_dir"; do
    [ -d "$_d" ] || as_owner "$(existing_parent "$_d")" mkdir -p "$_d" || die "could not create $_d"
done
if [ -e "$bin_dir/anime" ] && ! is_ours "$bin_dir/anime" &&
    ! { [ -L "$bin_dir/anime" ] && [ "$(readlink "$bin_dir/anime")" = "ani-subdub" ]; }; then
    die "$bin_dir/anime already exists and is not this tool. Set BIN_DIR to install elsewhere."
fi
remove_legacy
info "Installing anime $new_version to $bin_dir/anime"
as_owner "$bin_dir" install -m 755 "$src/anime" "$bin_dir/anime" || die "could not write $bin_dir/anime"
# Android has no /bin/sh: point the script at Termux's shell
[ "$termux" = 1 ] && command -v termux-fix-shebang >/dev/null && termux-fix-shebang "$bin_dir/anime"
info "Installing the web browser to $share_dir/web"
as_owner "$share_dir" rm -rf "$share_dir/web"
as_owner "$share_dir" cp -R "$src/web" "$share_dir/web" || die "could not write $share_dir/web"
as_owner "$share_dir" chmod -R a+rX "$share_dir/web"

_other="$(command -v anime 2>/dev/null || true)"
[ -n "$_other" ] && [ "$_other" != "$bin_dir/anime" ] &&
    warn "'anime' resolves to $_other first in your PATH"
case ":$PATH:" in
    *":$bin_dir:"*) ;;
    *) warn "$bin_dir is not in your PATH" ;;
esac

# the menus work with any ani-cli; the web browser needs a compatible one
ANI_CLI_PATH="$ani_cli" ANIME_WEB_DIR="$share_dir/web" "$bin_dir/anime" --check || {
    warn "anime is installed, but its web browser does not support this ani-cli version yet. Run 'anime -U' later."
    exit 0
}
info "Ready. Try: anime   (menu)   or   anime --web   (browser)"
