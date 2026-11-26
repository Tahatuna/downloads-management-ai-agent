"use strict";
// Downloads UI. Folders are real directories (a drop moves the file); lists are shortcuts.
// The library is polled only while something is downloading.

const POLL_MS = 2000;
const STATUS_LABEL = { queued: "Queued", downloading: "Downloading", done: "Done", failed: "Failed",
                       duplicate: "Duplicate", missing: "File missing" };
const KIND = {
  audio: { noun: "song", ext: ".mp3", fmt: "MP3", type: "MP3 audio", play: "Play", plural: "music",
           placeholder: "Songs to download as MP3, one per line: “Artist - Title” or a link" },
  video: { noun: "video", ext: ".mp4", fmt: "MP4", type: "MPEG-4 video", play: "Watch", plural: "videos",
           placeholder: "Videos to download, one per line: “Artist - Title” or a link" },
};
const TREE_INDENT_PX = 14;
const MAX_RATING = 10;           // the same limit as the server (config.MAX_RATING)
const RATING_SETTLE_MS = 1500;   // re-sort delay after the last heart press
const REPEAT_MODES = ["off", "all", "one"];
const REPEAT_LABEL = { off: "Repeat: off", all: "Repeat: the whole list", one: "Repeat: this one" };
// heart outline in a 16x16 box; the filled part rises with the rating
const HEART = "M8 13.4C5.2 11.5 2.4 9.2 2.4 6.3 2.4 4.4 3.8 3.1 5.5 3.1c1 0 2 .5 2.5 1.4.5-.9 1.5-1.4 2.5-1.4 1.7 0 3.1 1.3 3.1 3.2 0 2.9-2.8 5.2-5.6 7.1z";
const ALL = "all";   // virtual view: everything, in every folder
const TOP = "top";   // the library folder itself (folder_id null)
// other views: "f:<folder id>", "pl:<list id>", "tag:<name>"

// 16px line icons
const ICON = {
  all: '<svg viewBox="0 0 16 16" aria-hidden="true"><rect x="2.5" y="2.5" width="4.5" height="4.5" rx="1"/><rect x="9" y="2.5" width="4.5" height="4.5" rx="1"/><rect x="2.5" y="9" width="4.5" height="4.5" rx="1"/><rect x="9" y="9" width="4.5" height="4.5" rx="1"/></svg>',
  home: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2.5 7 8 2.5 13.5 7v5.5a1 1 0 0 1-1 1h-9a1 1 0 0 1-1-1z"/></svg>',
  folder: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2 4.5A1.5 1.5 0 0 1 3.5 3h2.6l1.4 1.5h5A1.5 1.5 0 0 1 14 6v5.5a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 2 11.5z"/></svg>',
  list: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M6 4h7.5M6 8h7.5M6 12h7.5"/><circle class="fill" cx="3" cy="4" r=".9"/><circle class="fill" cx="3" cy="8" r=".9"/><circle class="fill" cx="3" cy="12" r=".9"/></svg>',
  audio: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M6 11.5V3.5l7-1.5v8"/><circle cx="4.25" cy="11.5" r="1.75"/><circle cx="11.25" cy="10" r="1.75"/></svg>',
  video: '<svg viewBox="0 0 16 16" aria-hidden="true"><rect x="1.5" y="3.5" width="9" height="9" rx="1.5"/><path d="m10.5 7 4-2.5v7l-4-2.5"/></svg>',
  play: '<svg viewBox="0 0 16 16" aria-hidden="true"><path class="fill" d="M5 3.2v9.6a.5.5 0 0 0 .77.42l7.3-4.8a.5.5 0 0 0 0-.84l-7.3-4.8A.5.5 0 0 0 5 3.2z"/></svg>',
  minus: '<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="6"/><path d="M5.5 8h5"/></svg>',
  repeat: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 7.5V7a2.5 2.5 0 0 1 2.5-2.5H13M11 2.5l2 2-2 2M13 8.5V9a2.5 2.5 0 0 1-2.5 2.5H3M5 9.5l-2 2 2 2"/></svg>',
  repeatOne: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 7.5V7a2.5 2.5 0 0 1 2.5-2.5H13M11 2.5l2 2-2 2M13 8.5V9a2.5 2.5 0 0 1-2.5 2.5H3M5 9.5l-2 2 2 2"/><path d="M7.3 7.4 8.4 6.6v3.6"/></svg>',
};

const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const state = {
  view: ALL,
  type: "all",        // list filter: all, audio or video
  sort: "default",    // default (the view's own order) or rating
  addKind: "audio",   // what the add form downloads
  folders: [],
  tracks: [],
  playlists: [],
  busy: false,
  root: "",
};
let pollTimer = null;
let dragging = null;  // { type: "track" | "folder", id }
let loaded = false;
// what is playing: a queue of track ids (one item, or a list from the chosen item on)
const player = { queue: [], index: -1, listName: "", repeat: "off" };
let frozenOrder = null;                // row order held while hearts are pressed
let settleTimer = null;
let ratingSaves = Promise.resolve();   // saves run one after another
const pendingRating = new Map();       // track id -> points not yet confirmed by the server
let heartSeq = 0;
let videoClosingForNext = false; // a video window closing to continue with audio
let infoId = null;               // the item shown in the Info panel

function storageGet(key) { try { return localStorage.getItem(key); } catch { return null; } }
function storageSet(key, value) { try { localStorage.setItem(key, value); } catch { /* private mode: not remembered */ } }

async function api(method, path, body) {
  const res = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json", "X-Requested-With": "musicdl-ui" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = data.detail;
    throw new Error(Array.isArray(d) ? "Invalid input" : d || `Request failed (${res.status})`);
  }
  return data;
}

const TOAST_MS = 4000;
const UNDO_TOAST_MS = 6000;
let toastTimer = null;
let toastAction = null;

// short notice; an action (e.g. Undo) adds a button
function notify(msg, action = null) {
  const t = $("#toast");
  toastAction = action;
  t.innerHTML = `<span>${esc(msg)}</span>${action ? `<button type="button" data-toast-act>${esc(action.label)}</button>` : ""}`;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; toastAction = null; }, action ? UNDO_TOAST_MS : TOAST_MS);
}

$("#toast").addEventListener("click", (ev) => {
  if (!ev.target.closest("[data-toast-act]") || !toastAction) return;
  const act = toastAction;
  toastAction = null;
  $("#toast").hidden = true;
  act.run();
});

// ---------------------------------------------------------------- helpers

const trackById = (id) => state.tracks.find((t) => t.id === id);
const folderById = (id) => state.folders.find((f) => f.id === id);
const playlistById = (id) => state.playlists.find((p) => p.id === id);
const childrenOf = (parentId) => state.folders.filter((f) => f.parent_id === parentId);
const viewKind = () => state.view.split(":")[0];                       // all, top, f, pl, tag
const viewArg = () => state.view.slice(state.view.indexOf(":") + 1);
const viewFolderId = () => (viewKind() === "f" ? Number(viewArg()) : null);
const viewPlaylist = () => (viewKind() === "pl" ? playlistById(Number(viewArg())) : null);
const isFolderView = () => [ALL, TOP, "f"].includes(viewKind());
const ofType = (t) => state.type === "all" || t.kind === state.type;
const hasTag = (t, tag) => t.tags.some((x) => x.toLowerCase() === tag.toLowerCase());

function viewTracks() {
  const k = viewKind();
  if (k === ALL) return state.tracks;
  if (k === TOP) return state.tracks.filter((t) => t.folder_id == null);
  if (k === "f") return state.tracks.filter((t) => t.folder_id === viewFolderId());
  if (k === "tag") return state.tracks.filter((t) => hasTag(t, viewArg()));
  const pl = viewPlaylist();
  return pl ? pl.track_ids.map(trackById).filter(Boolean) : [];
}

function folderPath(id) {
  const names = [];
  for (let f = folderById(id), n = 0; f && n < 20; f = folderById(f.parent_id), n++) names.unshift(f.name);
  return names;
}

function isInside(folderId, ancestorId) {
  for (let f = folderById(folderId), n = 0; f && n < 20; f = folderById(f.parent_id), n++) {
    if (f.id === ancestorId) return true;
  }
  return false;
}

function fmtDuration(s) {
  if (s == null) return "";
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${sec}` : `${m}:${sec}`;
}

function fmtSize(bytes) {
  if (bytes == null) return "";
  return bytes >= 1e9 ? `${(bytes / 1e9).toFixed(2)} GB` : bytes >= 1e6 ? `${(bytes / 1e6).toFixed(1)} MB`
    : `${Math.max(1, Math.round(bytes / 1e3))} KB`;
}

function fmtDate(utc) {
  const d = new Date(utc);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

const nameOf = (t) => (t.filename ? t.filename.replace(/\.(mp3|mp4)$/i, "") : t.query);
const thumbUrl = (t) => `/api/tracks/${t.id}/thumb?v=${encodeURIComponent(t.updated_at)}`;
const safeHttpUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : null);

// small corner mark on a picture: a song and its video can share the same picture
const kindBadge = (t) => (t.thumb === "ok" ? `<span class="kind-badge">${t.kind === "video" ? "▶" : "♪"}</span>` : "");

function artHtml(t, cls) {
  return t.thumb === "ok"
    ? `<img class="${cls}" src="${esc(thumbUrl(t))}" alt="" loading="lazy" decoding="async" draggable="false">`
    : `<span class="${cls} art-icon">${ICON[t.kind]}</span>`;
}

// ---------------------------------------------------------------- render: sidebar

function treeNode({ key, label, depth, count, icon, menu, drop, draggableFolder }) {
  const current = state.view === key;
  const attrs = [
    draggableFolder != null ? `data-folder="${draggableFolder}" draggable="true"` : "",
    drop ? `data-drop="${drop}"` : "",
  ].join(" ");
  return `<li><div class="node${current ? " on" : ""}" data-depth="${depth}" ${attrs}>
    <button type="button" class="node-main" data-view="${esc(key)}" ${current ? 'aria-current="page"' : ""} title="${esc(label)}">
      ${ICON[icon]}<span class="node-name">${esc(label)}</span><span class="count">${count || ""}</span>
    </button>
    ${menu ? `<button type="button" class="icon node-menu" data-node-menu="${esc(menu)}" aria-haspopup="menu" aria-expanded="false" aria-label="Actions for ${esc(label)}">⋯</button>` : ""}
  </div></li>`;
}

function renderSidebar() {
  // counts follow the Music / Videos filter
  const typed = state.tracks.filter(ofType);
  const direct = new Map();
  for (const t of typed) direct.set(t.folder_id ?? TOP, (direct.get(t.folder_id ?? TOP) || 0) + 1);

  $("#lib-nav").innerHTML = treeNode({ key: ALL, label: "All downloads", depth: 0, count: typed.length, icon: "all" });
  const walk = (parentId, depth) => childrenOf(parentId).map((f) =>
    treeNode({ key: `f:${f.id}`, label: f.name, depth, count: direct.get(f.id), icon: "folder", menu: `f:${f.id}`,
               drop: `f:${f.id}`, draggableFolder: f.id }) + walk(f.id, depth + 1)).join("");
  $("#tree").innerHTML =
    treeNode({ key: TOP, label: "Library", depth: 0, count: direct.get(TOP), icon: "home", drop: TOP }) + walk(null, 1);
  document.querySelectorAll(".sidebar .node").forEach((el) => {
    // indent via the CSSOM: the CSP blocks style="" attributes
    el.style.paddingLeft = `${Number(el.dataset.depth) * TREE_INDENT_PX}px`;
  });

  $("#lists").innerHTML = state.playlists.map((p) => treeNode({
    key: `pl:${p.id}`, label: p.name, depth: 0, icon: "list", menu: `p:${p.id}`, drop: `pl:${p.id}`,
    count: p.track_ids.map(trackById).filter((t) => t && ofType(t)).length,
  })).join("");
  $("#lists-empty").hidden = state.playlists.length > 0;

  const tagCount = new Map();
  for (const t of typed) for (const tag of t.tags) tagCount.set(tag, (tagCount.get(tag) || 0) + 1);
  const tags = [...tagCount].sort((a, b) => a[0].localeCompare(b[0]));
  $("#tags-head").hidden = $("#tags").hidden = !tags.length;
  $("#tags").innerHTML = tags.map(([tag, n]) => {
    const key = `tag:${tag}`;
    return `<button type="button" class="tag${state.view === key ? " on" : ""}" data-view="${esc(key)}" aria-pressed="${state.view === key}">${esc(tag)} <span class="n">${n}</span></button>`;
  }).join("");

  const queued = state.tracks.filter((t) => t.status === "queued").length;
  const active = state.tracks.find((t) => t.status === "downloading");
  $("#queue").hidden = !active && !queued;
  if (active || queued) {
    const pct = active?.progress != null ? ` ${Math.round(active.progress)}%` : "";
    $("#queue-text").textContent = [active && `Downloading${pct}`, queued && `${queued} waiting`].filter(Boolean).join(" · ");
  }
}

// ---------------------------------------------------------------- render: list

function subLine(t) {
  const bits = [];
  if (viewKind() !== "f" && viewKind() !== TOP && t.folder_id != null) bits.push(folderPath(t.folder_id).join(" / "));
  if (t.status === "failed" || t.status === "missing") bits.push(t.error || "");
  else if (t.status === "duplicate") {
    const orig = trackById(t.dup_of);
    bits.push(orig ? `Same as “${nameOf(orig)}”` : "Same as another item");
  }
  return bits.filter(Boolean).join(" · ");
}

function statusBadge(t) {
  if (t.status === "done") return "";
  let label = STATUS_LABEL[t.status];
  if (t.status === "downloading" && t.progress != null) label += ` ${Math.round(t.progress)}%`;
  return `<span class="badge ${t.status}">${esc(label)}</span>`;
}

function formatCell(t) {
  const k = KIND[t.kind];
  if (t.kind !== "video") return k.fmt;
  if (t.status === "done" && t.height) return `${k.fmt} · ${t.height}p`;
  return t.max_height && t.status !== "done" ? `${k.fmt} · ≤${t.max_height}p` : k.fmt;
}

// by rating, high to low; ties keep the view's own order
function sortTracks(list) {
  if (state.sort !== "rating") return list;
  const own = new Map(list.map((t, i) => [t.id, i]));
  if (frozenOrder) {
    const rank = new Map(frozenOrder.map((id, i) => [id, i]));
    return [...list].sort((a, b) => (rank.get(a.id) ?? rank.size) - (rank.get(b.id) ?? rank.size) || own.get(a.id) - own.get(b.id));
  }
  return [...list].sort((a, b) => b.rating - a.rating || own.get(a.id) - own.get(b.id));
}

function visibleTracks() {
  const q = $("#filter").value.trim().toLowerCase();
  return sortTracks(viewTracks().filter((t) => ofType(t) &&
    (!q || `${nameOf(t)} ${t.query} ${t.title || ""} ${t.tags.join(" ")}`.toLowerCase().includes(q))));
}

// ---------------------------------------------------------------- rating (hearts)

// the part of the heart below a rising line is filled: 7 of 10 points fills 70%
function heartHtml(rating) {
  const id = `heart-clip-${++heartSeq}`;
  const top = (16 * (1 - rating / MAX_RATING)).toFixed(2);
  return `<svg class="heart" viewBox="0 0 16 16" aria-hidden="true"><defs><clipPath id="${id}"><rect x="0" y="${top}" width="16" height="16"/></clipPath></defs>` +
    `<path class="heart-fill" clip-path="url(#${id})" d="${HEART}"/><path d="${HEART}"/></svg>`;
}

function rateButton(t, size = "") {
  const r = t.rating;
  const hint = r >= MAX_RATING ? `${r}/${MAX_RATING}, the maximum` : `${r ? `${r}/${MAX_RATING}` : "Not rated"} — click to add a point`;
  return `<button type="button" class="rate${r ? " on" : ""} ${size}" data-rate="${t.id}" aria-label="Rating ${r} of ${MAX_RATING}. ${r >= MAX_RATING ? "Maximum reached" : "Add a point"}" title="${hint}">${heartHtml(r)}<span class="rate-n">${r || ""}</span></button>`;
}

// Saved as an absolute number, one request at a time. While sorted by rating, rows stay put
// until a moment after the last press, so the next press does not land on another song.
function setRating(t, value) {
  value = Math.max(0, Math.min(MAX_RATING, value));
  if (value === t.rating) return;
  if (state.sort === "rating" && !frozenOrder) frozenOrder = visibleTracks().map((x) => x.id);
  t.rating = value;
  pendingRating.set(t.id, value);
  refreshRating(t);
  clearTimeout(settleTimer);
  if (state.sort === "rating") settleTimer = setTimeout(() => { frozenOrder = null; renderTracksKeepFocus(); }, RATING_SETTLE_MS);
  ratingSaves = ratingSaves.then(async () => {
    const sent = pendingRating.get(t.id);
    if (sent === undefined) return; // an earlier queued request already sent the latest value
    try {
      await api("PUT", `/api/tracks/${t.id}/rating`, { rating: sent });
      if (pendingRating.get(t.id) === sent) pendingRating.delete(t.id);
    } catch (e) {
      pendingRating.delete(t.id);
      notify(e.message);
      load();
    }
  });
}

function pressHeart(t) {
  if (t.rating >= MAX_RATING) {
    notify(`Already at the maximum (${MAX_RATING}). Lower it from the ⋯ menu or the Info panel.`);
    return;
  }
  setRating(t, t.rating + 1);
}

// rows are rebuilt on every draw; put keyboard focus back on the heart
function renderTracksKeepFocus() {
  const heart = document.activeElement?.closest?.("#tracks") && document.activeElement.dataset?.rate;
  renderTracks();
  if (heart) document.querySelector(`#tracks [data-rate="${heart}"]`)?.focus();
}

// redraw every place the rating shows
function refreshRating(t) {
  const focused = document.activeElement;
  const dialog = focused?.closest?.("dialog");
  const refocus = focused?.dataset?.rate === String(t.id);
  renderTracks();
  if ($("#info-dialog").open && infoId === t.id) renderInfoRating(t);
  if ($("#np-dialog").open && player.queue[player.index] === t.id) renderNpRating(t);
  if (refocus) (dialog || document).querySelector(`[data-rate="${t.id}"]`)?.focus();
}

function renderInfoRating(t) {
  $("#info-rating").hidden = t.status !== "done";
  $("#info-rate-slot").innerHTML = rateButton(t, "big");
  $("#info-rate-text").textContent = t.rating ? `${t.rating} / ${MAX_RATING}` : "Not rated";
  $("#info-rate-down").disabled = !t.rating;
  $("#info-rate-clear").hidden = !t.rating;
}

function renderNpRating(t) {
  $("#np-rate-slot").innerHTML = t.status === "done" ? rateButton(t, "big") : "";
}

document.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-rate]");
  const t = b && trackById(Number(b.dataset.rate));
  if (t) pressHeart(t);
});

// ---------------------------------------------------------------- repeat

function renderRepeat() {
  const mode = player.repeat;
  document.querySelectorAll("[data-repeat]").forEach((b) => {
    b.innerHTML = mode === "one" ? ICON.repeatOne : ICON.repeat;
    b.setAttribute("aria-pressed", String(mode !== "off"));
    b.setAttribute("aria-label", `${REPEAT_LABEL[mode]}. Click to change`);
    b.title = `${REPEAT_LABEL[mode]} — click to change`;
  });
  // repeat-one loops inside the media element (gapless)
  $("#audio").loop = $("#video").loop = mode === "one";
  if ($("#np-dialog").open) renderNpButtons();
}

document.addEventListener("click", (ev) => {
  if (!ev.target.closest("[data-repeat]")) return;
  player.repeat = REPEAT_MODES[(REPEAT_MODES.indexOf(player.repeat) + 1) % REPEAT_MODES.length];
  storageSet("musicdl.repeat", player.repeat);
  renderRepeat();
});

function emptyText(inViewCount, typedCount) {
  if (typedCount) return "Nothing matches the search.";
  const what = state.type === "all" ? "" : ` ${KIND[state.type].plural}`;
  if (inViewCount && state.type !== "all") return `No${what} here. Switch to “All” to see the rest.`;
  const k = viewKind();
  if (k === "pl") return "This list is empty. Drag items onto it in the sidebar, or use “Add to list…” in an item’s ⋯ menu.";
  if (k === ALL) return "Nothing downloaded yet. Paste songs or links above.";
  if (k === TOP) return "Nothing at the top level. Everything is in folders.";
  return "This folder is empty. Drag items here, or add a list above while it is open.";
}

function renderTracks() {
  const viewItems = viewTracks();
  const typed = viewItems.filter(ofType);
  const shown = visibleTracks();
  const table = $("#tracks");
  const inList = viewKind() === "pl";
  const playingId = player.queue[player.index];

  for (const type of ["all", "audio", "video"]) {
    const n = type === "all" ? viewItems.length : viewItems.filter((t) => t.kind === type).length;
    $(`#n-${type}`).textContent = n || "";
  }
  $("#state").textContent = !loaded ? "Loading…" : shown.length ? "" : emptyText(viewItems.length, typed.length);
  $("#state").hidden = !!shown.length;
  table.hidden = !shown.length;
  table.classList.toggle("in-list", inList);
  table.tBodies[0].innerHTML = shown.map((t) => {
    const name = nameOf(t);
    const sub = subLine(t);
    const k = KIND[t.kind];
    const art = t.status === "done"
      ? `<button type="button" class="art-btn ${t.kind}" data-play="${t.id}" aria-label="${k.play} ${esc(name)}" title="${k.play}">${artHtml(t, "art")}${kindBadge(t)}<span class="art-play">${ICON.play}</span></button>`
      : `<span class="art-btn ${t.kind}">${artHtml(t, "art")}${kindBadge(t)}</span>`;
    const tags = t.tags.map((tag) => `<span class="chip">${esc(tag)}</span>`).join("");
    return `<tr data-id="${t.id}" draggable="true" class="${t.id === playingId ? "is-playing" : ""} ${t.status === "done" ? "" : "not-done"}">
      <td class="c-kind">${art}</td>
      <td><button type="button" class="name" data-name="${t.id}" title="${esc(name)}${t.status === "done" ? ` — ${k.play.toLowerCase()}` : ""}">${esc(name)}</button>
        <span class="sub">${statusBadge(t)}${sub ? `<span class="sub-text" title="${esc(sub)}">${esc(sub)}</span>` : ""}${tags}</span></td>
      <td class="c-rate">${t.status === "done" ? rateButton(t) : ""}</td>
      <td class="c-fmt">${esc(formatCell(t))}</td>
      <td class="c-len num">${esc(fmtDuration(t.duration))}</td>
      <td class="c-menu">${inList ? `<button type="button" class="icon unlist" data-unlist="${t.id}" aria-label="Remove ${esc(name)} from this list" title="Remove from list">${ICON.minus}</button>` : ""}<button type="button" class="icon" data-menu="${t.id}" aria-haspopup="menu" aria-expanded="false" aria-label="Actions for ${esc(name)}">⋯</button></td>
    </tr>`;
  }).join("");

  const s = {};
  for (const t of typed) s[t.status] = (s[t.status] || 0) + 1;
  const parts = [];
  if (inList) {
    const secs = typed.reduce((a, t) => a + (t.duration || 0), 0);
    if (secs) parts.push(`${fmtDuration(secs)} total`);
  }
  if (s.queued || s.downloading) parts.push(`${(s.queued || 0) + (s.downloading || 0)} in queue`);
  if (s.failed) parts.push(`${s.failed} failed`);
  if (s.missing) parts.push(`${s.missing} missing`);
  $("#summary").textContent = parts.join(" · ");
}

function renderChrome() {
  document.querySelectorAll("[data-type]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.type === state.type)));
  document.querySelectorAll("[data-add-kind]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.addKind === state.addKind)));
  $("#quality-wrap").hidden = state.addKind !== "video";
  $("#list").placeholder = KIND[state.addKind].placeholder;

  const k = viewKind();
  const path = k === "f" ? folderPath(viewFolderId()) : [];
  let title, crumbs;
  if (k === ALL) [title, crumbs] = ["All downloads", "Every folder"];
  else if (k === TOP) [title, crumbs] = ["Library", "Not in a folder"];
  else if (k === "f") [title, crumbs] = [path[path.length - 1], ["Library", ...path.slice(0, -1)].join(" / ")];
  else if (k === "pl") [title, crumbs] = [viewPlaylist()?.name || "", "List"];
  else [title, crumbs] = [`#${viewArg()}`, "Tag"];
  $("#view-title").textContent = title;
  $("#view-title").title = title;
  $("#view-path").textContent = crumbs;
  document.title = `${title} · Downloads`;

  // folders open in Finder and take new downloads; lists play; tags only filter
  $("#open-folder").hidden = !isFolderView();
  $("#add-form").hidden = !isFolderView();
  const pl = viewPlaylist();
  $("#play-list").hidden = !pl;
  if (pl) $("#play-list").disabled = !pl.track_ids.some((id) => trackById(id)?.status === "done");
  $("#sort").value = state.sort;
  $("#sort-default").textContent = pl ? "List order" : "Newest first";
  const dir = [state.root, ...path].filter(Boolean).join("/");
  $("#open-folder").title = dir ? `Open ${dir}` : "Open the library folder";
  $("#add-button").textContent = k === "f" ? `Add to “${title}”` : "Add to queue";
}

function render() {
  const k = viewKind();
  if ((k === "f" && !folderById(viewFolderId())) || (k === "pl" && !viewPlaylist()) ||
      (k === "tag" && !state.tracks.some((t) => hasTag(t, viewArg())))) state.view = ALL; // removed meanwhile
  renderChrome();
  renderSidebar();
  renderTracks();
}

// ---------------------------------------------------------------- load

async function load() {
  try {
    const data = await api("GET", "/api/library");
    Object.assign(state, { folders: data.folders, tracks: data.tracks, playlists: data.playlists, busy: data.busy,
                           root: data.root });
    for (const [id, value] of pendingRating) { const t = trackById(id); if (t) t.rating = value; } // not saved yet
    loaded = true;
    if (!dragging) render();
    if ($("#info-dialog").open) renderInfo();
    schedulePoll();
  } catch (e) {
    $("#state").hidden = false;
    $("#state").textContent = `Could not load the library: ${e.message}`;
    $("#tracks").hidden = true;
  }
}

function schedulePoll() {
  clearTimeout(pollTimer);
  pollTimer = state.busy && menu.hidden ? setTimeout(load, POLL_MS) : null;
}

function setView(v) {
  state.view = v;
  frozenOrder = null;
  $("#add-result").textContent = "";
  $("#filter").value = "";
  render();
}

function setType(type) {
  state.type = type;
  frozenOrder = null;
  storageSet("musicdl.type", type);
  if (type !== "all") setAddKind(type, false); // looking at videos: the add form downloads videos too
  render();
}

function setAddKind(kind, rerender = true) {
  state.addKind = kind;
  storageSet("musicdl.addKind", kind);
  if (rerender) renderChrome();
}

document.querySelectorAll("[data-type]").forEach((b) => b.addEventListener("click", () => setType(b.dataset.type)));
document.querySelectorAll("[data-add-kind]").forEach((b) => b.addEventListener("click", () => setAddKind(b.dataset.addKind)));

$(".sidebar").addEventListener("click", (ev) => {
  const viewBtn = ev.target.closest("[data-view]");
  if (viewBtn) setView(viewBtn.dataset.view);
});

// ---------------------------------------------------------------- add list

$("#add-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const text = $("#list").value;
  if (!text.trim()) { $("#list").focus(); return; }
  const btn = $("#add-button");
  btn.disabled = true;
  try {
    const body = { text, kind: state.addKind, folder_id: viewFolderId() };
    if (state.addKind === "video") body.max_height = Number($("#quality").value);
    const r = await api("POST", "/api/tracks", body);
    const bits = [`${r.added} added`];
    if (r.requeued) bits.push(`${r.requeued} retried`);
    if (r.existing) bits.push(`${r.existing} already in library`);
    if (r.invalid) bits.push(`${r.invalid} invalid lines skipped`);
    $("#add-result").textContent = bits.join(", ");
    $("#list").value = "";
    load();
  } catch (e) {
    $("#add-result").textContent = e.message;
  } finally {
    btn.disabled = false;
  }
});

// Cmd/Ctrl+Enter in the list adds it (plain Enter is a new line)
$("#list").addEventListener("keydown", (ev) => {
  if (ev.key === "Enter" && (ev.metaKey || ev.ctrlKey)) { ev.preventDefault(); $("#add-form").requestSubmit(); }
});

$("#filter").addEventListener("input", renderTracks);
$("#sort").addEventListener("change", (ev) => {
  state.sort = ev.target.value === "rating" ? "rating" : "default";
  frozenOrder = null;
  storageSet("musicdl.sort", state.sort);
  renderTracks();
});
$("#quality").addEventListener("change", () => storageSet("musicdl.quality", $("#quality").value));
$("#open-folder").addEventListener("click", () =>
  api("POST", "/api/open-folder", { folder_id: viewFolderId() }).catch((e) => notify(e.message)));
$("#play-list").addEventListener("click", () => { const pl = viewPlaylist(); if (pl) playList(pl); });

// in a list: play on from this item in the shown order; elsewhere just this item
function playFromView(t) {
  const pl = viewPlaylist();
  if (!pl) { playQueue([t.id], 0, ""); return; }
  const ids = visibleTracks().filter((x) => x.status === "done").map((x) => x.id);
  playQueue(ids, Math.max(0, ids.indexOf(t.id)), pl.name);
}

$("#tracks").addEventListener("click", (ev) => {
  const unlistBtn = ev.target.closest("[data-unlist]");
  if (unlistBtn) {
    const pl = viewPlaylist(), t = trackById(Number(unlistBtn.dataset.unlist));
    if (pl && t) removeFromList(pl, t);
    return;
  }
  const playBtn = ev.target.closest("[data-play]");
  const nameBtn = ev.target.closest("[data-name]");
  if (playBtn) {
    const t = trackById(Number(playBtn.dataset.play));
    if (t) playFromView(t);
  } else if (nameBtn) {
    // a title plays the item; one that is not ready shows its info instead
    const t = trackById(Number(nameBtn.dataset.name));
    if (t) { if (t.status === "done") playFromView(t); else openInfo(t); }
  }
});
$("#tracks").addEventListener("dblclick", (ev) => {
  if (ev.target.closest("button")) return;
  const row = ev.target.closest("tr[data-id]");
  const t = row && trackById(Number(row.dataset.id));
  if (t?.status === "done") playFromView(t);
});

// ---------------------------------------------------------------- moves and lists

async function run(promise) {
  try {
    return await promise;
  } catch (e) {
    notify(e.message);
    return null;
  } finally {
    load();
  }
}

const moveTrack = (id, folderId) => run(api("POST", `/api/tracks/${id}/move`, { folder_id: folderId }));
const moveFolder = (id, parentId) => run(api("POST", `/api/folders/${id}/move`, { parent_id: parentId }));

async function addToList(listId, trackIds) {
  const pl = playlistById(listId);
  const r = await run(api("POST", `/api/playlists/${listId}/items`, { track_ids: trackIds }));
  if (r) notify(r.added ? `Added to “${pl?.name}”` : `Already in “${pl?.name}”`);
}

async function saveOrder(pl, ids) {
  pl.track_ids = ids; // show the new order at once; the reload confirms it
  renderTracks();
  await run(api("POST", `/api/playlists/${pl.id}/order`, { track_ids: ids }));
}

// no confirmation: only the shortcut goes, and Undo puts it back in place
async function removeFromList(pl, t) {
  const before = [...pl.track_ids];
  pl.track_ids = before.filter((id) => id !== t.id); // gone from the view at once
  render();
  const ok = await run(api("DELETE", `/api/playlists/${pl.id}/items/${t.id}`));
  if (ok) {
    notify(`Removed “${nameOf(t)}” from “${pl.name}”`, { label: "Undo", run: async () => {
      await run((async () => {
        await api("POST", `/api/playlists/${pl.id}/items`, { track_ids: [t.id] });
        await api("POST", `/api/playlists/${pl.id}/order`, { track_ids: before });
      })());
    } });
  }
}

function moveInList(pl, trackId, delta) {
  const ids = [...pl.track_ids];
  const i = ids.indexOf(trackId), j = Math.max(0, Math.min(ids.length - 1, i + delta));
  if (i < 0 || i === j) return;
  ids.splice(j, 0, ids.splice(i, 1)[0]);
  saveOrder(pl, ids);
}

// ---------------------------------------------------------------- drag and drop

document.addEventListener("dragstart", (ev) => {
  const row = ev.target.closest?.("tr[data-id]");
  const folder = ev.target.closest?.("[data-folder]");
  if (row) dragging = { type: "track", id: Number(row.dataset.id) };
  else if (folder) dragging = { type: "folder", id: Number(folder.dataset.folder) };
  else return;
  ev.dataTransfer.effectAllowed = "copyMove";
  ev.dataTransfer.setData("text/plain", String(dragging.id)); // Firefox needs some data to start a drag
  (row || folder).classList.add("dragging");
  clearTimeout(pollTimer);
});

function clearDropMarks() {
  document.querySelectorAll(".drop-over, .drop-above, .drop-below").forEach((el) =>
    el.classList.remove("drop-over", "drop-above", "drop-below"));
}

document.addEventListener("dragend", () => {
  document.querySelectorAll(".dragging").forEach((el) => el.classList.remove("dragging"));
  clearDropMarks();
  dragging = null;
  render();
  schedulePoll();
});

// sidebar targets: "top" or "f:<id>" move the file; "pl:<id>" adds a shortcut to the list
function canDrop(target) {
  if (!dragging) return false;
  if (target.startsWith("pl:")) {
    const pl = playlistById(Number(target.slice(3)));
    return dragging.type === "track" && !!pl && !pl.track_ids.includes(dragging.id);
  }
  const folderId = target === TOP ? null : Number(target.slice(2));
  if (dragging.type === "folder") {
    return folderId !== dragging.id && !isInside(folderId, dragging.id) && folderById(dragging.id)?.parent_id !== folderId;
  }
  const t = trackById(dragging.id);
  return !!t && (t.folder_id ?? null) !== folderId && t.status !== "downloading";
}

$(".sidebar").addEventListener("dragover", (ev) => {
  const el = ev.target.closest("[data-drop]");
  if (!el || !canDrop(el.dataset.drop)) return;
  ev.preventDefault();
  ev.dataTransfer.dropEffect = el.dataset.drop.startsWith("pl:") ? "copy" : "move";
  document.querySelectorAll(".drop-over").forEach((x) => x !== el && x.classList.remove("drop-over"));
  el.classList.add("drop-over");
});

$(".sidebar").addEventListener("dragleave", (ev) => {
  const el = ev.target.closest("[data-drop]");
  if (el && !el.contains(ev.relatedTarget)) el.classList.remove("drop-over");
});

$(".sidebar").addEventListener("drop", (ev) => {
  const el = ev.target.closest("[data-drop]");
  if (!el || !canDrop(el.dataset.drop)) return;
  ev.preventDefault();
  const target = el.dataset.drop, d = dragging;
  if (target.startsWith("pl:")) addToList(Number(target.slice(3)), [d.id]);
  else if (d.type === "track") moveTrack(d.id, target === TOP ? null : Number(target.slice(2)));
  else moveFolder(d.id, target === TOP ? null : Number(target.slice(2)));
});

// inside a list, rows are dragged into a new order; a line shows where the row will land
function rowDropPlace(ev) {
  const pl = viewPlaylist();
  const row = ev.target.closest("tr[data-id]");
  if (state.sort !== "default") return null; // rating order cannot be edited by hand
  if (!pl || !dragging || dragging.type !== "track" || !row || !pl.track_ids.includes(dragging.id)) return null;
  const overId = Number(row.dataset.id);
  if (overId === dragging.id) return null;
  const r = row.getBoundingClientRect();
  return { pl, row, overId, after: ev.clientY > r.top + r.height / 2 };
}

$("#tracks").addEventListener("dragover", (ev) => {
  const p = rowDropPlace(ev);
  if (!p) return;
  ev.preventDefault();
  ev.dataTransfer.dropEffect = "move";
  clearDropMarks();
  p.row.classList.add(p.after ? "drop-below" : "drop-above");
});

$("#tracks").addEventListener("drop", (ev) => {
  const p = rowDropPlace(ev);
  if (!p) return;
  ev.preventDefault();
  const ids = p.pl.track_ids.filter((id) => id !== dragging.id);
  ids.splice(ids.indexOf(p.overId) + (p.after ? 1 : 0), 0, dragging.id);
  saveOrder(p.pl, ids);
});

// ---------------------------------------------------------------- menus (rows, folders, lists)

const menu = $("#row-menu");
let menuButton = null;

function trackMenuItems(t) {
  const items = [];
  const pl = viewPlaylist();
  if (t.status === "done") items.push(["play", t.kind === "video" ? "Watch" : "Play"]);
  items.push(["info", "Info and tags…"], ["add-list", "Add to list…"]);
  if (t.status === "done" && t.rating) items.push(["rate-down", "Lower rating by 1"], ["rate-clear", "Clear rating"]);
  if (pl && state.sort === "default") {
    const i = pl.track_ids.indexOf(t.id);
    items.push(["hr"]);
    if (i > 0) items.push(["up", "Move up"]);
    if (i < pl.track_ids.length - 1) items.push(["down", "Move down"]);
    items.push(["unlist", "Remove from this list"]);
  } else if (pl) items.push(["hr"], ["unlist", "Remove from this list"]);
  items.push(["hr"]);
  if (t.status === "done") items.push(["rename", "Rename…"]);
  if (t.status !== "downloading") items.push(["move", "Move to folder…"]);
  if (t.status === "done") items.push(["reveal", "Show in Finder"], ["url", "Wrong one? Use a link…"]);
  if (t.status === "failed" || t.status === "missing") items.push(["retry", "Try again"]);
  if (t.status === "failed" || t.status === "duplicate" || t.status === "missing") items.push(["url", "Download from a link…"]);
  if (t.status === "queued" || t.status === "downloading") items.push(["cancel", "Cancel download"]);
  if (t.status !== "downloading" && t.status !== "queued") items.push(["hr"], ["delete", "Delete from library…", "danger"]);
  return items;
}

const FOLDER_MENU = [["f-show", "Open"], ["f-open", "Show in Finder"], ["hr"], ["f-new", "New folder inside…"],
                     ["f-rename", "Rename…"], ["f-move", "Move to…"], ["hr"], ["f-delete", "Delete folder…", "danger"]];
const LIST_MENU = [["p-play", "Play"], ["p-show", "Open"], ["hr"], ["p-rename", "Rename…"], ["hr"],
                   ["p-delete", "Delete list…", "danger"]];

function openMenu(btn, items, target, keyboard) {
  // no separator at the start, at the end or twice in a row
  const clean = items.filter((it, i, a) => !(it[0] === "hr" && (i === 0 || a[i - 1][0] === "hr" || i === a.length - 1)));
  menu.innerHTML = clean.map(([act, label, cls]) =>
    act === "hr" ? "<hr>" : `<button type="button" role="menuitem" data-act="${act}" class="${cls || ""}">${esc(label)}</button>`).join("");
  menu.dataset.target = target;
  menu.hidden = false;
  const r = btn.getBoundingClientRect();
  const mh = menu.offsetHeight, mw = menu.offsetWidth;
  const top = r.bottom + 4 + mh > window.innerHeight ? r.top - 4 - mh : r.bottom + 4;
  menu.style.top = `${Math.max(8, top)}px`;
  menu.style.left = `${Math.max(8, Math.min(r.right - mw, window.innerWidth - mw - 8))}px`;
  btn.setAttribute("aria-expanded", "true");
  menuButton = btn;
  if (keyboard) menu.querySelector("button")?.focus();
  clearTimeout(pollTimer); // a re-render would remove the button the menu belongs to
}

function closeMenu(returnFocus) {
  if (menu.hidden) return;
  menu.hidden = true;
  menuButton?.setAttribute("aria-expanded", "false");
  if (returnFocus) menuButton?.focus();
  menuButton = null;
  schedulePoll();
}

document.addEventListener("click", (ev) => {
  const rowBtn = ev.target.closest("[data-menu]");
  const nodeBtn = ev.target.closest("[data-node-menu]");
  const btn = rowBtn || nodeBtn;
  if (btn) {
    if (menuButton === btn) return closeMenu(false);
    closeMenu(false);
    if (rowBtn) {
      const t = trackById(Number(rowBtn.dataset.menu));
      if (t) openMenu(rowBtn, trackMenuItems(t), `t:${t.id}`, ev.detail === 0);
    } else {
      const target = nodeBtn.dataset.nodeMenu;
      openMenu(nodeBtn, target.startsWith("p:") ? LIST_MENU : FOLDER_MENU, target, ev.detail === 0);
    }
    return;
  }
  if (!menu.hidden && !menu.contains(ev.target)) closeMenu(false);
});

menu.addEventListener("keydown", (ev) => {
  const items = [...menu.querySelectorAll("button")];
  const i = items.indexOf(document.activeElement);
  if (ev.key === "ArrowDown") { ev.preventDefault(); items[(i + 1) % items.length].focus(); }
  else if (ev.key === "ArrowUp") { ev.preventDefault(); items[(i - 1 + items.length) % items.length].focus(); }
  else if (ev.key === "Tab") closeMenu(false);
});
document.addEventListener("keydown", (ev) => { if (ev.key === "Escape" && !menu.hidden) closeMenu(true); });
window.addEventListener("resize", () => closeMenu(false));
window.addEventListener("scroll", () => closeMenu(false), true);

menu.addEventListener("click", async (ev) => {
  const act = ev.target.closest("[data-act]")?.dataset.act;
  if (!act) return;
  const [type, rawId] = menu.dataset.target.split(":");
  const id = Number(rawId);
  closeMenu(false);
  try {
    if (type === "f") return await folderAction(act, folderById(id));
    if (type === "p") return await listAction(act, playlistById(id));
    const t = trackById(id);
    if (!t) return;
    const pl = viewPlaylist();
    if (act === "play") playFromView(t);
    else if (act === "info") openInfo(t);
    else if (act === "rate-down") setRating(t, t.rating - 1);
    else if (act === "rate-clear") setRating(t, 0);
    else if (act === "add-list") addToListDialog(t);
    else if (act === "up") moveInList(pl, t.id, -1);
    else if (act === "down") moveInList(pl, t.id, 1);
    else if (act === "unlist") await removeFromList(pl, t);
    else if (act === "rename") renameTrackDialog(t);
    else if (act === "move") moveDialog(`Move “${nameOf(t)}”`, t.folder_id, null, (fid) => api("POST", `/api/tracks/${t.id}/move`, { folder_id: fid }));
    else if (act === "url") urlDialog(t);
    else if (act === "delete") deleteTrackDialog(t);
    else if (act === "reveal") await api("POST", `/api/tracks/${t.id}/reveal`);
    else if (act === "retry") await run(api("POST", `/api/tracks/${t.id}/retry`, {}));
    else if (act === "cancel") await run(api("POST", `/api/tracks/${t.id}/cancel`));
  } catch (e) {
    notify(e.message);
  }
});

async function folderAction(act, f) {
  if (!f) return;
  if (act === "f-show") setView(`f:${f.id}`);
  else if (act === "f-new") newFolderDialog(f.id);
  else if (act === "f-rename") {
    nameDialog({ title: "Rename folder", label: "Folder name", value: f.name, ok: "Rename" },
      (name) => api("POST", `/api/folders/${f.id}/rename`, { name }));
  } else if (act === "f-move") {
    moveDialog(`Move folder “${f.name}”`, f.parent_id, f.id, (pid) => api("POST", `/api/folders/${f.id}/move`, { parent_id: pid }));
  } else if (act === "f-open") await api("POST", "/api/open-folder", { folder_id: f.id });
  else if (act === "f-delete") deleteFolderDialog(f);
}

async function listAction(act, pl) {
  if (!pl) return;
  if (act === "p-play") playList(pl);
  else if (act === "p-show") setView(`pl:${pl.id}`);
  else if (act === "p-rename") {
    nameDialog({ title: "Rename list", label: "List name", value: pl.name, ok: "Rename" },
      (name) => api("POST", `/api/playlists/${pl.id}/rename`, { name }));
  } else if (act === "p-delete") {
    const n = pl.track_ids.length;
    $("#delete-title").textContent = "Delete list";
    $("#delete-what").textContent = `The list “${pl.name}” will be deleted${n ? ` with its ${n} shortcut${n > 1 ? "s" : ""}` : ""}. ` +
      "The items stay in the library and in their folders.";
    $("#delete-file-row").hidden = true;
    runDialog($("#delete-dialog"), () => api("DELETE", `/api/playlists/${pl.id}`));
  }
}

// ---------------------------------------------------------------- info panel and tags

function fact(label, valueHtml) {
  return valueHtml ? `<dt>${esc(label)}</dt><dd>${valueHtml}</dd>` : "";
}

function renderInfo() {
  const t = trackById(infoId);
  if (!t) { $("#info-dialog").close(); return; }
  const k = KIND[t.kind];
  const name = nameOf(t);
  $("#info-title").textContent = name;
  $("#info-art").innerHTML = artHtml(t, "info-img");
  $("#info-source-title").textContent = t.title && t.title !== name ? t.title : "";
  const where = t.folder_id == null ? "Library" : ["Library", ...folderPath(t.folder_id)].join(" / ");
  const lists = state.playlists.filter((p) => p.track_ids.includes(t.id)).map((p) => p.name);
  const url = safeHttpUrl(t.source_url);
  $("#info-facts").innerHTML = [
    fact("Kind", esc(k.type)),
    fact("Size", esc(fmtSize(t.size))),
    fact("Length", esc(fmtDuration(t.duration))),
    t.kind === "video" ? fact("Resolution", t.height ? esc(`${t.height}p`) : "") : "",
    fact("Status", t.status === "done" ? "" : esc(STATUS_LABEL[t.status] + (t.error ? ` — ${t.error}` : ""))),
    fact("Folder", `<button type="button" class="link" data-goto="${t.folder_id == null ? TOP : `f:${t.folder_id}`}">${esc(where)}</button>`),
    fact("Lists", lists.length ? esc(lists.join(", ")) : ""),
    fact("Where from", url ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(url)}</a>` : ""),
    fact("File", t.filename ? esc(t.filename) : ""),
    fact("Added", esc(fmtDate(t.created_at))),
  ].join("");
  $("#tag-chips").innerHTML = t.tags.map((tag) =>
    `<span class="chip">${esc(tag)}<button type="button" data-untag="${esc(tag)}" aria-label="Remove tag ${esc(tag)}">✕</button></span>`).join("");
  const all = [...new Set(state.tracks.flatMap((x) => x.tags))].filter((x) => !hasTag(t, x)).sort();
  $("#tag-suggestions").innerHTML = all.map((x) => `<option value="${esc(x)}">`).join("");
  $("#info-play").hidden = t.status !== "done";
  $("#info-play").textContent = k.play;
  renderInfoRating(t);
}

function openInfo(t) {
  infoId = t.id;
  $("#tag-error").textContent = "";
  $("#tag-input").value = "";
  renderInfo();
  $("#info-dialog").showModal();
  $("#tag-input").focus();
}

// Each save sends the whole tag list: update at once, send saves one after another.
let tagSaves = Promise.resolve();

function saveTags(tags) {
  const t = trackById(infoId);
  if (!t) return;
  $("#tag-error").textContent = "";
  t.tags = tags;
  renderInfo();
  render();
  tagSaves = tagSaves.then(async () => {
    try {
      const r = await api("PUT", `/api/tracks/${t.id}/tags`, { tags });
      if (t.tags === tags) { t.tags = r.tags; renderInfo(); render(); } // the server's cleaned spelling
    } catch (e) {
      $("#tag-error").textContent = e.message;
      load(); // show what was really saved
    }
  });
}

function addTypedTags() {
  const t = trackById(infoId);
  const typed = $("#tag-input").value.split(",").map((x) => x.trim()).filter(Boolean);
  if (!t || !typed.length) return;
  $("#tag-input").value = "";
  saveTags([...t.tags, ...typed]);
}

$("#tag-input").addEventListener("keydown", (ev) => {
  const t = trackById(infoId);
  if (ev.key === "Enter" || ev.key === ",") {
    ev.preventDefault();
    addTypedTags();
  } else if (ev.key === "Backspace" && !ev.target.value && t?.tags.length) {
    saveTags(t.tags.slice(0, -1));
  }
});
$("#tag-box").addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-untag]");
  const t = trackById(infoId);
  if (b && t) saveTags(t.tags.filter((x) => x !== b.dataset.untag));
  else $("#tag-input").focus();
});
$("#info-facts").addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-goto]");
  if (!b) return;
  $("#info-dialog").close();
  setView(b.dataset.goto);
});
$("#info-rate-down").addEventListener("click", () => { const t = trackById(infoId); if (t) setRating(t, t.rating - 1); });
$("#info-rate-clear").addEventListener("click", () => { const t = trackById(infoId); if (t) setRating(t, 0); });
$("#info-play").addEventListener("click", () => {
  const t = trackById(infoId);
  $("#info-dialog").close();
  if (t) playFromView(t);
});
$("#info-lists").addEventListener("click", () => {
  const t = trackById(infoId);
  if (t) addToListDialog(t);
});
$("#info-dialog").addEventListener("close", () => {
  if ($("#tag-input").value.trim()) addTypedTags(); // a typed but not yet added tag is kept
});

// ---------------------------------------------------------------- player (one item or a whole list)

// the whole list from the top, in the order and type filter it is shown with
function playList(pl) {
  const items = pl.track_ids.map(trackById).filter((t) => t && ofType(t) && t.status === "done");
  if (!items.length) { notify("Nothing to play in this list yet"); return; }
  playQueue(sortTracks(items).map((t) => t.id), 0, pl.name);
}

function playQueue(ids, index, listName) {
  Object.assign(player, { queue: ids, index, listName });
  playCurrent();
}

function queueLabel() {
  return player.queue.length > 1 ? `${player.listName} · ${player.index + 1} of ${player.queue.length}` : "";
}

function stopAudio() {
  const audio = $("#audio");
  audio.pause();
  audio.removeAttribute("src");
  audio.load();
  $("#player").hidden = true;
}

function playCurrent() {
  const t = trackById(player.queue[player.index]);
  if (!t || t.status !== "done") { // removed meanwhile: skip it, or stop when nothing playable is left
    if (player.queue.some((id) => trackById(id)?.status === "done")) step(1); else stopAll();
    return;
  }
  const src = `/api/tracks/${t.id}/media`;
  if (t.kind === "video") {
    stopAudio();
    $("#video-title").textContent = nameOf(t);
    $("#video-queue").textContent = queueLabel();
    $("#video-prev").hidden = $("#video-next").hidden = player.queue.length < 2;
    const v = $("#video");
    v.src = src;
    if (!$("#video-dialog").open) $("#video-dialog").showModal();
    v.play().catch(() => {});
  } else {
    if ($("#video-dialog").open) { videoClosingForNext = true; $("#video-dialog").close(); }
    $("#now-playing").textContent = nameOf(t);
    $("#now-playing").title = nameOf(t);
    $("#np-queue").textContent = queueLabel();
    $("#np-art").innerHTML = artHtml(t, "np-img");
    $("#prev").hidden = $("#next").hidden = player.queue.length < 2;
    $("#player").hidden = false;
    const audio = $("#audio");
    audio.src = src;
    audio.play().catch(() => {});
  }
  renderTracks();
  renderNowPlaying();
}

// "repeat all" wraps at both ends; "previous" on the first item restarts it
function step(delta) {
  const n = player.queue.length;
  const next = player.index + delta;
  if (next >= 0 && next < n) player.index = next;
  else if (player.repeat === "all") player.index = (next + n) % n;
  else if (delta < 0) { restartCurrent(); return; }
  else { stopAll(); return; }
  playCurrent();
}

function restartCurrent() {
  const el = trackById(player.queue[player.index])?.kind === "video" ? $("#video") : $("#audio");
  el.currentTime = 0;
  el.play().catch(() => {});
}

function stopAll() {
  if ($("#np-dialog").open) $("#np-dialog").close();
  stopAudio();
  if ($("#video-dialog").open) $("#video-dialog").close();
  Object.assign(player, { queue: [], index: -1, listName: "" });
  renderTracks();
}

$("#audio").addEventListener("ended", () => step(1));
$("#video").addEventListener("ended", () => step(1));
$("#prev").addEventListener("click", () => step(-1));
$("#next").addEventListener("click", () => step(1));
$("#video-prev").addEventListener("click", () => step(-1));
$("#video-next").addEventListener("click", () => step(1));
$("#close-player").addEventListener("click", stopAll);

$("#video-dialog").addEventListener("close", () => {
  const v = $("#video");
  v.pause();
  v.removeAttribute("src");
  v.load();
  if (videoClosingForNext) { videoClosingForNext = false; return; }
  // closed by the user while a video plays: the list stops there
  if (trackById(player.queue[player.index])?.kind === "video") {
    Object.assign(player, { queue: [], index: -1, listName: "" });
    renderTracks();
  }
});

// ---------------------------------------------------------------- full player with visualizer
// The audio feeds a Web Audio analyser that only reads the signal;
// drawing runs only while the player is open and visible.

const VIZ_MODES = ["bars", "wave", "ring"];
const FFT_SIZE = 2048;
const BAR_COUNT = 64;
const BASS_MAX_HZ = 200;
// A beat is a sudden rise of the low end (spectral flux), not loud bass:
// bass-heavy songs stay loud all the time, so a level threshold never fires.
const BEAT_HISTORY = 60;          // about 1 s of frames at 60 fps
const BEAT_STD_FACTOR = 1.5;      // rise above mean + this many standard deviations
const BEAT_MIN_FLUX = 0.01;
const BEAT_GAP_MS = 280;          // at most ~214 BPM
const BPM_BEATS = 12;
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

const viz = { mode: "bars", ctx: null, analyser: null, freq: null, wave: null, raf: 0, colors: null,
              fluxes: [], prevBass: null, lastBeat: 0, beats: [], pulse: 0 };

function ensureAudioGraph() {
  if (viz.ctx) return;
  const AC = window.AudioContext || window.webkitAudioContext;
  if (!AC) return; // no Web Audio: the player works without the visualizer
  viz.ctx = new AC();
  const source = viz.ctx.createMediaElementSource($("#audio"));
  viz.analyser = viz.ctx.createAnalyser();
  viz.analyser.fftSize = FFT_SIZE;
  viz.analyser.smoothingTimeConstant = 0.6;
  viz.analyser.minDecibels = -90;
  viz.analyser.maxDecibels = -10;  // more headroom, so loud bass does not sit at the top
  source.connect(viz.analyser);
  viz.analyser.connect(viz.ctx.destination);
  viz.freq = new Uint8Array(viz.analyser.frequencyBinCount);
  viz.wave = new Uint8Array(viz.analyser.fftSize);
}

function readColors() {
  const cs = getComputedStyle(document.documentElement);
  viz.colors = { accent: cs.getPropertyValue("--accent").trim(), text: cs.getPropertyValue("--text").trim(),
                 faint: cs.getPropertyValue("--faint").trim() };
}

function openNowPlaying() {
  ensureAudioGraph();
  viz.ctx?.resume();
  readColors();
  renderNowPlaying();
  $("#np-dialog").showModal();
  startViz();
}

function renderNowPlaying() {
  const t = trackById(player.queue[player.index]);
  if (!t) return;
  $("#np-title").textContent = nameOf(t);
  $("#np-meta").textContent = [KIND[t.kind].type, fmtDuration(t.duration), t.tags.join(", ")].filter(Boolean).join(" · ");
  $("#np-list").textContent = player.queue.length > 1 ? `${player.listName} · ${player.index + 1} of ${player.queue.length}` : "Now playing";
  $("#np-cover").innerHTML = artHtml(t, "np-cover-img");
  renderNpRating(t);
  renderNpButtons();
  $("#np-queue-list").innerHTML = player.queue.map((id, i) => {
    const x = trackById(id);
    return x ? `<li><button type="button" data-jump="${i}" class="${i === player.index ? "on" : ""}" ${i === player.index ? 'aria-current="true"' : ""}>
      ${artHtml(x, "q-art")}<span class="q-name">${esc(nameOf(x))}</span><span class="q-len num">${esc(fmtDuration(x.duration))}</span></button></li>` : "";
  }).join("");
  viz.beats = [];
  viz.fluxes = [];
  viz.prevBass = null;
  $("#np-bpm").textContent = "";
}

function renderNpButtons() {
  $("#np-next").disabled = player.index >= player.queue.length - 1 && player.repeat !== "all";
}

function updateToggle() {
  const paused = $("#audio").paused;
  $("#np-toggle").innerHTML = paused ? ICON.play
    : '<svg viewBox="0 0 16 16" aria-hidden="true"><path class="fill" d="M4.5 3h2v10h-2zM9.5 3h2v10h-2z"/></svg>';
  $("#np-toggle").setAttribute("aria-label", paused ? "Play" : "Pause");
}

function updateSeek() {
  const a = $("#audio");
  if (!Number.isFinite(a.duration)) return;
  $("#np-pos").max = String(Math.floor(a.duration));
  if (document.activeElement !== $("#np-pos")) $("#np-pos").value = String(Math.floor(a.currentTime));
  $("#np-cur").textContent = fmtDuration(Math.floor(a.currentTime));
  $("#np-dur").textContent = fmtDuration(Math.floor(a.duration));
}

function startViz() {
  cancelAnimationFrame(viz.raf);
  if ($("#np-dialog").open && !document.hidden) viz.raf = requestAnimationFrame(drawViz);
}

function sizeCanvas(canvas) {
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = Math.round(canvas.clientWidth * dpr), h = Math.round(canvas.clientHeight * dpr);
  if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
  return dpr;
}

// band i of n on a log scale, ~40 Hz to ~16 kHz
function bandLevels(n) {
  const nyquist = viz.ctx.sampleRate / 2, bins = viz.freq.length, out = new Array(n);
  for (let i = 0; i < n; i++) {
    const lo = 40 * Math.pow(400, i / n), hi = 40 * Math.pow(400, (i + 1) / n);
    const a = Math.floor(lo / nyquist * bins), b = Math.max(a + 1, Math.ceil(hi / nyquist * bins));
    let sum = 0;
    for (let j = a; j < b && j < bins; j++) sum += viz.freq[j];
    out[i] = sum / (b - a) / 255;
  }
  return out;
}

function detectBeat(now) {
  const bassBins = Math.max(2, Math.round(BASS_MAX_HZ / (viz.ctx.sampleRate / 2) * viz.freq.length));
  const bass = viz.freq.subarray(1, bassBins + 1);
  let level = 0, flux = 0;
  for (let j = 0; j < bass.length; j++) {
    level += bass[j];
    if (viz.prevBass) flux += Math.max(0, bass[j] - viz.prevBass[j]);
  }
  viz.prevBass = Uint8Array.from(bass);
  level /= bass.length * 255;
  flux /= bass.length * 255;
  const n = viz.fluxes.length || 1;
  const mean = viz.fluxes.reduce((a, b) => a + b, 0) / n;
  const std = Math.sqrt(viz.fluxes.reduce((a, b) => a + (b - mean) ** 2, 0) / n);
  viz.fluxes.push(flux);
  if (viz.fluxes.length > BEAT_HISTORY) viz.fluxes.shift();
  const e = level;
  if (viz.fluxes.length >= BEAT_HISTORY / 2 && flux > BEAT_MIN_FLUX && flux > mean + BEAT_STD_FACTOR * std &&
      now - viz.lastBeat > BEAT_GAP_MS) {
    if (viz.lastBeat && now - viz.lastBeat < 2000) viz.beats.push(now - viz.lastBeat);
    if (viz.beats.length > BPM_BEATS) viz.beats.shift();
    viz.lastBeat = now;
    viz.pulse = 1;
    if (viz.beats.length >= 4) {
      const sorted = [...viz.beats].sort((a, b) => a - b);
      let bpm = 60000 / sorted[Math.floor(sorted.length / 2)];
      while (bpm < 70) bpm *= 2;
      while (bpm > 180) bpm /= 2;
      $("#np-bpm").textContent = `≈ ${Math.round(bpm)} BPM`;
    }
  }
  return e;
}

function drawViz(now) {
  viz.raf = 0;
  const canvas = $("#viz");
  const g = canvas.getContext("2d");
  const dpr = sizeCanvas(canvas);
  const W = canvas.width, H = canvas.height;
  g.clearRect(0, 0, W, H);
  const playing = !$("#audio").paused && viz.analyser;
  if (playing) {
    viz.analyser.getByteFrequencyData(viz.freq);
    viz.analyser.getByteTimeDomainData(viz.wave);
    const bass = detectBeat(now);
    const c = viz.colors;
    if (viz.mode === "bars") {
      const levels = bandLevels(BAR_COUNT);
      const gap = 3 * dpr, bw = (W - gap * (BAR_COUNT - 1)) / BAR_COUNT;
      levels.forEach((v, i) => {
        const h = Math.max(2 * dpr, v * v * H * 0.95);
        g.globalAlpha = 0.25 + 0.75 * v;
        g.fillStyle = c.accent;
        g.fillRect(i * (bw + gap), H - h, bw, h);
      });
    } else if (viz.mode === "wave") {
      g.lineWidth = 2.5 * dpr;
      g.strokeStyle = c.accent;
      g.globalAlpha = 0.9;
      g.beginPath();
      for (let i = 0; i < viz.wave.length; i += 4) {
        const x = i / viz.wave.length * W, y = (viz.wave[i] / 255) * H;
        if (i) g.lineTo(x, y); else g.moveTo(x, y);
      }
      g.stroke();
    } else {
      const levels = bandLevels(BAR_COUNT);
      const cx = W / 2, cy = H / 2, r = Math.min(W, H) * (0.3 + 0.03 * bass);
      g.strokeStyle = c.accent;
      g.lineWidth = Math.max(2, (2 * Math.PI * r) / (BAR_COUNT * 2) * 0.6);
      g.lineCap = "round";
      levels.forEach((v, i) => {
        for (const side of [1, -1]) { // mirrored, so the ring is symmetric
          const ang = -Math.PI / 2 + side * (i + 0.5) / BAR_COUNT * Math.PI;
          const len = 4 * dpr + v * v * Math.min(W, H) * 0.18;
          g.globalAlpha = 0.3 + 0.7 * v;
          g.beginPath();
          g.moveTo(cx + Math.cos(ang) * r, cy + Math.sin(ang) * r);
          g.lineTo(cx + Math.cos(ang) * (r + len), cy + Math.sin(ang) * (r + len));
          g.stroke();
        }
      });
    }
    g.globalAlpha = 1;
  }
  // the cover gives a short kick on each beat (not with reduced motion)
  viz.pulse *= 0.9;
  const scale = reducedMotion.matches ? 1 : 1 + 0.05 * viz.pulse;
  $("#np-cover").style.transform = `scale(${scale.toFixed(3)})`;
  $("#np-cover").classList.toggle("beat", viz.pulse > 0.5);
  if ($("#np-dialog").open && !document.hidden) viz.raf = requestAnimationFrame(drawViz);
}

function setVizMode(mode) {
  viz.mode = VIZ_MODES.includes(mode) ? mode : "bars";
  storageSet("musicdl.viz", viz.mode);
  document.querySelectorAll("[data-viz]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.viz === viz.mode)));
  $("#np-dialog").dataset.mode = viz.mode;
}

$("#open-np").addEventListener("click", openNowPlaying);
document.querySelectorAll("[data-viz]").forEach((b) => b.addEventListener("click", () => setVizMode(b.dataset.viz)));
$("#np-toggle").addEventListener("click", () => {
  const a = $("#audio");
  if (a.paused) { viz.ctx?.resume(); a.play().catch(() => {}); } else a.pause();
});
$("#np-prev").addEventListener("click", () => step(-1));
$("#np-next").addEventListener("click", () => step(1));
$("#np-pos").addEventListener("input", (ev) => { $("#audio").currentTime = Number(ev.target.value); });
$("#np-volume").addEventListener("input", (ev) => {
  $("#audio").volume = Number(ev.target.value);
  storageSet("musicdl.volume", ev.target.value);
});
$("#np-queue-list").addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-jump]");
  if (!b) return;
  player.index = Number(b.dataset.jump);
  playCurrent();
});
$("#np-dialog").addEventListener("keydown", (ev) => {
  if (ev.target.closest("input, button")) return;
  const a = $("#audio");
  if (ev.key === " ") { ev.preventDefault(); $("#np-toggle").click(); }
  else if (ev.key === "ArrowRight") a.currentTime = Math.min(a.duration || 0, a.currentTime + 5);
  else if (ev.key === "ArrowLeft") a.currentTime = Math.max(0, a.currentTime - 5);
});
$("#np-dialog").addEventListener("close", () => cancelAnimationFrame(viz.raf));
document.addEventListener("visibilitychange", startViz);
for (const evName of ["play", "pause"]) $("#audio").addEventListener(evName, () => { updateToggle(); startViz(); });
$("#audio").addEventListener("timeupdate", updateSeek);
$("#audio").addEventListener("loadedmetadata", updateSeek);
// the native controls in the bottom bar resume a suspended context too
$("#audio").addEventListener("play", () => viz.ctx?.resume());

// ---------------------------------------------------------------- dialogs

function runDialog(dialog, onOk) {
  const form = dialog.querySelector("form");
  const errorEl = dialog.querySelector(".error");
  if (errorEl) errorEl.textContent = "";
  // Enter submits with the OK button; Cancel is type="button" so it never submits
  const okButton = form.querySelector('button[value="ok"]');
  form.onsubmit = async (ev) => {
    ev.preventDefault();
    okButton.disabled = true;
    try {
      await onOk();
      dialog.close();
      load();
    } catch (e) {
      if (errorEl) errorEl.textContent = e.message; else notify(e.message);
    } finally {
      okButton.disabled = false;
    }
  };
  dialog.showModal();
}

document.querySelectorAll("dialog [data-close]").forEach((b) =>
  b.addEventListener("click", () => b.closest("dialog").close()));

function nameDialog({ title, label, value, ok, suffix = "" }, onOk) {
  $("#name-title").textContent = title;
  $("#name-label").textContent = label;
  $("#name-ok").textContent = ok;
  $("#name-suffix").textContent = suffix;
  const input = $("#name-input");
  input.value = value;
  runDialog($("#name-dialog"), () => onOk(input.value));
  input.select();
}

function newFolderDialog(parentId) {
  const where = parentId == null ? "" : ` in “${folderById(parentId)?.name}”`;
  // the view stays, so several folders can be made in a row
  nameDialog({ title: `New folder${where}`, label: "Folder name", value: "", ok: "Create" },
    (name) => api("POST", "/api/folders", { name, parent_id: parentId }));
}

$("#new-folder").addEventListener("click", () => newFolderDialog(viewFolderId()));

function newListDialog(trackIds = []) {
  nameDialog({ title: "New list", label: "List name", value: "", ok: "Create" }, async (name) => {
    const pl = await api("POST", "/api/playlists", { name });
    if (trackIds.length) await api("POST", `/api/playlists/${pl.id}/items`, { track_ids: trackIds });
  });
}

$("#new-list").addEventListener("click", () => newListDialog());

function addToListDialog(t) {
  const free = state.playlists.filter((p) => !p.track_ids.includes(t.id));
  if (!free.length) { newListDialog([t.id]); return; }
  const sel = $("#move-select");
  sel.innerHTML = free.map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join("") +
    `<option value="new">New list…</option>`;
  $("#move-title").textContent = `Add “${nameOf(t)}” to a list`;
  $("#move-label").textContent = "List";
  $("#move-ok").textContent = "Add";
  runDialog($("#move-dialog"), async () => {
    if (sel.value === "new") { setTimeout(() => newListDialog([t.id])); return; }
    await api("POST", `/api/playlists/${sel.value}/items`, { track_ids: [t.id] });
  });
}

function renameTrackDialog(t) {
  nameDialog({ title: "Rename", label: "File name", value: nameOf(t), ok: "Rename", suffix: KIND[t.kind].ext },
    (name) => api("POST", `/api/tracks/${t.id}/rename`, { name }));
}

function moveDialog(title, currentParent, movingFolderId, onMove) {
  const sel = $("#move-select");
  const opts = [`<option value="${TOP}">Library (top level)</option>`];
  const walk = (parentId, depth) => childrenOf(parentId).forEach((f) => {
    if (movingFolderId != null && (f.id === movingFolderId)) return; // not into itself or below it
    opts.push(`<option value="${f.id}">${" ".repeat(depth)}${esc(f.name)}</option>`);
    walk(f.id, depth + 1);
  });
  walk(null, 1);
  sel.innerHTML = opts.join("");
  sel.value = currentParent == null ? TOP : String(currentParent);
  $("#move-title").textContent = title;
  $("#move-label").textContent = "Folder";
  $("#move-ok").textContent = "Move";
  runDialog($("#move-dialog"), () => onMove(sel.value === TOP ? null : Number(sel.value)));
}

function urlDialog(t) {
  const input = $("#url-input");
  input.value = "";
  $("#url-query").textContent = t.status === "done"
    ? `Replaces “${nameOf(t)}”. The current file goes to the Trash.`
    : `For: ${t.query}`;
  runDialog($("#url-dialog"), () => api("POST", `/api/tracks/${t.id}/retry`, { url: input.value }));
}

function deleteTrackDialog(t) {
  const hasFile = t.status === "done";
  const lists = state.playlists.filter((p) => p.track_ids.includes(t.id)).length;
  $("#delete-title").textContent = `Delete ${KIND[t.kind].noun}`;
  $("#delete-what").textContent = (hasFile
    ? `“${t.filename}” will be removed from the library.`
    : `“${t.query}” will be removed from the queue.`) +
    (lists ? ` It is also taken out of ${lists} list${lists > 1 ? "s" : ""}.` : "");
  $("#delete-file-row").hidden = !hasFile;
  $("#delete-file").checked = true;
  runDialog($("#delete-dialog"), async () => {
    const withFile = hasFile && $("#delete-file").checked;
    await api("DELETE", `/api/tracks/${t.id}${withFile ? "?file=true" : ""}`);
    if (player.queue.includes(t.id)) stopAll();
  });
}

function deleteFolderDialog(f) {
  const n = state.tracks.filter((t) => t.folder_id === f.id).length;
  const subs = childrenOf(f.id).length;
  const parent = f.parent_id == null ? "the Library" : `“${folderById(f.parent_id)?.name}”`;
  const contents = [n && `${n} item${n > 1 ? "s" : ""}`, subs && `${subs} sub-folder${subs > 1 ? "s" : ""}`].filter(Boolean);
  $("#delete-title").textContent = "Delete folder";
  $("#delete-what").textContent = contents.length
    ? `“${f.name}” will be deleted. Its ${contents.join(" and ")} move to ${parent}; no file is deleted.`
    : `The empty folder “${f.name}” will be deleted.`;
  $("#delete-file-row").hidden = true;
  runDialog($("#delete-dialog"), async () => {
    await api("DELETE", `/api/folders/${f.id}`);
    if (state.view === `f:${f.id}`) state.view = f.parent_id == null ? TOP : `f:${f.parent_id}`;
  });
}

// ---------------------------------------------------------------- start

const savedType = storageGet("musicdl.type");
if (["all", "audio", "video"].includes(savedType)) state.type = savedType;
const savedAddKind = storageGet("musicdl.addKind");
if (savedAddKind === "audio" || savedAddKind === "video") state.addKind = savedAddKind;
setVizMode(storageGet("musicdl.viz"));
if (REPEAT_MODES.includes(storageGet("musicdl.repeat"))) player.repeat = storageGet("musicdl.repeat");
renderRepeat();
if (["default", "rating"].includes(storageGet("musicdl.sort"))) state.sort = storageGet("musicdl.sort");
const savedVolume = Number(storageGet("musicdl.volume"));
if (storageGet("musicdl.volume") != null && savedVolume >= 0 && savedVolume <= 1) {
  $("#audio").volume = savedVolume;
  $("#np-volume").value = String(savedVolume);
}
updateToggle();
const savedQuality = storageGet("musicdl.quality");
if ([...$("#quality").options].some((o) => o.value === savedQuality)) $("#quality").value = savedQuality;
render();
load();
