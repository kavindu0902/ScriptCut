"use strict";
const $ = (id) => document.getElementById(id);
const KEY = new URLSearchParams(location.search).get("key") || "";

let pack = null;
let peaks = [];
let jobTimer = 0;
let seeking = false;

async function call(path, { body, ...q } = {}) {
  const url = `/api/${path}?` + new URLSearchParams({ ...q, key: KEY });
  const post = body !== undefined;
  let r;
  try {
    r = await fetch(url, {
      method: post ? "POST" : "GET",
      headers: { "X-Key": KEY, ...(post ? { "Content-Type": "application/json" } : {}) },
      body: post ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new Error("ScriptCut has stopped. Close this window and open it again.");
  }
  const type = r.headers.get("Content-Type") || "";
  if (!r.ok) {
    let message = "Request failed.";
    try { message = (await r.json()).error || message; } catch { /* ignore */ }
    throw new Error(message);
  }
  if (type.includes("application/json")) return r.json();
  return r.blob();
}

function toast(message) {
  $("toast").textContent = message;
  $("toast").hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { $("toast").hidden = true; }, 6000);
}

function guard(fn) {
  return async (...args) => {
    try { return await fn(...args); }
    catch (e) { toast(e.message || String(e)); }
  };
}

function mediaEl() {
  return pack && pack.project.hasVideo ? $("player") : $("audio");
}

function fmt(sec) {
  if (!isFinite(sec) || sec < 0) sec = 0;
  const m = Math.floor(sec / 60);
  const s = sec - m * 60;
  return m + ":" + s.toFixed(2).padStart(5, "0");
}

function applyPack(next) {
  pack = next;
  $("drop").hidden = true;
  $("studio").hidden = false;
  $("projectName").textContent = pack.project.name;
  $("transcribeBtn").disabled = false;
  $("exportBtn").disabled = false;
  $("undoBtn").disabled = !pack.canUndo;
  $("redoBtn").disabled = !pack.canRedo;
  $("relinkBanner").hidden = !pack.missingSource;
  document.body.classList.toggle("missing-source", !!pack.missingSource);
  if (pack.missingSource) toast("The source file is missing. Relink it to continue.");
  fillSettings();
  drawTranscript();
  drawRetakes();
  drawStats();
  const player = $("player");
  const audio = $("audio");
  const src = pack.mediaUrl;
  if (pack.project.hasVideo) {
    player.hidden = false;
    $("audioOnly").hidden = true;
    audio.removeAttribute("src");
    if (player.getAttribute("src") !== src) player.src = src;
  } else {
    player.hidden = true;
    player.removeAttribute("src");
    $("audioOnly").hidden = false;
    if (audio.getAttribute("src") !== src) audio.src = src;
  }
  loadPeaks();
}

function fillSettings() {
  const p = pack.project;
  $("modelSel").value = p.model;
  $("fpsSel").value = p.fps;
  $("preMs").value = p.padding.preMs;
  $("postMs").value = p.padding.postMs;
  $("minSilence").value = p.minSilenceSec;
  $("minGap").value = p.minGapToCutSec;
  $("retakeThr").value = p.retakeThreshold;
  $("detectFillers").checked = !!p.detectFillers;
  $("fillerList").value = (p.fillers || []).join(", ");
}

function drawStats() {
  const s = pack.stats || {};
  const kept = s.keptDuration || 0;
  const orig = s.original || 0;
  const pct = orig > 0 ? (s.cutPercent || 0).toFixed(0) : "0";
  $("statsLabel").textContent = `${fmt(kept)} kept · ${pct}% cut`;
}

function drawTranscript() {
  const box = $("transcript");
  const nodes = [];
  for (const token of pack.project.tokens || []) {
    const el = document.createElement(token.kind === "gap" ? "span" : "span");
    el.className = `token ${token.kind === "gap" ? "gap" : "word"} ${token.status}`;
    if (token.retakeGroupId) el.classList.add("retake");
    el.dataset.id = token.id;
    el.dataset.start = token.start;
    el.dataset.end = token.end;
    if (token.kind === "gap") {
      el.textContent = `${token.duration.toFixed(2)}s pause`;
    } else {
      el.textContent = token.text + " ";
      if (token.reason === "retake") {
        const badge = document.createElement("span");
        badge.className = "badge";
        badge.textContent = "retake";
        el.appendChild(badge);
      }
    }
    el.onclick = guard(async (ev) => {
      ev.preventDefault();
      seek(token.start);
      if (ev.shiftKey || ev.detail === 2) {
        applyPack(await call("toggle", { id: pack.id, body: { tokenId: token.id } }));
      }
    });
    el.oncontextmenu = guard(async (ev) => {
      ev.preventDefault();
      applyPack(await call("toggle", { id: pack.id, body: { tokenId: token.id } }));
    });
    nodes.push(el);
  }
  if (!nodes.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = pack.project.tokens ? "No transcript yet. Press Transcribe." : "Open a file to begin.";
    box.replaceChildren(empty);
  } else {
    const hint = document.createElement("p");
    hint.className = "muted";
    hint.textContent = "Click to seek. Double-click or right-click to keep/cut.";
    box.replaceChildren(hint, ...nodes);
  }
}

function drawRetakes() {
  const groups = {};
  for (const token of pack.project.tokens || []) {
    if (token.retakeGroupId) {
      groups[token.retakeGroupId] = groups[token.retakeGroupId] || [];
      groups[token.retakeGroupId].push(token);
    }
  }
  const ids = Object.keys(groups);
  $("retakeBar").hidden = !ids.length;
  $("retakeBar").replaceChildren(...ids.map((gid) => {
    const wrap = document.createElement("span");
    wrap.append(
      Object.assign(document.createElement("button"), {
        textContent: "Keep take",
        onclick: guard(async () => applyPack(await call("keep-take", { id: pack.id, body: { groupId: gid } }))),
      }),
      Object.assign(document.createElement("button"), {
        textContent: "Cut earlier take",
        onclick: guard(async () => applyPack(await call("cut-take", { id: pack.id, body: { groupId: gid } }))),
      }),
    );
    return wrap;
  }));
}

function seek(time) {
  const el = mediaEl();
  if (!el) return;
  const t = Math.max(0, time || 0);
  el.currentTime = t;
  highlightAt(t);
}

function tokenAt(time) {
  let current = null;
  for (const token of (pack && pack.project.tokens) || []) {
    if ((Number(token.start) || 0) <= time + 1e-4) current = token;
    else break;
  }
  return current;
}

function highlightAt(time) {
  const current = tokenAt(time);
  document.querySelectorAll(".token.active").forEach((n) => n.classList.remove("active"));
  if (!current) return;
  const node = document.querySelector(`.token[data-id="${CSS.escape(current.id)}"]`);
  if (node) node.classList.add("active");
}

function keptAt(time) {
  for (const seg of pack.keptSegments || []) {
    if (time >= seg.start && time < seg.end) return seg;
  }
  return null;
}

function nextKeep(time) {
  for (const seg of pack.keptSegments || []) {
    if (seg.start > time) return seg.start;
    if (time >= seg.start && time < seg.end) return time;
  }
  return null;
}

async function loadPeaks() {
  try {
    const data = await call("peaks", { id: pack.id, buckets: 900 });
    peaks = data.peaks || [];
    if (data.tokensChanged && pack) {
      applyPack(await call("project", { id: pack.id }));
      return;
    }
    drawWave();
  } catch (e) {
    peaks = [];
    drawWave();
  }
}

function drawWave() {
  const canvas = $("wave");
  const dpr = window.devicePixelRatio || 1;
  const width = canvas.clientWidth || 600;
  canvas.width = Math.floor(width * dpr);
  canvas.height = Math.floor(88 * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = "#0a0a0c";
  ctx.fillRect(0, 0, width, 88);
  const duration = (pack && pack.project.duration) || 0;
  const mid = 44;
  const buckets = peaks.length / 2;
  for (let i = 0; i < buckets; i++) {
    const t0 = duration ? (i / buckets) * duration : 0;
    const keep = keptAt(t0 + 0.0001);
    ctx.strokeStyle = keep ? "rgba(244,244,245,0.95)" : "rgba(161,161,170,0.85)";
    const mn = peaks[i * 2] || 0;
    const mx = peaks[i * 2 + 1] || 0;
    const x = (i / Math.max(1, buckets)) * width;
    ctx.beginPath();
    ctx.moveTo(x, mid + mn * 36);
    ctx.lineTo(x, mid - mx * 36);
    ctx.stroke();
  }
  const el = mediaEl();
  const now = el ? el.currentTime || 0 : 0;
  if (duration > 0) {
    const x = (now / duration) * width;
    ctx.strokeStyle = "#fff";
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, 88);
    ctx.stroke();
  }
}

function tick() {
  try {
    if (pack) {
      const el = mediaEl();
      if (el) {
        const duration = pack.project.duration || el.duration || 0;
        $("timeLabel").textContent = `${fmt(el.currentTime || 0)} / ${fmt(duration)}`;
        if ($("skipCut").checked && !el.paused && (pack.keptSegments || []).length) {
          const hit = keptAt(el.currentTime);
          if (!hit) {
            const nxt = nextKeep(el.currentTime);
            if (nxt == null) el.pause();
            else if (!seeking) el.currentTime = nxt;
          }
        }
        highlightAt(el.currentTime || 0);
        drawWave();
      }
    }
  } finally {
    requestAnimationFrame(tick);
  }
}

async function pollJob() {
  const job = await call("job");
  if (job.state === "running") {
    $("jobBar").hidden = false;
    $("jobProgress").value = job.progress || 0;
    $("jobText").textContent = job.message || "Working";
    jobTimer = setTimeout(guard(pollJob), 400);
    return;
  }
  $("jobBar").hidden = true;
  $("jobProgress").value = job.progress || 0;
  $("jobText").textContent = job.message || "";
  if (job.state === "failed" || job.state === "stopped") toast(job.message || "Something went wrong.");
  if (job.state === "done" && pack) {
    applyPack(await call("project", { id: pack.id }));
    if (job.files && job.files.length) {
      toast("Exported " + job.files.length + " file(s).");
      await call("open", { body: { folder: job.folder, path: job.files[0] } });
    }
  }
}

async function openPath(path) {
  applyPack(await call("open-path", { body: { path } }));
}

$("openBtn").onclick = $("openHero").onclick = guard(async () => {
  const next = await call("pick", { body: {} });
  if (!next.cancelled) applyPack(next);
});
$("transcribeBtn").onclick = guard(async () => {
  await call("transcribe", { id: pack.id, body: {} });
  pollJob();
});
$("undoBtn").onclick = guard(async () => applyPack(await call("undo", { id: pack.id, body: {} })));
$("redoBtn").onclick = guard(async () => applyPack(await call("redo", { id: pack.id, body: {} })));
$("fillersBtn").onclick = guard(async () => applyPack(await call("fillers", { id: pack.id, body: {} })));
$("retakesBtn").onclick = guard(async () => applyPack(await call("retakes", { id: pack.id, body: {} })));
$("playBtn").onclick = () => {
  const el = mediaEl();
  if (!el) return;
  if (el.paused) el.play();
  else el.pause();
  $("playBtn").textContent = el.paused ? "Play" : "Pause";
};
$("stopBtn").onclick = guard(async () => { await call("stop", { body: {} }); });
$("relinkBtn").onclick = guard(async () => {
  const next = await call("relink", { id: pack.id, body: {} });
  if (!next.cancelled) applyPack(next);
});
$("applySettings").onclick = guard(async () => {
  applyPack(await call("settings-edit", {
    id: pack.id,
    body: {
      model: $("modelSel").value,
      fps: $("fpsSel").value,
      padding: { preMs: Number($("preMs").value), postMs: Number($("postMs").value) },
      minSilenceSec: Number($("minSilence").value),
      minGapToCutSec: Number($("minGap").value),
      retakeThreshold: Number($("retakeThr").value),
      detectFillers: $("detectFillers").checked,
      fillers: $("fillerList").value,
      recomputeFillers: true,
      recomputeRetakes: true,
    },
  }));
});
$("exportBtn").onclick = guard(async () => {
  const kinds = [...document.querySelectorAll(".kind:checked")].map((el) => el.value);
  if (!kinds.length) throw new Error("Choose at least one export type.");
  await call("export", { id: pack.id, body: { kinds } });
  pollJob();
});
$("wave").onclick = (ev) => {
  if (!pack) return;
  const rect = $("wave").getBoundingClientRect();
  const ratio = (ev.clientX - rect.left) / rect.width;
  seek(ratio * (pack.project.duration || 0));
};

const drop = $("drop");
["dragenter", "dragover"].forEach((name) => {
  window.addEventListener(name, (ev) => { ev.preventDefault(); drop.classList.add("over"); });
});
window.addEventListener("dragleave", () => drop.classList.remove("over"));
window.addEventListener("drop", guard(async (ev) => {
  ev.preventDefault();
  drop.classList.remove("over");
  const file = ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files[0];
  const dropped = await call("dropped");
  if (dropped.path) return openPath(dropped.path);
  if (file && file.path) return openPath(file.path);
  toast("Use Open file so ScriptCut can read the original path. Multi-GB clips are not copied over HTTP.");
}));
window.addEventListener("scriptcut-drop", guard(async (ev) => {
  if (ev.detail && ev.detail.path) await openPath(ev.detail.path);
}));

window.addEventListener("keydown", guard(async (ev) => {
  if (ev.target && /input|textarea|select/i.test(ev.target.tagName)) return;
  if (ev.code === "Space") {
    ev.preventDefault();
    $("playBtn").click();
  } else if (ev.ctrlKey && ev.key.toLowerCase() === "z") {
    ev.preventDefault();
    $("undoBtn").click();
  } else if (ev.ctrlKey && (ev.key.toLowerCase() === "y" || (ev.shiftKey && ev.key.toLowerCase() === "z"))) {
    ev.preventDefault();
    $("redoBtn").click();
  } else if (ev.key === "ArrowRight") {
    const el = mediaEl();
    if (el) el.currentTime += 1;
  } else if (ev.key === "ArrowLeft") {
    const el = mediaEl();
    if (el) el.currentTime = Math.max(0, el.currentTime - 1);
  }
}));

window.addEventListener("beforeunload", () => {
  navigator.sendBeacon(`/api/bye?key=${encodeURIComponent(KEY)}`, "{}");
});

guard(async () => {
  const state = await call("state");
  $("saveHint").textContent = state.settings.saveTo
    ? "Exports go to " + state.settings.saveTo
    : "Exports go to each project's folder in " + state.home;
  const recent = $("recent");
  recent.replaceChildren(...(state.projects || []).slice(0, 8).map((item) => {
    const li = document.createElement("li");
    const btn = document.createElement("button");
    btn.textContent = item.name;
    btn.onclick = guard(async () => applyPack(await call("project", { id: item.id })));
    li.appendChild(btn);
    return li;
  }));
  requestAnimationFrame(tick);
})();
