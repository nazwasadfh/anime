/* anime web: single-page app (no build step, no framework) */
"use strict";

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const view = $("#view");
let cleanup = null; // set by a page that needs to stop things when it is left
const modeKey = (al) => `mode:${al}`;
const scripts = {};
const loadScript = (src) => (scripts[src] ||= new Promise((ok, fail) => {
  const el = document.createElement("script");
  Object.assign(el, { src, onload: ok, onerror: () => { delete scripts[src]; fail(new Error("script")); } });
  document.head.appendChild(el);
}));

// --- helpers ----------------------------------------------------------------

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const icon = (name, cls = "ic") => `<svg class="${cls}" aria-hidden="true"><use href="#i-${name}"/></svg>`;

async function api(path, opts = {}) {
  const init = { ...opts, headers: { ...(opts.headers || {}) } };
  if (opts.json !== undefined) {
    init.method = init.method || "POST";
    init.body = JSON.stringify(opts.json);
    init.headers["Content-Type"] = "application/json";
  }
  const r = await fetch("/api/" + path, init);
  let data = {};
  try { data = await r.json(); } catch { /* empty body */ }
  if (!r.ok) throw new Error(data.error || `The server answered HTTP ${r.status}`);
  return data;
}

let toastTimer;
function toast(text, isErr = false) {
  const t = $("#toast");
  t.textContent = text;
  t.className = "show" + (isErr ? " err" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.className = ""), isErr ? 5000 : 2400);
}

const titleOf = (m) => m.title?.english || m.title?.userPreferred || m.title?.romaji || m.sourceTitle || "Untitled";
const fmtTime = (s) => {
  s = Math.max(0, Math.floor(s || 0));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${sec}` : `${m}:${sec}`;
};
const FORMATS = { TV: "TV", TV_SHORT: "TV short", MOVIE: "Movie", SPECIAL: "Special", OVA: "OVA", ONA: "ONA", MUSIC: "Music" };
const STATUS = { FINISHED: "Finished", RELEASING: "Airing", NOT_YET_RELEASED: "Upcoming", CANCELLED: "Cancelled", HIATUS: "On hiatus" };
const SEASONS = { WINTER: "Winter", SPRING: "Spring", SUMMER: "Summer", FALL: "Fall" };
const cleanDesc = (d) => (d || "").replace(/<br\s*\/?>/gi, "\n").replace(/<[^>]+>/g, "").replace(/\n{3,}/g, "\n\n").trim();
const query = () => new URLSearchParams(location.hash.split("?")[1] || "");
const year = (m) => m.seasonYear || m.startDate?.year || "";
const cover = (m, big) => (big ? m.coverImage?.extraLarge || m.coverImage?.large : m.coverImage?.large || m.coverImage?.extraLarge) || "";
const img = (src, alt = "") => (src ? `<img src="${esc(src)}" alt="${esc(alt)}" loading="lazy" decoding="async">` : "");
const isPhone = () => matchMedia("(max-width: 899px)").matches;

// "TV, 2023": short, readable, no separators to decode
function cardSub(m) {
  return [FORMATS[m.format] || m.format, year(m)].filter(Boolean).join(", ");
}

function card(m, sub) {
  const airing = m.status === "RELEASING" ? `<span class="tag">Airing</span>` : "";
  return `<a class="card" href="#/anime/${m.id}">
    <div class="art" style="background-color:${esc(m.coverImage?.color || "")}">${img(cover(m))}${airing}</div>
    <div class="card-title">${esc(titleOf(m))}</div>
    <div class="card-sub">${esc(sub ?? cardSub(m))}</div>
  </a>`;
}

function continueCard(it) {
  const m = it.media;
  const pic = m.bannerImage || cover(m, true);
  const pct = it.dur ? Math.min(100, (it.pos / it.dur) * 100) : 0;
  const sub = it.state === "progress" ? `Episode ${it.ep}, ${fmtTime(it.dur - it.pos)} left` : `Watched episode ${it.ep}`;
  const href = it.state === "progress" ? `#/watch/${m.id}/${encodeURIComponent(it.ep)}` : `#/anime/${m.id}`;
  return `<div class="wcard" data-href="${href}" tabindex="0" role="link">
    <div class="art wide" style="background-color:${esc(m.coverImage?.color || "")}">${img(pic)}
      ${pct ? `<div class="bar"><i style="width:${pct}%"></i></div>` : ""}</div>
    <button class="remove" data-remove="${m.id}" aria-label="Remove ${esc(titleOf(m))} from history">${icon("close")}</button>
    <div class="card-title">${esc(titleOf(m))}</div>
    <div class="card-sub">${esc(sub)}</div>
  </div>`;
}

function shelf(title, inner, opts = {}) {
  return `<section class="shelf">
    <div class="shelf-head"><h2>${esc(title)}</h2>${opts.more ? `<a href="${opts.more}">See all</a>` : ""}</div>
    <div class="strip ${opts.wide ? "wide" : ""}">${inner}</div>
  </section>`;
}

function wireContinue(root = view) {
  $$(".wcard", root).forEach((c) => {
    c.onclick = (e) => {
      const rm = e.target.closest("[data-remove]");
      if (!rm) return void (location.hash = c.dataset.href);
      e.stopPropagation();
      api(`anime/${rm.dataset.remove}/history`, { method: "DELETE" })
        .then(() => { c.remove(); toast("Removed from history"); })
        .catch((err) => toast(err.message, true));
    };
    c.onkeydown = (e) => e.key === "Enter" && c.click();
  });
}

const spinner = () => `<div class="spinner" role="progressbar" aria-label="Loading"></div>`;
const errorBox = (msg, retry) => `<div class="error">${esc(msg)}${retry ? `<div><button class="btn" data-retry>Try again</button></div>` : ""}</div>`;
const skeletonShelf = () => shelf("", Array(8).fill(`<div><div class="art skel"></div></div>`).join(""));

// --- home -------------------------------------------------------------------

const homeSearch = () => `<div class="home-search"><form class="searchbox" id="home-search" role="search">${icon("search")}
  <input type="search" name="q" placeholder="Search anime" autocomplete="off" enterkeyhint="search" aria-label="Search anime"></form></div>`;

function wireHomeSearch() {
  const f = $("#home-search");
  if (!f) return;
  f.onsubmit = (e) => {
    e.preventDefault();
    const v = f.q.value.trim();
    if (v) location.hash = "#/search?q=" + encodeURIComponent(v);
  };
}

async function pageHome() {
  view.innerHTML = `${homeSearch()}<div class="feature"><div class="feature-art"></div></div>${skeletonShelf()}${skeletonShelf()}`;
  wireHomeSearch();
  let data;
  try {
    data = await api("home");
  } catch (e) {
    view.innerHTML = `<div class="page">${errorBox(e.message, true)}</div>`;
    $("[data-retry]").onclick = pageHome;
    return;
  }
  const f = data.rows[0].items.find((m) => m.bannerImage);
  const typed = $("#home-search input")?.value || "";
  let html = homeSearch();
  if (f) {
    html += `<section class="feature">
      <div class="feature-art" style="background-image:url('${esc(f.bannerImage)}')"></div>
      <div class="feature-body">
        <h1>${esc(titleOf(f))}</h1>
        <div class="facts">${f.averageScore ? `<span><b class="num">${f.averageScore}%</b> score</span>` : ""}<span>${esc(cardSub(f))}</span><span>${esc((f.genres || []).slice(0, 3).join(", "))}</span></div>
        <p>${esc(cleanDesc(f.description || ""))}</p>
        <div class="actions"><a class="btn primary" href="#/anime/${f.id}">${icon("play")}View episodes</a></div>
      </div></section>`;
  }
  if (data.continue.length) html += shelf("Continue watching", data.continue.map(continueCard).join(""), { wide: true, more: "#/history" });
  const more = { trending: "sort=TRENDING_DESC", season: "sort=POPULARITY_DESC&year=" + new Date().getFullYear(), popular: "sort=POPULARITY_DESC", top: "sort=SCORE_DESC" };
  for (const r of data.rows) html += shelf(r.title, r.items.map((m) => card(m)).join(""), { more: "#/browse?" + more[r.key] });
  view.innerHTML = html;
  $("#home-search input").value = typed;
  wireHomeSearch();
  wireContinue();
}

// --- search -----------------------------------------------------------------

async function pageSearch() {
  const q = query().get("q") || "";
  view.innerHTML = `<div class="page">
    <h1 class="page-title">Search</h1>
    <form class="searchbox" id="page-search" role="search">${icon("search")}
      <input type="search" name="q" value="${esc(q)}" placeholder="Title in English or Japanese" autocomplete="off" enterkeyhint="search" aria-label="Search anime">
    </form><div id="results"></div></div>`;
  const input = $("#page-search input");
  $("#page-search").onsubmit = (e) => {
    e.preventDefault();
    const v = input.value.trim();
    if (v) location.hash = "#/search?q=" + encodeURIComponent(v);
    input.blur();
  };
  if (!q) {
    $("#results").innerHTML = `<div class="empty">Search by the English or Japanese title.</div>`;
    if (!isPhone() || !("ontouchstart" in window)) input.focus();
    return;
  }
  $("#results").innerHTML = spinner();
  try {
    const { items } = await api("search?q=" + encodeURIComponent(q));
    $("#results").innerHTML = items.length
      ? `<div class="grid">${items.map((m) => card(m)).join("")}</div>`
      : `<div class="empty">No results for “${esc(q)}”. Try the other title, or fewer words.</div>`;
  } catch (e) {
    $("#results").innerHTML = errorBox(e.message);
  }
}

// --- browse -----------------------------------------------------------------

let genresCache = null;
async function pageBrowse() {
  const p = query();
  const sort = p.get("sort") || "POPULARITY_DESC", genre = p.get("genre") || "", yr = p.get("year") || "", format = p.get("format") || "", status = p.get("status") || "";
  if (!genresCache) genresCache = api("genres").then((d) => d.genres).catch(() => []);
  const genres = await genresCache;
  const thisYear = new Date().getFullYear();
  const opt = (v, label, cur) => `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${esc(label)}</option>`;
  view.innerHTML = `<div class="page"><h1 class="page-title">Browse</h1>
    <div class="filters">
      <select class="sel" name="sort" aria-label="Sort">${[["POPULARITY_DESC", "Most popular"], ["TRENDING_DESC", "Trending"], ["SCORE_DESC", "Highest score"], ["START_DATE_DESC", "Newest"], ["FAVOURITES_DESC", "Most favourited"]].map(([v, l]) => opt(v, l, sort)).join("")}</select>
      <select class="sel" name="genre" aria-label="Genre">${opt("", "All genres", genre)}${genres.map((g) => opt(g, g, genre)).join("")}</select>
      <select class="sel" name="year" aria-label="Year">${opt("", "Any year", yr)}${Array.from({ length: 45 }, (_, k) => String(thisYear + 1 - k)).map((y) => opt(y, y, yr)).join("")}</select>
      <select class="sel" name="format" aria-label="Format">${opt("", "Any format", format)}${Object.entries(FORMATS).map(([v, l]) => opt(v, l, format)).join("")}</select>
      <select class="sel" name="status" aria-label="Status">${opt("", "Any status", status)}${Object.entries(STATUS).map(([v, l]) => opt(v, l, status)).join("")}</select>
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
      for (const [k, v] of [["genre", genre], ["year", yr], ["format", format], ["status", status]]) if (v) np.set(k, v);
      const d = await api("browse?" + np);
      $("#bgrid").insertAdjacentHTML("beforeend", d.items.map((m) => card(m)).join(""));
      more = d.next;
      $("#bmore").innerHTML = !d.items.length && page === 1 ? `<div class="empty">Nothing matches these filters. Remove one to see more.</div>` : "";
    } catch (e) {
      $("#bmore").innerHTML = errorBox(e.message);
      more = false;
    }
    loading = false;
  };
  await load();
  const io = new IntersectionObserver((en) => en[0].isIntersecting && load(), { rootMargin: "800px" });
  io.observe($("#bmore"));
  cleanup = () => io.disconnect();
}

// --- series -----------------------------------------------------------------

// "Episode 3 - Title" lines from AniList: episode number -> {title, thumb}
function streamingMap(m) {
  const map = {};
  for (const s of m.streamingEpisodes || []) {
    const r = /Episode\s+(\d+(?:\.\d+)?)\s*(?:[-:–]\s*(.*))?/i.exec(s.title || "");
    if (r && !map[r[1]]) map[r[1]] = { title: r[2] || "", thumb: s.thumbnail };
  }
  return map;
}

// the episode the main button offers
function nextUp(eps, d) {
  const prog = Object.entries(d.progress || {}).sort((a, b) => b[1].t - a[1].t)[0];
  if (prog && eps.includes(prog[0])) return { ep: prog[0], resume: prog[1].pos };
  const done = new Set([...(d.watched || []), ...(d.history ? [d.history.ep] : [])]);
  let last = -1;
  eps.forEach((e, i) => done.has(e) && (last = i));
  if (last >= 0 && last + 1 < eps.length) return { ep: eps[last + 1] };
  if (last >= 0) return { ep: eps[last], again: true };
  return { ep: eps[0] };
}

// a mode is a pair of audio and subtitles
const AUDIO = { ja: "Japanese", en: "English", pl: "Polish" };
const SUBS = { en: "English", pl: "Polish", off: "Off" };
const COMBOS = { sub: ["ja", "en"], dub: ["en", "off"], plsub: ["ja", "pl"], pldub: ["pl", "off"] };
const modeOf = (a, s) => Object.keys(COMBOS).find((m) => COMBOS[m][0] === a && COMBOS[m][1] === s);
const fixMode = (m) => (m === "pl" ? "plsub" : COMBOS[m] ? m : "");
const isPl = (m) => m === "plsub" || m === "pldub";
const modeName = (m) => { const [a, s] = COMBOS[m] || COMBOS.sub; return s === "off" ? `${AUDIO[a]} audio` : `${AUDIO[a]} audio, ${SUBS[s]} subtitles`; };

function langSwitch(id) {
  const seg = (kind, names, label) => `<div class="lang-row"><span class="lang-label">${label}</span>
    <div class="seg" role="group" aria-label="${label}" data-kind="${kind}">${Object.entries(names).map(([k, l]) =>
      `<button type="button" data-v="${k}">${l}${kind === "a" && k === "pl" ? ' <span class="beta">beta</span>' : ""}</button>`).join("")}</div></div>`;
  return `<div class="lang" id="${id}">${seg("a", AUDIO, "Audio")}${seg("s", SUBS, "Subtitles")}</div>`;
}

// avail: mode -> true (there), false (not there), undefined (still checking)
function langControl(id, getMode, setMode, avail) {
  const root = $("#" + id);
  const ok = (m) => m && (avail ? avail[m] === true || avail[m] === null : true);
  const render = () => {
    const [ca, cs] = COMBOS[getMode()] || COMBOS.sub;
    $$('[data-kind="a"] button', root).forEach((b) => {
      const a = b.dataset.v;
      b.setAttribute("aria-pressed", String(a === ca));
      b.disabled = a !== ca && !Object.keys(COMBOS).some((m) => COMBOS[m][0] === a && ok(m));
      b.title = b.disabled ? (avail && Object.keys(COMBOS).some((m) => COMBOS[m][0] === a && avail[m] === undefined) ? "Checking…" : "Not available for this episode") : "";
    });
    $$('[data-kind="s"] button', root).forEach((b) => {
      const m = modeOf(ca, b.dataset.v);
      b.setAttribute("aria-pressed", String(b.dataset.v === cs));
      b.disabled = b.dataset.v !== cs && !ok(m);
      b.title = b.disabled ? (!m ? `Not with ${AUDIO[ca]} audio` : avail?.[m] === undefined ? "Checking…" : "Not available for this episode") : "";
    });
  };
  $$('[data-kind="a"] button', root).forEach((b) => (b.onclick = () => {
    const cs = (COMBOS[getMode()] || COMBOS.sub)[1];
    const m = modeOf(b.dataset.v, cs) && ok(modeOf(b.dataset.v, cs)) ? modeOf(b.dataset.v, cs)
      : Object.keys(COMBOS).find((x) => COMBOS[x][0] === b.dataset.v && ok(x));
    if (m && m !== getMode()) setMode(m);
    render();
  }));
  $$('[data-kind="s"] button', root).forEach((b) => (b.onclick = () => {
    const m = modeOf((COMBOS[getMode()] || COMBOS.sub)[0], b.dataset.v);
    if (m && m !== getMode()) setMode(m);
    render();
  }));
  render();
  return render;
}

// what an episode has: ani-cli's sub and dub, and the Polish players
function checkLangs(al, ep, avail, done) {
  for (const which of ["base", "pl"]) {
    api(`languages?${new URLSearchParams({ al, ep, which })}`)
      .then((r) => Object.assign(avail, r))
      .catch(() => Object.assign(avail, which === "pl" ? { plsub: false, pldub: false } : { sub: false, dub: false }))
      .finally(done);
  }
}

async function pageAnime(al) {
  view.innerHTML = spinner();
  let d;
  try {
    d = await api("anime/" + al);
  } catch (e) {
    view.innerHTML = `<div class="page">${errorBox(e.message, true)}</div>`;
    $("[data-retry]").onclick = () => pageAnime(al);
    return;
  }
  const m = d.media;
  let mode = fixMode(sessionStorage.getItem(modeKey(al))) || fixMode(d.settings.mode) || "sub";
  const desc = cleanDesc(m.description);
  const studio = (m.studios?.nodes || [])[0]?.name;
  const alt = m.title.romaji && m.title.romaji !== titleOf(m) ? m.title.romaji : m.title.native || "";
  const when = [SEASONS[m.season], year(m)].filter(Boolean).join(" ");
  const facts = [
    m.averageScore ? `<span><b class="num">${m.averageScore}%</b> score</span>` : "",
    when ? `<span>${esc(when)}</span>` : "",
    m.format ? `<span>${esc(FORMATS[m.format] || m.format)}</span>` : "",
    m.episodes ? `<span class="num">${m.episodes} episodes</span>` : "",
    m.duration ? `<span class="num">${m.duration} min</span>` : "",
    m.status ? `<span>${esc(STATUS[m.status] || m.status)}</span>` : "",
    m.nextAiringEpisode ? `<span>Episode ${m.nextAiringEpisode.episode} in ${Math.max(1, Math.round((m.nextAiringEpisode.airingAt * 1000 - Date.now()) / 864e5))} days</span>` : "",
    studio ? `<span>${esc(studio)}</span>` : "",
  ].join("");
  const rel = (m.relations?.edges || []).filter((e) => e.node.type === "ANIME" && ["PREQUEL", "SEQUEL", "SIDE_STORY", "PARENT", "SPIN_OFF", "ALTERNATIVE"].includes(e.relationType));
  const relName = { PREQUEL: "Prequel", SEQUEL: "Sequel", SIDE_STORY: "Side story", PARENT: "Main story", SPIN_OFF: "Spin-off", ALTERNATIVE: "Alternative" };
  const recs = (m.recommendations?.nodes || []).map((n) => n.mediaRecommendation).filter(Boolean);
  const tint = /^#[0-9a-f]{6}$/i.test(m.coverImage?.color || "") ? m.coverImage.color : "";
  document.title = `${titleOf(m)} - anime`;

  view.innerHTML = `
    <article class="series" ${tint ? `style="--tint:${tint}"` : ""}>
      <div class="series-art" ${m.bannerImage ? `style="background-image:url('${esc(m.bannerImage)}')"` : ""}></div>
      <div class="series-wash"></div>
      <header class="series-head">
        <div class="art">${img(cover(m, true), "")}</div>
        <div><h1>${esc(titleOf(m))}</h1>${alt ? `<div class="alt">${esc(alt)}</div>` : ""}</div>
      </header>
      <div class="series-body">
        <div class="facts">${facts}</div>
        <div class="actions">
          <button class="btn primary" id="play-main" disabled><span class="spinner small"></span>Looking for episodes</button>
          <button class="btn" id="play-app" disabled title="Play with ani-cli in mpv, VLC or your phone's player app">${icon("tv")}Player app</button>
          ${langSwitch("mode")}
        </div>
        ${desc ? `<p class="desc clamp" id="desc">${esc(desc).replace(/\n/g, "<br>")}</p>${desc.length > 300 ? `<button class="link" id="more" aria-expanded="false">Show more</button>` : ""}` : ""}
        <div class="genres">${(m.genres || []).map((g) => `<a href="#/browse?genre=${encodeURIComponent(g)}">${esc(g)}</a>`).join("")}</div>
        ${m.trailer?.site === "youtube" ? `<div style="margin-top:8px"><a class="link" target="_blank" rel="noopener" href="https://www.youtube.com/watch?v=${esc(m.trailer.id)}">Watch the trailer on YouTube</a></div>` : ""}
      </div>
      <section class="section" aria-labelledby="eps-h">
        <div class="section-head"><h2 id="eps-h">Episodes</h2><span id="ep-info"></span></div>
        <div id="eps"><div class="eps">${Array(4).fill(`<div class="ep"><div class="art skel"></div><div></div><div></div></div>`).join("")}</div></div>
      </section>
      ${rel.length ? shelf("Related", rel.map((e) => card(e.node, relName[e.relationType] || "")).join("")) : ""}
      ${recs.length ? shelf("More like this", recs.map((r) => card(r)).join("")) : ""}
    </article>`;

  $("#more")?.addEventListener("click", (e) => {
    const open = $("#desc").classList.toggle("clamp") === false;
    e.target.textContent = open ? "Show less" : "Show more";
    e.target.setAttribute("aria-expanded", String(open));
  });
  const avail = {};
  let checked = null;
  const setMode = (v) => {
    const reload = isPl(v) !== isPl(mode);
    mode = v;
    sessionStorage.setItem(modeKey(al), v);
    if (reload) { $("#eps").innerHTML = spinner(); loadEps(); }
  };
  const renderLang = langControl("mode", () => mode, setMode, avail);
  // the languages of the episode that would play: checked once
  const checkFor = (ep) => {
    if (checked) return;
    checked = ep;
    checkLangs(al, ep, avail, renderLang);
  };

  const watch = (ep) => (location.hash = `#/watch/${al}/${encodeURIComponent(ep)}?mode=${mode}`);
  const playApp = async (ep, btn) => {
    const old = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = `<span class="spinner small"></span>`;
    try {
      await api("play", { json: { al, ep, mode } });
      toast(`Opened episode ${ep} in the player app`);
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
    checkFor(up.ep);
    const main = $("#play-main");
    main.disabled = false;
    main.innerHTML = icon("play") + (up.resume ? `Resume episode ${esc(up.ep)} at ${fmtTime(up.resume)}` : up.again ? `Watch episode ${esc(up.ep)} again` : `Play episode ${esc(up.ep)}`);
    main.onclick = () => watch(up.ep);
    const appBtn = $("#play-app");
    appBtn.disabled = false;
    appBtn.onclick = () => playApp(up.ep, appBtn);
    const watched = new Set(d.watched);
    $("#eps").innerHTML = `<div class="eps">${eps.map((e) => {
      const s = smap[e] || {};
      const pr = d.progress[e];
      const seen = watched.has(e);
      return `<div class="ep ${e === up.ep ? "current" : ""}" data-ep="${esc(e)}" tabindex="0" role="link" aria-label="Play episode ${esc(e)}">
        <div class="art">${esc(e)}${img(s.thumb)}${pr ? `<div class="bar"><i style="width:${Math.min(100, (pr.pos / pr.dur) * 100)}%"></i></div>` : ""}</div>
        <div><div class="n">Episode ${esc(e)}${e === up.ep ? (up.resume ? ", in progress" : ", up next") : ""}</div>${s.title ? `<div class="t">${esc(s.title)}</div>` : ""}</div>
        <div class="tools">
          <button data-act="app" aria-label="Open episode ${esc(e)} in the player app" title="Open in the player app">${icon("tv")}</button>
          <button data-act="seen" class="${seen ? "on" : ""}" aria-pressed="${seen}" aria-label="${seen ? "Mark episode " + esc(e) + " as not watched" : "Mark episode " + esc(e) + " as watched"}" title="${seen ? "Watched" : "Mark as watched"}">${icon("check")}</button>
        </div>
      </div>`;
    }).join("")}</div>`;
    $$("#eps .ep").forEach((el) => {
      el.onclick = (ev) => {
        const ep = el.dataset.ep;
        const act = ev.target.closest("[data-act]")?.dataset.act;
        if (act === "app") return playApp(ep, ev.target.closest("button"));
        if (act === "seen") {
          const on = !watched.has(ep);
          api(`anime/${al}/watched`, { json: { ep, watched: on } })
            .then((r) => { d.watched = r.watched; renderEps(); })
            .catch((er) => toast(er.message, true));
          return;
        }
        watch(ep);
      };
      el.onkeydown = (ev) => ev.key === "Enter" && ev.target === el && el.click();
    });
    $("#ep-info").textContent = `${watched.size} of ${eps.length} watched`;
  };

  const loadEps = async () => {
    try {
      const r = await api(`anime/${al}/episodes?mode=${mode}`);
      eps = r.episodes;
      if (!eps.length) throw new Error(isPl(mode) ? "No Polish version of this anime was found." : "No episodes have been released yet.");
      renderEps();
    } catch (e) {
      $("#play-main").innerHTML = "Not available";
      $("#eps").innerHTML = errorBox(e.message, true);
      $("#eps [data-retry]").onclick = () => { $("#eps").innerHTML = spinner(); loadEps(); };
    }
  };
  loadEps();
}

// --- player -----------------------------------------------------------------

async function pageWatch(al, ep) {
  ep = decodeURIComponent(ep);
  let mode = fixMode(query().get("mode")) || fixMode(sessionStorage.getItem(modeKey(al))) || "";
  view.innerHTML = `
    <div class="player" id="player">
      <video id="video" controls autoplay playsinline preload="auto" crossorigin="anonymous"></video>
      <div class="player-msg" id="pmsg"><div>${spinner()}Loading the stream</div></div>
    </div>
    <div class="watch-info">
      <a class="back" href="#/anime/${al}">${icon("back")}Series</a>
      <div><h1 id="ptitle">Episode ${esc(ep)}</h1><div class="sub" id="psub"></div></div>
      <div class="controls">
        <button class="btn" id="prev">${icon("prev")}Previous</button>
        <button class="btn" id="next">Next${icon("next")}</button>
        ${langSwitch("pmode")}
        <select class="sel" id="source" aria-label="Quality and server"></select>
        <button class="btn" id="app" style="grid-column:1/-1">${icon("tv")}Open in the player app</button>
      </div>
      <nav class="ep-picker" id="picker" aria-label="Episodes"></nav>
    </div>`;
  const video = $("#video"), msg = $("#pmsg"), wrap = $("#player");
  let hls = null, dash = null, meta = null, eps = [], watched = new Set(), saveTimer = null, upTimer = null, lastSaved = 0, startAt = 0;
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
  const renderNav = () => {
    $("#prev").disabled = !neighbour(-1);
    $("#next").disabled = !neighbour(1);
    $("#picker").innerHTML = eps.map((e) => `<a href="#/watch/${al}/${encodeURIComponent(e)}?mode=${mode}" class="${e === ep ? "current" : watched.has(e) ? "seen" : ""}" ${e === ep ? 'aria-current="page"' : ""} aria-label="Episode ${esc(e)}">${esc(e)}</a>`).join("");
    $("#picker .current")?.scrollIntoView({ block: "nearest", inline: "center" });
    mediaSession();
  };
  $("#prev").onclick = () => go(neighbour(-1));
  $("#next").onclick = () => go(neighbour(1));
  $("#app").onclick = async () => {
    video.pause();
    try {
      await api("play", { json: { al, ep, mode } });
      toast("Opened in the player app");
    } catch (e) { toast(e.message, true); }
  };

  const avail = {};
  const setModeUi = langControl("pmode", () => mode || "sub", (v) => {
    const reload = isPl(v) !== isPl(mode);
    sessionStorage.setItem(modeKey(al), v);
    startAt = video.currentTime || 0;
    mode = v;
    load();
    if (reload) api(`anime/${al}/episodes?mode=${mode}`).then((r) => { eps = r.episodes; renderNav(); }).catch(() => {});
  }, avail);
  checkLangs(al, ep, avail, setModeUi);

  // phones: rotating to landscape goes fullscreen, and fullscreen locks landscape
  const fsEl = () => document.fullscreenElement || document.webkitFullscreenElement;
  const enterFs = () => {
    if (fsEl()) return;
    const req = wrap.requestFullscreen || wrap.webkitRequestFullscreen;
    if (req) Promise.resolve(req.call(wrap)).catch(() => {});
    else if (video.webkitEnterFullscreen) video.webkitEnterFullscreen(); // iOS
  };
  const onOrientation = () => {
    if (!isPhone() || video.paused) return;
    if (screen.orientation?.type.startsWith("landscape")) enterFs();
    else if (fsEl()) document.exitFullscreen?.().catch(() => {});
  };
  const onFsChange = () => {
    if (fsEl() && isPhone() && matchMedia("(orientation: portrait)").matches) screen.orientation?.lock?.("landscape").catch(() => {});
    if (!fsEl()) screen.orientation?.unlock?.();
  };
  screen.orientation?.addEventListener("change", onOrientation);
  document.addEventListener("fullscreenchange", onFsChange);
  // the video's own fullscreen button targets the video: use the wrapper, so subtitles stay styled
  video.addEventListener("dblclick", (e) => { e.preventDefault(); fsEl() ? document.exitFullscreen() : enterFs(); });

  // lock screen / notification controls
  function mediaSession() {
    if (!("mediaSession" in navigator) || !meta) return;
    const art = cover(meta, true);
    navigator.mediaSession.metadata = new MediaMetadata({
      title: `Episode ${ep}`, artist: titleOf(meta), album: titleOf(meta),
      artwork: art ? [{ src: art, sizes: "460x650", type: "image/jpeg" }] : [],
    });
    const set = (a, fn) => { try { navigator.mediaSession.setActionHandler(a, fn); } catch { /* unsupported action */ } };
    set("previoustrack", neighbour(-1) ? () => go(neighbour(-1)) : null);
    set("nexttrack", neighbour(1) ? () => go(neighbour(1)) : null);
    set("seekbackward", (d) => (video.currentTime -= d.seekOffset || 10));
    set("seekforward", (d) => (video.currentTime += d.seekOffset || 10));
  }

  const attach = (s) => {
    if (hls) { hls.destroy(); hls = null; }
    if (dash) { dash.reset(); dash = null; }
    $$("track", video).forEach((t) => t.remove());
    video.removeAttribute("src");
    if (s.subs) {
      const t = document.createElement("track");
      Object.assign(t, { kind: "subtitles", label: "English", srclang: "en", src: s.subs, default: true });
      video.appendChild(t);
      t.addEventListener("load", () => (t.track.mode = "showing"));
    }
    if (s.dash) {
      loadScript("/vendor/dash.min.js").then(() => {
        if (!window.dashjs) throw new Error();
        dash = dashjs.MediaPlayer().create();
        dash.updateSettings({ streaming: { buffer: { bufferTimeAtTopQuality: isPhone() ? 20 : 40 } } });
        dash.on(dashjs.MediaPlayer.events.ERROR, (ev) => say(`This source did not load (${esc(ev.error?.message || "DASH error")}).<br>Choose another source, or open the episode in the player app.`));
        dash.initialize(video, s.src, true);
      }).catch(() => say("This browser cannot play this stream.<br>Open the episode in the player app."));
    }
    const native = video.canPlayType("application/vnd.apple.mpegurl");
    if (s.hls && window.Hls && Hls.isSupported()) {
      // phones: a shorter buffer saves memory and data
      hls = new Hls({ maxBufferLength: isPhone() ? 30 : 60, maxMaxBufferLength: isPhone() ? 60 : 120, enableWorker: true });
      hls.loadSource(s.src);
      hls.attachMedia(video);
      hls.on(Hls.Events.ERROR, (_, data) => {
        if (!data.fatal) return;
        if (data.type === Hls.ErrorTypes.MEDIA_ERROR) return hls.recoverMediaError();
        say(`This source did not load (${esc(data.details)}).<br>Choose another source, or open the episode in the player app.`);
      });
    } else if (s.dash) {
      // dash.js attaches itself above
    } else if (s.hls && !native) {
      say("This browser cannot play this stream.<br>Open the episode in the player app.");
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
    say(`${spinner()}Loading the stream`);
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
      say(`${esc(e.message)}<br>Choose other audio or subtitles${$("#source").options.length > 1 ? ", or another player" : ""}.`);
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
    box.innerHTML = `<span>Episode ${esc(n)} in <b class="num" id="cd">${left}</b> s</span><button class="btn primary" id="go">Play now</button><button class="btn quiet" id="stay">Cancel</button>`;
    wrap.appendChild(box);
    $("#go").onclick = () => go(n);
    $("#stay").onclick = () => { clearInterval(upTimer); box.remove(); };
    upTimer = setInterval(() => { left--; const c = $("#cd"); if (c) c.textContent = left; if (left <= 0) { clearInterval(upTimer); go(n); } }, 1000);
  });
  const onKey = (e) => {
    if (e.target.closest("input,select,textarea") || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === "f") fsEl() ? document.exitFullscreen() : enterFs();
    else if (e.key === " " || e.key === "k") { e.preventDefault(); video.paused ? video.play() : video.pause(); }
    else if (e.key === "ArrowRight") video.currentTime += 10;
    else if (e.key === "ArrowLeft") video.currentTime -= 10;
    else if (e.key === "N") go(neighbour(1));
    else if (e.key === "P") go(neighbour(-1));
    else if (e.key === "c") { const t = video.textTracks[0]; if (t) t.mode = t.mode === "showing" ? "hidden" : "showing"; }
  };
  document.addEventListener("keydown", onKey);
  const onHide = () => save(true);
  window.addEventListener("pagehide", onHide);
  document.addEventListener("visibilitychange", onHide);
  saveTimer = setInterval(() => save(false), 15000);
  cleanup = () => {
    save(true);
    clearInterval(saveTimer);
    clearInterval(upTimer);
    document.removeEventListener("keydown", onKey);
    window.removeEventListener("pagehide", onHide);
    document.removeEventListener("visibilitychange", onHide);
    screen.orientation?.removeEventListener("change", onOrientation);
    document.removeEventListener("fullscreenchange", onFsChange);
    if (fsEl()) document.exitFullscreen?.().catch(() => {});
    if ("mediaSession" in navigator) navigator.mediaSession.metadata = null;
    if (hls) hls.destroy();
    if (dash) dash.reset();
    video.pause();
    video.removeAttribute("src");
    video.load();
  };

  // metadata, resume position and the episode list, alongside the stream
  api("anime/" + al).then((d) => {
    meta = d.media;
    if (!mode) { mode = fixMode(d.settings.mode) || "sub"; setModeUi(); }
    watched = new Set(d.watched);
    $("#ptitle").textContent = titleOf(meta);
    $("#psub").textContent = `Episode ${ep}`;
    document.title = `${titleOf(meta)}, episode ${ep} - anime`;
    const pr = d.progress[ep];
    if (pr && pr.pos > 5 && !video.currentTime) {
      if (video.readyState >= 1) video.currentTime = pr.pos;
      else startAt = pr.pos;
      toast(`Resuming at ${fmtTime(pr.pos)}`);
    }
    renderNav();
  }).catch(() => {});
  api(`anime/${al}/episodes?mode=${mode || ""}`).then((r) => { eps = r.episodes; renderNav(); }).catch(() => renderNav());
  load();
}

// --- history ----------------------------------------------------------------

async function pageHistory() {
  view.innerHTML = `<div class="page"><h1 class="page-title">History</h1><div id="hist">${spinner()}</div></div>`;
  try {
    const { items } = await api("continue");
    if (!items.length) {
      $("#hist").innerHTML = `<div class="empty">Nothing here yet. Episodes you watch here or with ani-cli appear in this list.</div>`;
      return;
    }
    $("#hist").innerHTML = `<div class="rows">${items.map((it) => {
      const m = it.media;
      const sub = it.state === "progress" ? `Episode ${it.ep}, stopped at ${fmtTime(it.pos)} of ${fmtTime(it.dur)}` : `Last watched episode ${it.ep}`;
      return `<div class="rowitem" data-al="${m.id}" tabindex="0" role="link">
        <div class="art" style="background-color:${esc(m.coverImage?.color || "")}">${img(cover(m))}</div>
        <div><div class="card-title">${esc(titleOf(m))}</div><div class="card-sub">${esc(sub)}</div></div>
        <button class="btn icon quiet" data-remove="${m.id}" aria-label="Remove ${esc(titleOf(m))} from history">${icon("close")}</button></div>`;
    }).join("")}</div><p class="note">This list is shared with ani-cli: <code>ani-cli -c</code> continues from it.</p>`;
    $$(".rowitem").forEach((el) => {
      el.onclick = (e) => {
        if (e.target.closest("[data-remove]")) {
          api(`anime/${el.dataset.al}/history`, { method: "DELETE" })
            .then(() => { el.remove(); toast("Removed from history"); })
            .catch((er) => toast(er.message, true));
          return;
        }
        location.hash = "#/anime/" + el.dataset.al;
      };
      el.onkeydown = (e) => e.key === "Enter" && e.target === el && el.click();
    });
  } catch (e) {
    $("#hist").innerHTML = errorBox(e.message);
  }
}

// --- settings ---------------------------------------------------------------

async function pageSettings() {
  view.innerHTML = `<div class="page"><h1 class="page-title">Settings</h1><div id="set">${spinner()}</div></div>`;
  let s;
  try { s = await api("settings"); } catch (e) { $("#set").innerHTML = errorBox(e.message); return; }
  const opt = (v, cur, l = v) => `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${esc(l)}</option>`;
  const players = s.termux
    ? [["auto", "Automatic (mpv)"], ["mpv", "mpv-android"], ["vlc", "VLC for Android"]]
    : [["auto", "Automatic"], ["mpv", "mpv"], ["vlc", "VLC"], ["iina", "IINA"], ["syncplay", "Syncplay"]];
  $("#set").innerHTML = `<div class="settings">
      <div class="setting"><div class="label">Audio and subtitles<small>What plays first. Each anime page shows what an episode has; Polish (beta) is gathered from several sites and is not there for every anime.${s.ytdlp ? "" : " Polish needs yt-dlp."}</small></div>${langSwitch("s-mode")}</div>
      <div class="setting"><label class="label" for="s-q">Quality<small>The closest available is used.</small></label>
        <select class="sel" id="s-q" name="quality">${[["best", "Best"], ["1080", "1080p"], ["720", "720p"], ["480", "480p"], ["360", "360p"], ["worst", "Lowest"]].map(([v, l]) => opt(v, s.quality, l)).join("")}</select></div>
      <div class="setting"><label class="label" for="s-p">Player app<small>For “Open in the player app” and the terminal.</small></label>
        <select class="sel" id="s-p" name="player">${players.map(([v, l]) => opt(v, s.player, l)).join("")}</select></div>
      <div class="setting"><label class="label" for="s-skip">Skip openings<small>Needs ani-skip. mpv only.</small></label>
        <span class="switch"><input type="checkbox" id="s-skip" name="skip" ${s.skip === "1" ? "checked" : ""}><span></span></span></div>
      <div class="setting"><label class="label" for="s-dl">Download folder<small>Used by <code>anime -d</code>.</small></label>
        <input type="text" id="s-dl" name="download_dir" value="${esc(s.download_dir)}" placeholder="Current folder"></div>
    </div>
    <p class="note">The port (${esc(s.port)}) and who can connect (${s.host === "127.0.0.1" ? "this device only" : esc(s.host)}) are changed in the terminal with <code>anime --settings</code>. These settings are shared with the terminal menu.</p>`;
  const saveSetting = async (k, v) => {
    try { await api("settings", { json: { [k]: v } }); toast("Saved"); } catch (e) { toast(e.message, true); }
  };
  let smode = fixMode(s.mode) || "sub";
  langControl("s-mode", () => smode, (v) => { smode = v; saveSetting("mode", v); }, null);
  $$("#set select").forEach((el) => (el.onchange = () => saveSetting(el.name, el.value)));
  $("#s-skip").onchange = (e) => saveSetting("skip", e.target.checked ? "1" : "0");
  $("#s-dl").onchange = (e) => saveSetting("download_dir", e.target.value.trim());
}

// --- router -----------------------------------------------------------------

const routes = [
  [/^#?\/?$/, pageHome, "home"],
  [/^#\/search/, pageSearch, "search"],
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
  setNav(false);
  for (const [re, fn, nav] of routes) {
    const m = re.exec(h);
    if (!m) continue;
    $$("[data-nav]").forEach((a) => {
      const on = a.dataset.nav === nav;
      a.classList.toggle("active", on);
      on ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current");
    });
    window.scrollTo(0, 0);
    fn(...m.slice(1));
    return;
  }
  view.innerHTML = `<div class="page"><div class="empty">This page does not exist. <a class="link" href="#/">Go to Home</a></div></div>`;
}

// the sidebar: a drawer on phones; on wide screens the button folds it to icons
const wide = matchMedia("(min-width: 900px)");
function setNav(open) {
  document.body.classList.toggle("nav-open", open && !wide.matches);
  $("#scrim").hidden = !(open && !wide.matches);
  $("#menu-btn").setAttribute("aria-expanded", String(wide.matches ? !document.body.classList.contains("nav-mini") : open));
}
document.body.classList.toggle("nav-mini", localStorage.getItem("nav-mini") === "1");
$("#menu-btn").onclick = () => {
  if (wide.matches) {
    const mini = document.body.classList.toggle("nav-mini");
    localStorage.setItem("nav-mini", mini ? "1" : "0");
    setNav(false);
  } else setNav(!document.body.classList.contains("nav-open"));
};
$("#scrim").onclick = () => setNav(false);
$$("#sidebar a").forEach((a) => (a.onclick = () => setNav(false)));
wide.addEventListener("change", () => setNav(false));
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && document.body.classList.contains("nav-open")) { setNav(false); $("#menu-btn").focus(); return; }
  if (e.key !== "/" || e.target.closest("input,select,textarea")) return;
  e.preventDefault();
  const box = $("#home-search input, #page-search input");
  if (box) box.focus();
  else location.hash = "#/search";
});
window.addEventListener("hashchange", router);
router();
