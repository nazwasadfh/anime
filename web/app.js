/* anime web: single-page app (no build step, no framework) */
"use strict";

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const view = $("#view");
let cleanup = null; // set by a page that needs to stop things when left

// --- helpers ----------------------------------------------------------------

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

async function api(path, opts = {}) {
  const init = { ...opts, headers: { ...(opts.headers || {}) } };
  if (opts.json !== undefined) {
    init.method = init.method || "POST";
    init.body = JSON.stringify(opts.json);
    init.headers["Content-Type"] = "application/json";
  }
  const r = await fetch("/api/" + path, init);
  let data = {};
  try { data = await r.json(); } catch { /* empty */ }
  if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
  return data;
}

let toastTimer;
function toast(text, isErr = false) {
  const t = $("#toast");
  t.textContent = text;
  t.className = "show" + (isErr ? " err" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.className = ""), isErr ? 5000 : 2600);
}

const titleOf = (m) => m.title?.english || m.title?.userPreferred || m.title?.romaji || m.sourceTitle || "Untitled";
const fmtTime = (s) => {
  s = Math.max(0, Math.floor(s || 0));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${sec}` : `${m}:${sec}`;
};
const FORMATS = { TV: "TV", TV_SHORT: "TV short", MOVIE: "Movie", SPECIAL: "Special", OVA: "OVA", ONA: "ONA", MUSIC: "Music" };
const STATUS = { FINISHED: "Finished", RELEASING: "Airing", NOT_YET_RELEASED: "Upcoming", CANCELLED: "Cancelled", HIATUS: "Hiatus" };
const cleanDesc = (d) => (d || "").replace(/<br\s*\/?>/gi, "\n").replace(/<[^>]+>/g, "").replace(/\n{3,}/g, "\n\n").trim();
const epNum = (e) => parseFloat(e);
const query = () => new URLSearchParams(location.hash.split("?")[1] || "");

function cardSub(m) {
  const bits = [];
  if (m.seasonYear || m.startDate?.year) bits.push(m.seasonYear || m.startDate.year);
  if (m.format) bits.push(FORMATS[m.format] || m.format);
  if (m.episodes) bits.push(`${m.episodes} ep`);
  return bits.join(" · ");
}

function card(m, extra = {}) {
  const img = m.coverImage?.extraLarge || m.coverImage?.large;
  const score = m.averageScore ? `<span class="badge score">★ ${(m.averageScore / 10).toFixed(1)}</span>` : "";
  const airing = m.nextAiringEpisode ? `<span class="badge left">EP ${m.nextAiringEpisode.episode - 1}</span>` : "";
  return `<a class="card" href="#/anime/${m.id}" title="${esc(titleOf(m))}">
    <div class="poster" style="background:${esc(m.coverImage?.color || "")}">
      ${img ? `<img loading="lazy" src="${esc(img)}" alt="">` : ""}
      ${score}${airing}${extra.badge || ""}
      <div class="play-ov"><span></span></div>
      ${extra.progress ? `<div class="bar"><i style="width:${extra.progress}%"></i></div>` : ""}
    </div>
    <div class="card-title">${esc(titleOf(m))}</div>
    <div class="card-sub">${esc(extra.sub ?? cardSub(m))}</div>
  </a>`;
}

function continueCard(it) {
  const m = it.media;
  const img = m.bannerImage || m.coverImage?.extraLarge || m.coverImage?.large;
  const pct = it.dur ? Math.min(100, (it.pos / it.dur) * 100) : 0;
  const sub = it.state === "progress" ? `Episode ${it.ep} · ${fmtTime(it.dur - it.pos)} left` : `Watched episode ${it.ep}`;
  const href = it.state === "progress" ? `#/watch/${m.id}/${encodeURIComponent(it.ep)}` : `#/anime/${m.id}`;
  return `<div class="wcard" data-href="${href}" tabindex="0">
    <div class="thumb">${img ? `<img loading="lazy" src="${esc(img)}" alt="">` : ""}
      <div class="poster" style="position:absolute;inset:0;background:none;box-shadow:none"><div class="play-ov"><span></span></div></div>
      ${pct ? `<div class="bar"><i style="width:${pct}%"></i></div>` : ""}
      <button class="x" data-remove="${m.id}" title="Remove from Continue watching">×</button>
    </div>
    <div class="card-title">${esc(titleOf(m))}</div>
    <div class="card-sub">${esc(sub)}</div>
  </div>`;
}

function row(title, inner, opts = {}) {
  return `<section class="row">
    <div class="row-head"><h2>${esc(title)}</h2>${opts.more ? `<a href="${opts.more}">See all ›</a>` : ""}</div>
    <div class="scroller"><button class="scroll-btn left" aria-label="Scroll left">‹</button>
      <div class="strip ${opts.wide ? "wide" : ""}">${inner}</div>
      <button class="scroll-btn right" aria-label="Scroll right">›</button></div>
  </section>`;
}

function wireRows(root = view) {
  $$(".scroller", root).forEach((s) => {
    const strip = $(".strip", s);
    $(".left", s).onclick = () => strip.scrollBy({ left: -strip.clientWidth * 0.85, behavior: "smooth" });
    $(".right", s).onclick = () => strip.scrollBy({ left: strip.clientWidth * 0.85, behavior: "smooth" });
  });
  $$(".wcard", root).forEach((c) => {
    c.onclick = (e) => {
      const rm = e.target.closest("[data-remove]");
      if (rm) {
        e.stopPropagation();
        api(`anime/${rm.dataset.remove}/history`, { method: "DELETE" }).then(() => {
          c.remove();
          toast("Removed from history");
        }).catch((err) => toast(err.message, true));
        return;
      }
      location.hash = c.dataset.href;
    };
    c.onkeydown = (e) => e.key === "Enter" && c.click();
  });
}

const spinner = () => `<div class="spinner"></div>`;
const errorBox = (msg) => `<div class="error">${esc(msg)}</div>`;
const skeletonRow = () => row("", Array(8).fill(`<div><div class="poster skel"></div><div class="skel" style="height:14px;margin-top:9px"></div></div>`).join(""));

// --- pages --------------------------------------------------------------------

async function pageHome() {
  view.innerHTML = `<div class="hero"><div class="hero-bg skel"></div></div>${skeletonRow()}${skeletonRow()}`;
  let data;
  try {
    data = await api("home");
  } catch (e) {
    view.innerHTML = `<div class="page">${errorBox(e.message)}</div>`;
    return;
  }
  const heroes = data.rows[0].items.filter((m) => m.bannerImage).slice(0, 6);
  let html = heroes.length ? `<div class="hero" id="hero"><div class="hero-bg"></div><div class="hero-body"></div>
    <div class="hero-dots">${heroes.map((_, i) => `<button data-i="${i}" aria-label="Show ${i + 1}"></button>`).join("")}</div></div>` : "";
  if (data.continue.length) html += row("Continue watching", data.continue.map(continueCard).join(""), { wide: true, more: "#/history" });
  for (const r of data.rows) html += row(r.title, r.items.map((m) => card(m)).join(""), { more: `#/browse?sort=${{ trending: "TRENDING_DESC", season: "POPULARITY_DESC&year=" + new Date().getFullYear(), popular: "POPULARITY_DESC", top: "SCORE_DESC" }[r.key]}` });
  view.innerHTML = html;
  wireRows();
  if (heroes.length) {
    let i = 0;
    const show = (n) => {
      i = (n + heroes.length) % heroes.length;
      const m = heroes[i];
      $("#hero .hero-bg").style.backgroundImage = `url("${m.bannerImage}")`;
      $("#hero .hero-body").innerHTML = `<h1>${esc(titleOf(m))}</h1>
        <div class="facts">${m.averageScore ? `<span class="score">★ ${(m.averageScore / 10).toFixed(1)}</span>` : ""}
          <span>${esc(cardSub(m))}</span><span>${esc((m.genres || []).slice(0, 3).join(", "))}</span></div>
        <div class="actions"><a class="btn primary" href="#/anime/${m.id}"><svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>Watch</a></div>`;
      $$("#hero .hero-dots button").forEach((b, k) => b.classList.toggle("on", k === i));
    };
    show(0);
    $$("#hero .hero-dots button").forEach((b) => (b.onclick = () => { show(+b.dataset.i); restart(); }));
    let timer;
    const restart = () => { clearInterval(timer); timer = setInterval(() => show(i + 1), 8000); };
    restart();
    cleanup = () => clearInterval(timer);
  }
}

async function pageSearch() {
  const q = query().get("q") || "";
  $("#search-input").value = q;
  view.innerHTML = `<div class="page"><h1 class="page-title">Results for “${esc(q)}”</h1>${spinner()}</div>`;
  try {
    const { items } = await api("search?q=" + encodeURIComponent(q));
    $(".page", view).innerHTML = `<h1 class="page-title">Results for “${esc(q)}”</h1>` +
      (items.length ? `<div class="grid">${items.map((m) => card(m)).join("")}</div>` : `<div class="empty">Nothing found. Try another title (English or Japanese).</div>`);
  } catch (e) {
    $(".page", view).insertAdjacentHTML("beforeend", errorBox(e.message));
    $(".spinner", view)?.remove();
  }
}

let genresCache = null;
async function pageBrowse() {
  const p = query();
  const sort = p.get("sort") || "POPULARITY_DESC", genre = p.get("genre") || "", year = p.get("year") || "", format = p.get("format") || "", status = p.get("status") || "";
  if (!genresCache) genresCache = api("genres").then((d) => d.genres).catch(() => []);
  const genres = await genresCache;
  const thisYear = new Date().getFullYear();
  const opt = (v, label, cur) => `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${esc(label)}</option>`;
  view.innerHTML = `<div class="page"><h1 class="page-title">Browse</h1>
    <div class="filters">
      <select class="sel" name="sort">${[["POPULARITY_DESC", "Most popular"], ["TRENDING_DESC", "Trending"], ["SCORE_DESC", "Top rated"], ["START_DATE_DESC", "Newest"], ["FAVOURITES_DESC", "Most favourited"]].map(([v, l]) => opt(v, l, sort)).join("")}</select>
      <select class="sel" name="genre">${opt("", "All genres", genre)}${genres.map((g) => opt(g, g, genre)).join("")}</select>
      <select class="sel" name="year">${opt("", "Any year", year)}${Array.from({ length: 45 }, (_, k) => String(thisYear + 1 - k)).map((y) => opt(y, y, year)).join("")}</select>
      <select class="sel" name="format">${opt("", "Any format", format)}${Object.entries(FORMATS).map(([v, l]) => opt(v, l, format)).join("")}</select>
      <select class="sel" name="status">${opt("", "Any status", status)}${Object.entries(STATUS).map(([v, l]) => opt(v, l, status)).join("")}</select>
    </div><div class="grid" id="bgrid"></div><div id="bmore"></div></div>`;
  $$(".filters select", view).forEach((s) => (s.onchange = () => {
    const np = new URLSearchParams();
    $$(".filters select", view).forEach((x) => x.value && np.set(x.name, x.value));
    location.hash = "#/browse?" + np.toString();
  }));
  let page = 0, loading = false, more = true;
  const load = async () => {
    if (loading || !more) return;
    loading = true;
    $("#bmore").innerHTML = spinner();
    try {
      const np = new URLSearchParams({ sort, page: String(++page) });
      if (genre) np.set("genre", genre);
      if (year) np.set("year", year);
      if (format) np.set("format", format);
      if (status) np.set("status", status);
      const d = await api("browse?" + np);
      $("#bgrid").insertAdjacentHTML("beforeend", d.items.map((m) => card(m)).join(""));
      more = d.next;
      $("#bmore").innerHTML = !d.items.length && page === 1 ? `<div class="empty">Nothing matches these filters.</div>` : "";
    } catch (e) {
      $("#bmore").innerHTML = errorBox(e.message);
      more = false;
    }
    loading = false;
  };
  await load();
  const io = new IntersectionObserver((en) => en[0].isIntersecting && load(), { rootMargin: "600px" });
  io.observe($("#bmore"));
  cleanup = () => io.disconnect();
}

// "Episode 3 - Title" lines from AniList: ep number -> {title, thumb}
function streamingMap(m) {
  const map = {};
  for (const s of m.streamingEpisodes || []) {
    const r = /Episode\s+(\d+(?:\.\d+)?)\s*(?:[-:–]\s*(.*))?/i.exec(s.title || "");
    if (r && !map[r[1]]) map[r[1]] = { title: r[2] || "", thumb: s.thumbnail };
  }
  return map;
}

// the episode to offer on the big button
function nextUp(eps, d) {
  const prog = Object.entries(d.progress || {}).sort((a, b) => b[1].t - a[1].t)[0];
  if (prog && eps.includes(prog[0])) return { ep: prog[0], resume: prog[1].pos };
  const done = new Set([...(d.watched || []), ...(d.history ? [d.history.ep] : [])]);
  let last = -1;
  eps.forEach((e, i) => done.has(e) && (last = i));
  if (last >= 0 && last + 1 < eps.length) return { ep: eps[last + 1], next: true };
  if (last >= 0) return { ep: eps[last], again: true };
  return { ep: eps[0] };
}

async function pageAnime(al) {
  view.innerHTML = spinner();
  let d;
  try {
    d = await api("anime/" + al);
  } catch (e) {
    view.innerHTML = `<div class="page">${errorBox(e.message)}</div>`;
    return;
  }
  const m = d.media;
  let mode = sessionStorage.getItem("mode:" + al) || d.settings.mode || "sub";
  const desc = cleanDesc(m.description);
  const studios = (m.studios?.nodes || []).map((s) => s.name).join(", ");
  const alt = m.title.romaji && m.title.romaji !== titleOf(m) ? m.title.romaji : m.title.native || "";
  const facts = [
    m.averageScore ? `<span class="score">★ ${(m.averageScore / 10).toFixed(1)}</span>` : "",
    m.seasonYear || m.startDate?.year ? `<span>${m.season ? m.season[0] + m.season.slice(1).toLowerCase() + " " : ""}${m.seasonYear || m.startDate.year}</span>` : "",
    m.format ? `<span>${FORMATS[m.format] || m.format}</span>` : "",
    m.episodes ? `<span>${m.episodes} episodes</span>` : "",
    m.duration ? `<span>${m.duration} min</span>` : "",
    m.status ? `<span>${STATUS[m.status] || m.status}</span>` : "",
    m.nextAiringEpisode ? `<span>Episode ${m.nextAiringEpisode.episode} in ${Math.max(0, Math.round((m.nextAiringEpisode.airingAt * 1000 - Date.now()) / 36e5 / 24))} days</span>` : "",
    studios ? `<span class="muted">${esc(studios)}</span>` : "",
  ].join("");
  const rel = (m.relations?.edges || []).filter((e) => e.node.type === "ANIME" && ["PREQUEL", "SEQUEL", "SIDE_STORY", "PARENT", "SPIN_OFF", "ALTERNATIVE"].includes(e.relationType));
  const recs = (m.recommendations?.nodes || []).map((n) => n.mediaRecommendation).filter(Boolean);
  view.innerHTML = `
    <div class="detail-hero"><div class="backdrop" style="background-image:url('${esc(m.bannerImage || m.coverImage?.extraLarge || "")}')"></div>
      <div class="detail">
        <div><div class="poster" style="background:${esc(m.coverImage?.color || "")}">${m.coverImage?.extraLarge || m.coverImage?.large ? `<img src="${esc(m.coverImage.extraLarge || m.coverImage.large)}" alt="">` : ""}</div></div>
        <div>
          <h1>${esc(titleOf(m))}</h1>${alt ? `<div class="alt-title">${esc(alt)}</div>` : ""}
          <div class="facts">${facts}</div>
          <div class="chips">${(m.genres || []).map((g) => `<a class="chip" href="#/browse?genre=${encodeURIComponent(g)}">${esc(g)}</a>`).join("")}</div>
          <div class="desc clamp" id="desc">${esc(desc).replace(/\n/g, "<br>")}</div>
          ${desc.length > 380 ? `<button class="link-btn" id="more">Show more</button>` : ""}
          <div class="actions">
            <button class="btn primary" id="play-main" disabled><span class="spinner small"></span> Finding episodes…</button>
            <button class="btn" id="play-mpv" disabled title="Play in mpv / vlc through ani-cli"><svg viewBox="0 0 24 24"><path d="M4 5h16a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1h-6v2h3v2H7v-2h3v-2H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1Zm1 2v8h14V7H5Z"/></svg>Open in player</button>
            <div class="seg" id="mode"><button data-m="sub">Sub</button><button data-m="dub">Dub</button></div>
            ${m.trailer?.site === "youtube" ? `<a class="btn" target="_blank" rel="noopener" href="https://www.youtube.com/watch?v=${esc(m.trailer.id)}">Trailer</a>` : ""}
          </div>
        </div>
      </div>
    </div>
    <section class="section"><div class="section-head"><h2>Episodes</h2><span class="muted" id="ep-info"></span></div>
      <div id="eps"><div class="ep-grid">${Array(6).fill(`<div class="ep"><div class="thumb skel"></div><div><div class="skel" style="height:12px;width:40%"></div><div class="skel" style="height:14px;margin-top:8px"></div></div></div>`).join("")}</div></div></section>
    ${rel.length ? row("Related", rel.map((e) => card(e.node, { sub: e.relationType.replace("_", " ").toLowerCase() })).join("")) : ""}
    ${recs.length ? row("More like this", recs.map((r) => card(r)).join("")) : ""}`;
  wireRows();
  $("#more")?.addEventListener("click", (e) => {
    $("#desc").classList.toggle("clamp");
    e.target.textContent = $("#desc").classList.contains("clamp") ? "Show more" : "Show less";
  });
  const setMode = (v) => {
    mode = v;
    sessionStorage.setItem("mode:" + al, v);
    $$("#mode button").forEach((b) => b.classList.toggle("on", b.dataset.m === v));
  };
  setMode(mode);
  $$("#mode button").forEach((b) => (b.onclick = () => { setMode(b.dataset.m); renderEps(); }));

  const watch = (ep) => (location.hash = `#/watch/${al}/${encodeURIComponent(ep)}?mode=${mode}`);
  const playMpv = async (ep, btn) => {
    const old = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = `<span class="spinner small"></span>`;
    try {
      await api("play", { json: { al, ep, mode } });
      toast(`Episode ${ep} opened in your player`);
      if (!d.watched.includes(ep)) d.watched.push(ep);
      renderEps();
    } catch (e) {
      toast(e.message, true);
    }
    btn.disabled = false;
    btn.innerHTML = old;
  };

  let eps = [];
  const smap = streamingMap(m);
  const renderEps = () => {
    if (!eps.length) return;
    const up = nextUp(eps, d);
    const main = $("#play-main");
    main.disabled = false;
    main.innerHTML = `<svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>` +
      (up.resume ? `Resume episode ${esc(up.ep)} (${fmtTime(up.resume)})` : up.next ? `Play episode ${esc(up.ep)}` : up.again ? `Watch episode ${esc(up.ep)} again` : `Play episode ${esc(up.ep)}`);
    main.onclick = () => watch(up.ep);
    const mpvBtn = $("#play-mpv");
    mpvBtn.disabled = false;
    mpvBtn.onclick = () => playMpv(up.ep, mpvBtn);
    const watched = new Set(d.watched);
    $("#eps").innerHTML = `<div class="ep-grid">${eps.map((e) => {
      const s = smap[e] || {};
      const pr = d.progress[e];
      return `<div class="ep ${e === up.ep ? "next" : ""}" data-ep="${esc(e)}" tabindex="0">
        <div class="thumb">${esc(e)}${s.thumb ? `<img loading="lazy" src="${esc(s.thumb)}" alt="">` : ""}
          ${pr ? `<div class="bar"><i style="width:${Math.min(100, (pr.pos / pr.dur) * 100)}%"></i></div>` : ""}</div>
        <div><div class="num">Episode ${esc(e)}${e === up.ep ? " · up next" : ""}</div><div class="name">${esc(s.title || titleOf(m))}</div></div>
        ${watched.has(e) ? `<span class="tick" title="Watched">✓</span>` : ""}
        <button class="mpv" data-act="mpv" title="Open in mpv / vlc">player</button>
      </div>`;
    }).join("")}</div>`;
    $$("#eps .ep").forEach((el) => {
      el.onclick = (ev) => {
        const ep = el.dataset.ep;
        if (ev.target.closest("[data-act=mpv]")) return playMpv(ep, ev.target);
        if (ev.target.closest(".tick")) {
          api(`anime/${al}/watched`, { json: { ep, watched: false } }).then((r) => { d.watched = r.watched; renderEps(); });
          return;
        }
        watch(ep);
      };
      el.onkeydown = (ev) => ev.key === "Enter" && el.click();
    });
    $("#ep-info").textContent = `${eps.length} available · ${watched.size} watched · click ✓ to unmark`;
  };

  const loadEps = async () => {
    try {
      const r = await api(`anime/${al}/episodes`);
      eps = r.episodes;
      if (!eps.length) throw new Error("No episodes released yet");
      renderEps();
    } catch (e) {
      $("#play-main").innerHTML = "Not available";
      $("#eps").innerHTML = `${errorBox(e.message)}<div style="text-align:center"><button class="btn" id="retry">Try again</button></div>`;
      $("#retry").onclick = () => { $("#eps").innerHTML = spinner(); loadEps(); };
    }
  };
  loadEps();
}

async function pageWatch(al, ep) {
  ep = decodeURIComponent(ep);
  const p = query();
  let mode = p.get("mode") || sessionStorage.getItem("mode:" + al) || "";
  view.innerHTML = `<div class="player-page">
    <div class="player-wrap"><video id="video" controls autoplay playsinline crossorigin="anonymous"></video>
      <div class="player-msg" id="pmsg"><div><div class="spinner"></div>Fetching the stream…</div></div></div>
    <div class="player-bar">
      <div><a class="muted" id="back" href="#/anime/${al}">‹ Back</a><h1 id="ptitle">Episode ${esc(ep)}</h1></div>
      <div class="ctl">
        <button class="btn" id="prev">‹ Previous</button>
        <button class="btn" id="next">Next ›</button>
        <div class="seg" id="pmode"><button data-m="sub">Sub</button><button data-m="dub">Dub</button></div>
        <select class="sel" id="source" title="Quality and server"></select>
        <button class="btn" id="mpv" title="Open this episode in mpv / vlc">Open in player</button>
      </div>
    </div></div>`;
  const video = $("#video"), msg = $("#pmsg");
  let hls = null, meta = null, eps = [], saveTimer = null, upTimer = null, lastSaved = 0, startAt = 0;
  const say = (html) => { msg.innerHTML = html ? `<div>${html}</div>` : ""; };

  const save = (force) => {
    if (!video.duration || !isFinite(video.duration) || video.currentTime < 5) return;
    if (!force && Math.abs(video.currentTime - lastSaved) < 5) return;
    lastSaved = video.currentTime;
    const body = JSON.stringify({ al, ep, pos: video.currentTime, dur: video.duration });
    if (force && navigator.sendBeacon) navigator.sendBeacon("/api/progress", new Blob([body], { type: "application/json" }));
    else fetch("/api/progress", { method: "POST", headers: { "Content-Type": "application/json" }, body }).catch(() => {});
  };

  const go = (e) => e && (location.hash = `#/watch/${al}/${encodeURIComponent(e)}?mode=${mode}`);
  const neighbour = (k) => { const i = eps.indexOf(ep); return i >= 0 ? eps[i + k] : undefined; };
  const updateNav = () => {
    $("#prev").disabled = !neighbour(-1);
    $("#next").disabled = !neighbour(1);
  };
  $("#prev").onclick = () => go(neighbour(-1));
  $("#next").onclick = () => go(neighbour(1));
  $("#mpv").onclick = async () => {
    video.pause();
    try {
      await api("play", { json: { al, ep, mode } });
      toast("Opened in your player");
    } catch (e) { toast(e.message, true); }
  };

  const setModeUi = () => $$("#pmode button").forEach((b) => b.classList.toggle("on", b.dataset.m === mode));
  $$("#pmode button").forEach((b) => (b.onclick = () => {
    if (b.dataset.m === mode) return;
    sessionStorage.setItem("mode:" + al, b.dataset.m);
    startAt = video.currentTime || 0;
    mode = b.dataset.m;
    setModeUi();
    load();
  }));

  const attach = (s) => {
    if (hls) { hls.destroy(); hls = null; }
    $$("track", video).forEach((t) => t.remove());
    video.removeAttribute("src");
    if (s.subs) {
      const t = document.createElement("track");
      Object.assign(t, { kind: "subtitles", label: "English", srclang: "en", src: s.subs, default: true });
      video.appendChild(t);
      t.addEventListener("load", () => (t.track.mode = "showing"));
    }
    const native = video.canPlayType("application/vnd.apple.mpegurl");
    if (s.hls && window.Hls && Hls.isSupported()) {
      hls = new Hls({ maxBufferLength: 60, enableWorker: true });
      hls.loadSource(s.src);
      hls.attachMedia(video);
      hls.on(Hls.Events.ERROR, (_, data) => {
        if (!data.fatal) return;
        if (data.type === Hls.ErrorTypes.MEDIA_ERROR) return hls.recoverMediaError();
        say(`This stream did not load (${esc(data.details)}).<br>Try another source above, or “Open in player”.`);
      });
    } else if (s.hls && !native) {
      say("Your browser cannot play this stream.<br>Use “Open in player”.");
      return;
    } else {
      video.src = s.src;
    }
    video.addEventListener("loadedmetadata", () => {
      if (startAt > 5 && startAt < video.duration - 10) video.currentTime = startAt;
      startAt = 0;
      say("");
      video.play().catch(() => {});
    }, { once: true });
  };

  const load = async (pick) => {
    say(`<div class="spinner"></div>Fetching the ${esc(mode || "")} stream…`);
    const np = new URLSearchParams({ al, ep });
    if (mode) np.set("mode", mode);
    if (pick !== undefined) np.set("pick", pick);
    try {
      const s = await api("stream?" + np);
      mode = s.mode;
      setModeUi();
      $("#source").innerHTML = s.options.map((o) => `<option value="${o.i}" ${o.i === s.selected ? "selected" : ""}>${esc(o.label)}</option>`).join("");
      attach(s);
    } catch (e) {
      say(`${esc(e.message)}${mode === "dub" ? "<br>Try the sub version." : ""}`);
    }
  };
  $("#source").onchange = () => { startAt = video.currentTime || 0; load($("#source").value); };

  video.addEventListener("timeupdate", () => save(false));
  video.addEventListener("pause", () => save(true));
  video.addEventListener("ended", () => {
    save(true);
    const n = neighbour(1);
    if (!n) return;
    let left = 8;
    const box = document.createElement("div");
    box.className = "upnext";
    box.innerHTML = `<div>Episode ${esc(n)} in <b id="cd">${left}</b>s</div><button class="btn primary" id="go">Play now</button><button class="btn" id="stay">Cancel</button>`;
    $(".player-wrap").appendChild(box);
    $("#go").onclick = () => go(n);
    $("#stay").onclick = () => { clearInterval(upTimer); box.remove(); };
    upTimer = setInterval(() => { left--; const c = $("#cd"); if (c) c.textContent = left; if (left <= 0) { clearInterval(upTimer); go(n); } }, 1000);
  });
  const onKey = (e) => {
    if (e.target.closest("input,select,textarea")) return;
    if (e.key === "f") { document.fullscreenElement ? document.exitFullscreen() : $(".player-wrap").requestFullscreen?.(); }
    else if (e.key === " " || e.key === "k") { e.preventDefault(); video.paused ? video.play() : video.pause(); }
    else if (e.key === "ArrowRight") video.currentTime += 10;
    else if (e.key === "ArrowLeft") video.currentTime -= 10;
    else if (e.key === "N") go(neighbour(1));
    else if (e.key === "P") go(neighbour(-1));
    else if (e.key === "c") { const t = video.textTracks[0]; if (t) t.mode = t.mode === "showing" ? "hidden" : "showing"; }
  };
  document.addEventListener("keydown", onKey);
  const onUnload = () => save(true);
  window.addEventListener("pagehide", onUnload);
  saveTimer = setInterval(() => save(false), 15000);
  cleanup = () => {
    save(true);
    clearInterval(saveTimer);
    clearInterval(upTimer);
    document.removeEventListener("keydown", onKey);
    window.removeEventListener("pagehide", onUnload);
    if (hls) hls.destroy();
    video.pause();
    video.removeAttribute("src");
    video.load();
  };

  // metadata, resume position and episode list in parallel with the stream
  api("anime/" + al).then((d) => {
    meta = d.media;
    if (!mode) mode = d.settings.mode;
    const t = titleOf(meta);
    $("#ptitle").textContent = `${t} · Episode ${ep}`;
    document.title = `${t} E${ep} · anime`;
    const pr = d.progress[ep];
    if (pr && pr.pos > 5 && !video.currentTime) {
      if (video.readyState >= 1) video.currentTime = pr.pos;
      else startAt = pr.pos;
      toast(`Resuming at ${fmtTime(pr.pos)}`);
    }
  }).catch(() => {});
  api(`anime/${al}/episodes`).then((r) => { eps = r.episodes; updateNav(); }).catch(() => updateNav());
  load();
}

async function pageHistory() {
  view.innerHTML = `<div class="page"><h1 class="page-title">History</h1>${spinner()}</div>`;
  try {
    const { items } = await api("continue");
    const page = $(".page", view);
    if (!items.length) {
      page.innerHTML = `<h1 class="page-title">History</h1><div class="empty">Nothing watched yet. Episodes you watch here or with ani-cli show up here.</div>`;
      return;
    }
    page.innerHTML = `<h1 class="page-title">History</h1><p class="muted">Shared with ani-cli: <code>ani-cli -c</code> continues from the same list.</p>
      <div class="hist">${items.map((it) => {
        const m = it.media, img = m.coverImage?.large;
        const sub = it.state === "progress" ? `Episode ${it.ep} · stopped at ${fmtTime(it.pos)} of ${fmtTime(it.dur)}` : `Last watched: episode ${it.ep}`;
        return `<div class="hist-item" data-al="${m.id}">${img ? `<img src="${esc(img)}" alt="">` : `<div class="ph"></div>`}
          <div><div class="card-title">${esc(titleOf(m))}</div><div class="card-sub">${esc(sub)}</div></div>
          <button class="btn" data-remove="${m.id}">Remove</button></div>`;
      }).join("")}</div>`;
    $$(".hist-item", page).forEach((el) => (el.onclick = (e) => {
      if (e.target.closest("[data-remove]")) {
        api(`anime/${el.dataset.al}/history`, { method: "DELETE" }).then(() => { el.remove(); toast("Removed"); }).catch((er) => toast(er.message, true));
        return;
      }
      location.hash = "#/anime/" + el.dataset.al;
    }));
  } catch (e) {
    $(".spinner", view)?.remove();
    $(".page", view).insertAdjacentHTML("beforeend", errorBox(e.message));
  }
}

async function pageSettings() {
  view.innerHTML = `<div class="page"><h1 class="page-title">Settings</h1>${spinner()}</div>`;
  let s;
  try { s = await api("settings"); } catch (e) { view.innerHTML = `<div class="page">${errorBox(e.message)}</div>`; return; }
  const opt = (v, cur, l = v) => `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${esc(l)}</option>`;
  $(".page", view).innerHTML = `<h1 class="page-title">Settings</h1>
    <div class="form">
      <div class="field"><div>Language<small>Sub: Japanese audio with subtitles. Dub: English audio.</small></div>
        <div class="seg" id="s-mode"><button data-m="sub">Sub</button><button data-m="dub">Dub</button></div></div>
      <div class="field"><div>Quality<small>Best available, or the closest match.</small></div>
        <select class="sel" name="quality">${["best", "1080", "720", "480", "360", "worst"].map((v) => opt(v, s.quality)).join("")}</select></div>
      <div class="field"><div>Player<small>Used by “Open in player” and the terminal.</small></div>
        <select class="sel" name="player">${(s.termux ? [["auto", "Automatic (mpv-android)"], ["mpv", "mpv-android app"], ["vlc", "VLC for Android app"]] : [["auto", "Automatic"], ["mpv", "mpv"], ["vlc", "VLC"], ["iina", "IINA"], ["syncplay", "Syncplay"]]).map(([v, l]) => opt(v, s.player, l)).join("")}</select></div>
      <div class="field"><div>Skip intro<small>Needs ani-skip; mpv only.</small></div>
        <label class="switch"><input type="checkbox" name="skip" ${s.skip === "1" ? "checked" : ""}><span></span></label></div>
      <div class="field"><div>Download folder<small>For <code>anime -d</code> and the menu.</small></div>
        <input type="text" name="download_dir" value="${esc(s.download_dir)}" placeholder="current folder"></div>
      <p class="muted">Port (${esc(s.port)}) and network access (${s.host === "127.0.0.1" ? "this computer only" : esc(s.host)}) are changed with <code>anime --settings</code>, then restart <code>anime --web</code>. Settings are shared with the terminal menu.</p>
    </div>`;
  const saveSetting = async (k, v) => {
    try { await api("settings", { json: { [k]: v } }); toast("Saved"); } catch (e) { toast(e.message, true); }
  };
  const segUi = (v) => $$("#s-mode button").forEach((b) => b.classList.toggle("on", b.dataset.m === v));
  segUi(s.mode);
  $$("#s-mode button").forEach((b) => (b.onclick = () => { segUi(b.dataset.m); saveSetting("mode", b.dataset.m); }));
  $$(".form select", view).forEach((el) => (el.onchange = () => saveSetting(el.name, el.value)));
  $(".form [name=skip]").onchange = (e) => saveSetting("skip", e.target.checked ? "1" : "0");
  $(".form [name=download_dir]").onchange = (e) => saveSetting("download_dir", e.target.value.trim());
}

// --- router -----------------------------------------------------------------

const routes = [
  [/^#?\/?$/, pageHome, "home"],
  [/^#\/search/, pageSearch, ""],
  [/^#\/browse/, pageBrowse, "browse"],
  [/^#\/anime\/(\d+)/, pageAnime, ""],
  [/^#\/watch\/(\d+)\/([^?]+)/, pageWatch, ""],
  [/^#\/history/, pageHistory, "history"],
  [/^#\/settings/, pageSettings, "settings"],
];

function router() {
  if (cleanup) { try { cleanup(); } catch { /* ignore */ } cleanup = null; }
  const h = location.hash || "#/";
  document.title = "anime";
  if (!h.startsWith("#/search")) $("#search-input").value = "";
  for (const [re, fn, nav] of routes) {
    const m = re.exec(h);
    if (m) {
      $$(".nav a").forEach((a) => a.classList.toggle("active", a.dataset.nav === nav));
      window.scrollTo(0, 0);
      fn(...m.slice(1));
      return;
    }
  }
  view.innerHTML = `<div class="page"><div class="empty">Page not found. <a href="#/">Home</a></div></div>`;
}

$("#search-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const q = $("#search-input").value.trim();
  if (q) location.hash = "#/search?q=" + encodeURIComponent(q);
});
document.addEventListener("keydown", (e) => {
  if (e.key === "/" && !e.target.closest("input,select,textarea")) { e.preventDefault(); $("#search-input").focus(); }
});
window.addEventListener("hashchange", router);
router();
