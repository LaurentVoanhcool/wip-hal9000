/* HAL 9000 R1 — logique frontend. */
"use strict";

const $ = (id) => document.getElementById(id);
const player = $("audio-player");

/* ============================ NAISSANCE / RÉVEIL ============================ */

async function bootSequence() {
  $("screen-birth").classList.remove("d-none");
  $("screen-app").classList.add("d-none");

  const cfg = await (await fetch("/api/birth/config")).json();
  const justInstalled = localStorage.getItem("hal_installed") !== "1";

  if (justInstalled) {
    await showBirthForm();
  } else if (cfg.wakeup_enabled) {
    await playSequence("wakeup");
  }
  enterApp();
}

async function showBirthForm() {
  const { questions } = await (await fetch("/api/birth/questions")).json();
  const wrap = $("birth-form-fields");
  wrap.innerHTML = questions.map((q, i) => `
    <div class="mb-2">
      <label class="form-label small fw-semibold">${i + 1}. ${q}</label>
      <input class="form-control" data-q="${q}">
    </div>`).join("");
  $("birth-form-wrap").classList.remove("d-none");
  $("birth-submit").onclick = async () => {
    const form = {};
    wrap.querySelectorAll("input").forEach((inp) => {
      if (inp.value.trim()) form[inp.dataset.q] = inp.value.trim();
    });
    $("birth-form-wrap").classList.add("d-none");
    await fetch("/api/birth/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(form),
    });
    localStorage.setItem("hal_installed", "1");
    await playSequence("birth");
  };
}

async function playSequence(kind) {
  $("birth-play").classList.remove("d-none");
  const url = kind === "birth" ? "/api/birth/segments" : "/api/wakeup/segments";
  await fetch(kind === "wakeup" ? "/api/wakeup/start" : "/api/birth/start-noop",
              { method: "POST" }).catch(() => {});
  let since = -1;
  const t0 = Date.now();
  const timeout = kind === "birth" ? 240000 : 90000;
  while (Date.now() - t0 < timeout) {
    const data = await (await fetch(`${url}?since=${since}`)).json();
    for (const seg of data.segments) {
      since = Math.max(since, seg.seq);
      $("birth-subtitle").textContent = seg.text;
      if (seg.audio_url) {
        await playUrl(seg.audio_url).catch(() => sleep(2500));
      } else {
        await sleep(2600);
      }
    }
    if (data.done && !data.segments.length && since >= 0) break;
    if (data.done && since < 0) break;
    await sleep(1500);
  }
  $("birth-play").classList.add("d-none");
}

function playUrl(url) {
  return new Promise((resolve, reject) => {
    player.src = url;
    player.onended = resolve;
    player.onerror = reject;
    player.play().catch(reject);
  });
}

function enterApp() {
  $("screen-birth").classList.add("d-none");
  $("screen-app").classList.remove("d-none");
  refreshHealth();
  loadDeco();
  loadGallery();
}

/* ============================ CHAT ============================ */

function addMsg(role, text) {
  const div = document.createElement("div");
  div.className = `msg ${role === "user" ? "user" : "assistant"}`;
  const when = new Date().toLocaleTimeString("fr-FR",
    { hour: "2-digit", minute: "2-digit" });
  div.innerHTML = `<div class="bubble"></div><div class="when">${when}</div>`;
  div.querySelector(".bubble").textContent = text;
  $("chat-box").appendChild(div);
  $("chat-box").scrollTop = $("chat-box").scrollHeight;
}

async function sendText() {
  const text = $("chat-input").value.trim();
  if (!text) return;
  $("chat-input").value = "";
  addMsg("user", text);
  const reply = await (await fetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  })).json();
  addMsg("assistant", reply.reply || "…");
  loadDeco();
}

async function sendFile(file) {
  $("file-status").textContent = `Lecture de ${file.name}…`;
  const fd = new FormData();
  fd.append("file", file);
  const r = await fetch("/api/chat/file", { method: "POST", body: fd });
  const data = await r.json();
  $("file-status").textContent = `${file.name} (${data.kind}) traité.`;
  addMsg("assistant", data.reply || "…");
  loadDeco();
}

async function sendVoice() {
  const rec = new MediaRecorder(await navigator.mediaDevices.getUserMedia(
    { audio: true }));
  const chunks = [];
  rec.ondataavailable = (e) => chunks.push(e.data);
  rec.start();
  $("btn-mic").classList.add("btn-danger");
  rec.onstop = async () => {
    $("btn-mic").classList.remove("btn-danger");
    const fd = new FormData();
    fd.append("audio", new Blob(chunks, { type: "audio/webm" }));
    const r = await fetch("/api/chat/voice", { method: "POST", body: fd });
    const data = await r.json();
    if (data.transcript) {
      addMsg("user", `🎙 ${data.transcript}`);
      addMsg("assistant", data.reply || "…");
      loadDeco();
    }
  };
  setTimeout(() => rec.stop(), 6000);
}

/* ============================ AUDIO SUR DEMANDE + RADIO D'ATTENTE ============================ */

async function generateAudio(text) {
  $("audio-loader").classList.remove("d-none");
  const { job_id } = await (await fetch("/api/audio/generate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  })).json();

  const waiter = (async () => {
    let done = false;
    while (!done) {
      const seg = await (await fetch(`/api/audio/wait/${job_id}/next`)).json();
      if (seg.done) { done = true; break; }
      if (seg.audio_url) {
        $("waiting-now").textContent = `${seg.speaker} : ${seg.text}`;
        await playUrl(seg.audio_url).catch(() => sleep(2500));
      } else {
        await sleep(1500);
      }
    }
  })();

  const poll = (async () => {
    while (true) {
      const job = await (await fetch(`/api/audio/job/${job_id}`)).json();
      if (job.status === "done") return job.url;
      if (job.status === "failed") return null;
      await sleep(2000);
    }
  })();

  const url = await poll;
  $("audio-loader").classList.add("d-none");
  if (url) { await playUrl(url).catch(() => {}); }
  await waiter;
}

/* ============================ RADIO ============================ */

async function radioNext() {
  const ep = await (await fetch("/api/radio/next")).json();
  if (ep.audio_url) {
    $("radio-now").textContent = ep.title;
    await playUrl(ep.audio_url).catch(() => {});
  } else {
    $("radio-now").textContent = "Aucun épisode prêt — la radio se prépare…";
  }
}

async function loadPlaylist() {
  const { episodes } = await (await fetch("/api/radio/playlist")).json();
  $("radio-playlist").innerHTML = episodes.map((e) => `
    <li class="list-group-item d-flex justify-content-between align-items-center">
      <div><strong>${e.title}</strong>
        <div class="small">${e.category} · joué ${e.played_count}×</div></div>
      ${e.audio_url
        ? `<button class="btn btn-sm btn-outline-dark"
             onclick="playUrl('${e.audio_url}')">▶</button>` : ""}
    </li>`).join("");
  const stats = await (await fetch("/api/radio/stats")).json();
  $("radio-stats").textContent =
    `${stats.total} épisodes (${JSON.stringify(stats.by_status)})`;
}

async function loadRadioConfig() {
  const cfg = await (await fetch("/api/radio/config")).json();
  $("radio-topics").value = cfg.manual_topics || "";
}

/* ============================ MÉMOIRE ============================ */

async function loadDrawers() {
  const { drawers } = await (await fetch("/api/memory/drawers")).json();
  $("drawer-list").innerHTML = drawers.map((d) => `
    <li class="list-group-item list-group-item-action" data-drawer="${d.drawer}">
      ${d.drawer} <span class="badge bg-dark float-end">${d.n}</span>
    </li>`).join("") || "<li class='list-group-item'>Mémoire vide.</li>";
  $("drawer-list").querySelectorAll("[data-drawer]").forEach((li) => {
    li.onclick = () => showDrawer(li.dataset.drawer);
  });
}

async function showDrawer(drawer) {
  $("drawer-title").textContent = `Tiroir : ${drawer}`;
  const { items } = await (await fetch(`/api/memory?drawer=${drawer}`)).json();
  $("drawer-items").innerHTML = items.map((it) => `
    <li class="list-group-item">
      ${it.topic ? `<strong>${it.topic}</strong> — ` : ""}${it.content}
      <div class="small">${it.source} · poids ${it.weight}</div>
    </li>`).join("") || "<li class='list-group-item'>Tiroir vide.</li>";
}

async function runMaster() {
  $("master-proposals").textContent = "L'IA maîtresse réfléchit…";
  await fetch("/api/memory/master", { method: "POST" });
  const data = await (await fetch("/api/memory/proposals")).json();
  $("master-proposals").innerHTML =
    data.proposals.slice(-5).map((p) =>
      `<div>💡 <strong>${p.title}</strong> — ${p.why || ""}</div>`).join("") +
    data.questions.slice(-3).map((q) =>
      `<div class="text-muted">❓ ${q}</div>`).join("");
  loadDrawers();
}

/* ============================ IMAGES / GALERIE ============================ */

async function loadDeco() {
  const { images } = await (await fetch("/api/gallery")).json();
  $("chat-images").innerHTML = images.slice(0, 8).map((i) =>
    `<img src="${i.url}" title="${i.prompt.replace(/"/g, "&quot;")}">`).join("");
}

async function loadGallery() {
  const { images } = await (await fetch("/api/gallery")).json();
  $("gallery-grid").innerHTML = images.map((i) =>
    `<img src="${i.url}" title="${i.prompt.replace(/"/g, "&quot;")}">`).join("");
}

/* ============================ RECHERCHE ============================ */

async function doSearch() {
  const q = $("search-input").value.trim();
  if (!q) return;
  const { results } = await (await fetch(`/api/search?q=${encodeURIComponent(q)}`)).json();
  $("search-results").innerHTML = results.map((r) => `
    <li class="list-group-item">
      <span class="badge bg-dark">${r.kind}</span> ${r.title || ""}
      <div class="small">${String(r.body).slice(0, 300)}</div>
    </li>`).join("") || "<li class='list-group-item'>Aucun résultat.</li>";
}

/* ============================ ADMIN ============================ */

async function loadKeys() {
  const data = await (await fetch("/api/keys/status")).json();
  $("keys-table").querySelector("tbody").innerHTML = data.keys.map((k) => `
    <tr><td><code>${k.key}</code></td><td>${k.uses}</td>
    <td>${k.free_in}s</td><td>${k.fails}</td>
    <td>${k.blocked
      ? '<span class="badge bg-danger">backoff</span>'
      : '<span class="badge bg-success">prête</span>'}</td></tr>`).join("")
    || "<tr><td colspan='5'>Aucune clé — remplissez api_keys.txt.</td></tr>";
}

async function loadImagesConfig() {
  const cfg = await (await fetch("/api/images/config")).json();
  $("img-master").value = cfg.master_prompt || "";
  $("img-style").value = cfg.style || "";
  $("img-batch").value = cfg.batch_size || 2;
  $("img-every").value = cfg.every_n_messages || 2;
}

async function saveImagesConfig() {
  await fetch("/api/images/config", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      master_prompt: $("img-master").value,
      style: $("img-style").value,
      batch_size: +$("img-batch").value,
      every_n_messages: +$("img-every").value,
    }),
  });
}

async function loadWakeupConfig() {
  const cfg = await (await fetch("/api/birth/config")).json();
  $("wakeup-enabled").checked = !!cfg.wakeup_enabled;
}

async function saveWakeupConfig() {
  await fetch("/api/birth/config", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ wakeup_enabled: $("wakeup-enabled").checked }),
  });
}

async function loadPlugins() {
  const { plugins } = await (await fetch("/api/plugins")).json();
  $("plugins-list").innerHTML = plugins.map((p) => `
    <li class="list-group-item">
      <strong>${p.name || p.id}</strong> — ${p.description || ""}
      ${p.error ? `<span class="badge bg-danger">${p.error}</span>` : ""}
    </li>`).join("") || "<li class='list-group-item'>Aucun plugin.</li>";
}

async function refreshHealth() {
  try {
    const h = await (await fetch("/api/health")).json();
    $("health-dot").className = `badge ${h.keys_total ? "bg-success" : "bg-warning"}`;
  } catch {
    $("health-dot").className = "badge bg-danger";
  }
}

/* ============================ ONGLETS & WIRING ============================ */

function switchTab(name) {
  document.querySelectorAll(".tab-pane").forEach((el) =>
    el.classList.add("d-none"));
  $(`tab-${name}`).classList.remove("d-none");
  document.querySelectorAll("[data-tab]").forEach((a) =>
    a.classList.toggle("active", a.dataset.tab === name));
  if (name === "radio") { loadPlaylist(); loadRadioConfig(); }
  if (name === "memory") { loadDrawers(); }
  if (name === "gallery") { loadGallery(); }
  if (name === "admin") { loadKeys(); loadImagesConfig(); loadWakeupConfig(); loadPlugins(); }
}

document.querySelectorAll("[data-tab]").forEach((a) => {
  a.onclick = (e) => { e.preventDefault(); switchTab(a.dataset.tab); };
});
document.querySelectorAll("[data-admin]").forEach((a) => {
  a.onclick = (e) => {
    e.preventDefault();
    document.querySelectorAll(".admin-pane").forEach((el) =>
      el.classList.add("d-none"));
    $(`admin-${a.dataset.admin}`).classList.remove("d-none");
    document.querySelectorAll("[data-admin]").forEach((x) =>
      x.classList.toggle("active", x === a));
  };
});

$("btn-send").onclick = sendText;
$("chat-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter") sendText();
});
$("btn-mic").onclick = sendVoice;
$("file-input").onchange = (e) => e.target.files[0] && sendFile(e.target.files[0]);
$("chat-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && e.shiftKey) {
    e.preventDefault();
    const last = document.querySelector(".msg.assistant .bubble");
    if (last) generateAudio(last.textContent);
  }
});
$("radio-save-topics").onclick = async () => {
  await fetch("/api/radio/config", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ manual_topics: $("radio-topics").value }),
  });
  alert("Sujets enregistrés — la radio les utilisera.");
};
$("radio-force").onclick = async () => {
  await fetch("/api/radio/force", {
    method: "POST",
    headers: { "Content-Type": "application/json" }, body: "{}" });
  loadPlaylist();
};
$("radio-cleanup").onclick = async () => {
  await fetch("/api/radio/cleanup", { method: "POST" });
  loadPlaylist();
};
$("memory-master").onclick = runMaster;
$("gallery-gen").onclick = async () => {
  await fetch("/api/images/generate", {
    method: "POST",
    headers: { "Content-Type": "application/json" }, body: "{}" });
  loadGallery();
};
$("search-go").onclick = doSearch;
$("search-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter") doSearch();
});
$("keys-reload").onclick = async () => {
  await fetch("/api/keys/reload", { method: "POST" }); loadKeys();
};
$("img-save").onclick = saveImagesConfig;
$("wakeup-save").onclick = saveWakeupConfig;
$("plugins-reload").onclick = async () => {
  await fetch("/api/plugins/reload", { method: "POST" }); loadPlugins();
};

function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }

bootSequence();
setInterval(refreshHealth, 30000);
