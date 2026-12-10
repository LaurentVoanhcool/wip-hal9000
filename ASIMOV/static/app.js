/* HAL 9000 ASIMOV — logique frontend. */
"use strict";

/* Barre de chargement réseau globale + spinners de boutons : chaque clic
   donne une réaction visible, jamais de silence. */
let _net = 0;
const _origFetch = window.fetch.bind(window);
window.fetch = async (...args) => {
  _net++;
  const bar = $("net-loader");
  if (bar) bar.classList.add("on");
  try {
    return await _origFetch(...args);
  } finally {
    _net--;
    if (_net <= 0 && bar) bar.classList.remove("on");
  }
};
document.addEventListener("click", (e) => {
  const btn = e.target.closest("button");
  if (!btn || btn.classList.contains("no-load")) return;
  btn.classList.add("btn-busy");
  setTimeout(() => { if (_net <= 0) btn.classList.remove("btn-busy"); }, 600);
  setTimeout(() => btn.classList.remove("btn-busy"), 12000);
});

let birthSkipped = false;

/* Échappatoire globale : le bouton « Passer › » est affiché sur TOUT
   l'écran de naissance (portail, formulaire, lecture). Un clic sort
   toujours vers le chat, quoi qu'il arrive — jamais de page prison. */
function bindBirthEscape() {
  const skip = $("birth-skip");
  if (!skip) return;
  skip.onclick = async () => {
    birthSkipped = true;
    try { player.pause(); } catch {}
    for (const url of ["/api/birth/skip", "/api/wakeup/skip"]) {
      try { await fetch(url, { method: "POST" }); } catch {}
    }
    ["birth-gate", "birth-form-wrap", "birth-play"].forEach((id) => {
      const el = $(id);
      if (el) el.classList.add("d-none");
    });
    setPhase(null);
    setBirthProgress(1);
    localStorage.setItem("hal_installed", "1");
    enterApp();
  };
}

function setPhase(name) {
  const el = $("birth-phase");
  if (!el) return;
  if (name) {
    el.textContent = name;
    el.classList.add("visible");
  } else {
    el.classList.remove("visible");
  }
}

function setBirthProgress(frac) {
  const bar = $("birth-progress");
  if (bar) bar.style.width = Math.min(100, Math.max(2, frac * 100)) + "%";
}

const $ = (id) => document.getElementById(id);
const player = $("audio-player");

/* ============================ NAISSANCE / RÉVEIL ============================ */

async function bootSequence() {
  $("screen-birth").classList.remove("d-none");
  $("screen-app").classList.add("d-none");

  const cfg = await (await fetch("/api/birth/config")).json();
  const justInstalled = localStorage.getItem("hal_installed") !== "1";

  await igniteGate();

  if (justInstalled) {
    await showBirthForm();
  } else if (cfg.wakeup_enabled) {
    await playSequence("wakeup");
  }
  setPhase(null);
  enterApp();
}

function igniteGate() {
  /* Le navigateur bloque l'audio sans clic : on demande UN geste, puis
     la voix de HAL est autorisée pour toute la séquence. */
  return new Promise((resolve) => {
    const gate = $("birth-gate");
    const btn = $("birth-ignite");
    if (!gate || !btn) { resolve(); return; }
    gate.classList.remove("d-none");
    btn.onclick = async () => {
      gate.classList.add("d-none");
      try { player.muted = true; await player.play(); player.pause();
            player.muted = false; player.currentTime = 0; } catch {}
      resolve();
    };
  });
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
  birthSkipped = false;
  $("birth-play").classList.remove("d-none");
  bindBirthEscape();
  setBirthProgress(0.02);
  const url = kind === "birth" ? "/api/birth/segments" : "/api/wakeup/segments";
  if (kind === "wakeup") {
    setPhase("RÉVEIL");
    await fetch("/api/wakeup/start", { method: "POST" }).catch(() => {});
  } else {
    setPhase("SOMMEIL");
  }
  let since = -1;
  let played = 0;
  let lastSegmentAt = Date.now();
  const t0 = Date.now();
  const timeout = kind === "birth" ? 600000 : 180000;
  const STALL_MS = 90000;
  const stallNow = () => (played > 0 ? 45000 : STALL_MS);
  const stallMessage = () => {
    const el = $("birth-subtitle");
    if (el) el.textContent = "(la séquence n'avance plus — HAL passe en "
      + "mode chat ; tu pourras la revoir dans l'admin)";
  };
  const sleepFast = () => new Promise((r) => {
    const id = setInterval(() => {
      if (birthSkipped) { clearInterval(id); r(); }
    }, 120);
    setTimeout(() => { clearInterval(id); r(); }, kind === "birth" ? 2500 : 1500);
  });
  while (Date.now() - t0 < timeout && !birthSkipped) {
    let data;
    try {
      data = await (await fetch(`${url}?since=${since}`)).json();
    } catch { await sleep(2000); continue; }
    if (data.segments && data.segments.length) lastSegmentAt = Date.now();
    if (Date.now() - lastSegmentAt > stallNow()) {
      stallMessage();
      await sleep(3000);
      break;
    }
    for (const seg of data.segments) {
      if (birthSkipped) break;
      since = Math.max(since, seg.seq);
      played += 1;
      lastSegmentAt = Date.now();
      if (seg.phase) setPhase(seg.phase);
      setBirthProgress(0.05 + Math.min(0.95, played / (kind === "birth" ? 20 : 8)));
      typedSubtitle(seg.text);
      if (seg.audio_url) {
        await playUrl(seg.audio_url).catch(sleepFast);
      } else {
        await sleepFast();
      }
    }
    if (data.done && since >= 0) break;
    if (birthSkipped) break;
    await sleepFast();
  }
  setBirthProgress(1);
  $("birth-play").classList.add("d-none");
}

let _typer = null;
function typedSubtitle(text) {
  const el = $("birth-subtitle");
  if (!el) return;
  if (_typer) { _typer.destroy(); _typer = null; }
  if (window.Typed) {
    el.textContent = "";
    _typer = new Typed(el, { strings: [text], typeSpeed: 16,
                             showCursor: false });
  } else {
    el.textContent = text;
  }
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
  maybeShowKeysSetup();
}

async function maybeShowKeysSetup() {
  if (localStorage.getItem("hal_keys_done") === "1") return;
  try {
    const h = await (await fetch("/api/health")).json();
    if (!h.keys_total) $("keys-setup").classList.remove("d-none");
  } catch {}
}

/* ============================ CONVERSATION MAINS LIBRES (type Jarvis) ============================ */

let convActive = false;
let convStream = null;
let convCtx = null;
let convSpeaking = false;

async function toggleConversation() {
  if (convActive) {
    convActive = false;
    if (convStream) convStream.getTracks().forEach((t) => t.stop());
    if (convCtx) convCtx.close();
    convStream = null;
    $("btn-conv").classList.remove("btn-success");
    $("conv-status").textContent = "";
    return;
  }
  if (!navigator.mediaDevices || !window.MediaRecorder) {
    alert("Conversation indisponible : utilise Chrome/Edge/Firefox récent via http://localhost:8000.");
    return;
  }
  try {
    convStream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true,
               autoGainControl: true },
    });
  } catch (err) {
    alert("Micro refusé ou introuvable : " + err.name);
    return;
  }
  convActive = true;
  $("btn-conv").classList.add("btn-success");
  const settings = await (await fetch("/api/settings")).json();
  const mic = settings.mic || {};
  const threshold = mic.threshold || 0.02;
  const silenceMs = mic.silence_ms || 1200;
  const maxMs = mic.max_ms || 30000;
  convCtx = new (window.AudioContext || window.webkitAudioContext)();
  const src = convCtx.createMediaStreamSource(convStream);
  const analyser = convCtx.createAnalyser();
  analyser.fftSize = 512;
  src.connect(analyser);
  const buf = new Float32Array(analyser.fftSize);
  const rms = () => {
    analyser.getFloatTimeDomainData(buf);
    let s = 0;
    for (const v of buf) s += v * v;
    return Math.sqrt(s / buf.length);
  };
  $("conv-status").textContent = "🎧 HAL t'écoute — parle naturellement.";
  (async () => {
    while (convActive) {
      await sleep(200);
      if (convSpeaking) continue;
      if (rms() < threshold) continue;
      const chunks = [];
      let rec;
      try {
        rec = new MediaRecorder(convStream);
      } catch { break; }
      rec.ondataavailable = (e) => chunks.push(e.data);
      const stopped = new Promise((r) => (rec.onstop = r));
      rec.start();
      $("conv-status").textContent = "🔴 Je t'écoute…";
      const t0 = Date.now();
      let lastLoud = Date.now();
      while (Date.now() - t0 < maxMs) {
        await sleep(100);
        if (rms() >= threshold) lastLoud = Date.now();
        if (Date.now() - lastLoud > silenceMs) break;
      }
      rec.stop();
      await stopped;
      if (!convActive || !chunks.length) continue;
      $("conv-status").textContent = "🧠 Je réfléchis…";
      const fd = new FormData();
      fd.append("audio", new Blob(chunks, { type: "audio/webm" }));
      const r = await fetch("/api/chat/voice", { method: "POST", body: fd });
      if (!r.ok) { $("conv-status").textContent = "🎧 À toi…"; continue; }
      const data = await r.json();
      if (data.transcript) {
        addMsg("user", `🎙 ${data.transcript}`);
        addMsg("assistant", data.reply || "…");
        await speakReply(data.reply);
      }
      $("conv-status").textContent = "🎧 À toi…";
    }
  })();
}

async function speakReply(text) {
  convSpeaking = true;
  try {
    await generateAudio(text);
  } finally {
    convSpeaking = false;
  }
}

async function toggleAsimov() {
  const s = await (await fetch("/api/settings")).json();
  const next = !s.asimov_mode;
  await fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ asimov_mode: next }),
  });
  $("btn-asimov").classList.toggle("btn-success", next);
  addMsg("assistant", next
    ? "⚖️ Mode Asimov activé : réponses courtes, précises, sobres."
    : "Mode Asimov désactivé — je retrouve mon ton naturel.");
}

/* ============================ ISAC & CERVEAU CENTRAL ============================ */

function isacMsg(role, text) {
  const div = document.createElement("div");
  div.className = `msg ${role === "user" ? "user" : "assistant"}`;
  div.innerHTML = `<div class="bubble"></div>`;
  div.querySelector(".bubble").textContent = text;
  $("isac-box").appendChild(div);
  $("isac-box").scrollTop = $("isac-box").scrollHeight;
}

async function loadIsac() {
  const { history } = await (await fetch("/api/isac/chat")).json();
  $("isac-box").innerHTML = "";
  history.forEach((m) => isacMsg(m.role, m.content));
  const st = await (await fetch("/api/brain/status")).json();
  const c = st.cognitive || {};
  $("cognitive-view").innerHTML =
    `<div>🕰 <strong>Passé</strong> — ${c.passe || "(en construction)"}</div>` +
    `<div>⏱ <strong>Présent</strong> — ${c.present || "(en construction)"}</div>` +
    `<div>🔮 <strong>Futur</strong> — ${c.futur || "(en construction)"}</div>`;
  $("brain-journal").innerHTML = st.journal.map((e) =>
    `<li class="list-group-item small">
       <span class="badge bg-dark">${e.kind}</span> ${e.text}
     </li>`).join("") ||
    "<li class='list-group-item small'>Journal vide — force une passe.</li>";
  $("brain-proposals").innerHTML = st.proposals.filter((p) => p.status === "pending")
    .map((p) => `<li class="list-group-item small">
       <strong>${p.target}</strong> — propose un nouveau texte.
       <div class="text-muted">${String(p.text).slice(0, 200)}…</div>
       <button class="btn btn-sm btn-dark mt-1" onclick="brainApply(${p.id})">Appliquer</button>
       <button class="btn btn-sm btn-outline-dark mt-1" onclick="brainReject(${p.id})">Refuser</button>
     </li>`).join("") ||
    "<li class='list-group-item small'>Aucune proposition en attente.</li>";
}

async function sendIsac() {
  const text = $("isac-input").value.trim();
  if (!text) return;
  $("isac-input").value = "";
  isacMsg("user", text);
  const r = await (await fetch("/api/isac/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  })).json();
  isacMsg("assistant", r.reply || "…");
}

async function brainApply(id) {
  await fetch("/api/brain/apply", { method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id }) });
  loadIsac();
}

async function brainReject(id) {
  await fetch("/api/brain/reject", { method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id }) });
  loadIsac();
}

window.brainApply = brainApply;
window.brainReject = brainReject;

/* ============================ TÊTE 3D (photo → texture) ============================ */

let faceInited = false;

function defaultEyeTexture() {
  const c = document.createElement("canvas");
  c.width = c.height = 512;
  const g = c.getContext("2d");
  const grad = g.createRadialGradient(256, 256, 40, 256, 256, 250);
  grad.addColorStop(0, "#ffe9a8");
  grad.addColorStop(0.18, "#e0362c");
  grad.addColorStop(0.35, "#200");
  grad.addColorStop(1, "#04170a");
  g.fillStyle = grad;
  g.fillRect(0, 0, 512, 512);
  return new THREE.CanvasTexture(c);
}

async function initFace3D() {
  if (faceInited) return;
  faceInited = true;
  const wrap = $("face-3d-wrap");
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x0a1f0d);
  const camera = new THREE.PerspectiveCamera(45, 4 / 3, 0.1, 100);
  camera.position.z = 3;
  const renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setSize(wrap.clientWidth, wrap.clientHeight);
  wrap.appendChild(renderer.domElement);
  scene.add(new THREE.AmbientLight(0xffffff, 0.9));
  const light = new THREE.DirectionalLight(0x9fd8ae, 1.2);
  light.position.set(2, 2, 4);
  scene.add(light);
  const sphere = new THREE.Mesh(
    new THREE.SphereGeometry(1, 40, 40),
    new THREE.MeshStandardMaterial({ map: defaultEyeTexture(),
                                     roughness: 0.55, metalness: 0.15 }));
  scene.add(sphere);
  const wire = new THREE.Mesh(
    sphere.geometry,
    new THREE.MeshBasicMaterial({ color: 0x17b45a, wireframe: true,
                                  transparent: true, opacity: 0.08 }));
  wire.scale.setScalar(1.002);
  scene.add(wire);
  window._faceMesh = sphere;
  window._faceScene = scene;
  window._faceCamera = camera;
  window._faceRenderer = renderer;
  let dragging = false, lastX = 0, lastY = 0, autoSpin = true;
  const dom = renderer.domElement;
  dom.style.cursor = "grab";
  dom.addEventListener("pointerdown", (e) => {
    dragging = true; autoSpin = false; lastX = e.clientX; lastY = e.clientY;
    dom.style.cursor = "grabbing";
  });
  window.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    sphere.rotation.y += (e.clientX - lastX) * 0.01;
    sphere.rotation.x = Math.max(-1.2, Math.min(1.2,
      sphere.rotation.x + (e.clientY - lastY) * 0.01));
    wire.rotation.y = sphere.rotation.y;
    lastX = e.clientX; lastY = e.clientY;
  });
  window.addEventListener("pointerup", () => {
    dragging = false; dom.style.cursor = "grab";
  });
  dom.addEventListener("dblclick", () => { autoSpin = true; });
  let visible = true;
  document.addEventListener("visibilitychange", () => {
    visible = !document.hidden;
  });
  (function animate() {
    requestAnimationFrame(animate);
    if (!wrap.isConnected || !visible) return;
    if (autoSpin) {
      sphere.rotation.y += 0.003;
      wire.rotation.y = sphere.rotation.y;
      const s = 1 + Math.sin(Date.now() / 900) * 0.01;
      sphere.scale.setScalar(s);
    }
    renderer.render(scene, camera);
  })();
}

async function halFaceMe() {
  $("face-status").textContent = "HAL compose un visage (Agnes, style 2001 × Wes Anderson)…";
  try {
    const cfg = await (await fetch("/api/images/config")).json();
    const prompt = (cfg.master_prompt || "") +
      ", portrait de visage humain de face, symétrique, regard caméra";
    const r = await (await fetch("/api/images/generate", { method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({prompt, theme: "visage HAL"})})).json();
    const img = (r.images || r.items || [])[0];
    if (!img || !img.url) { $("face-status").textContent =
      "HAL n'a pas pu composer de visage (clé ou endpoint image indisponible).";
      return; }
    await initFace3D();
    const tex = new THREE.TextureLoader().load(img.url);
    const mesh = window._faceMesh;
    mesh.visible = true;
    mesh.material.map = tex;
    mesh.material.needsUpdate = true;
    const old = mesh.parent.children.filter((o) => o.userData.isFace);
    old.forEach((o) => mesh.parent.remove(o));
    $("face-status").textContent =
      "✅ Visage composé par HAL — fais-le tourner (double-clic = rotation auto).";
  } catch (e) {
    $("face-status").textContent = "erreur : " + e;
  }
}

async function applyFacePhoto(file) {
  $("face-status").textContent = "Analyse du visage (MediaPipe)…";
  await initFace3D();
  const url = URL.createObjectURL(file);
  const img = new Image();
  img.src = url;
  await img.decode();
  const fm = new window.FaceMesh({ locateFile: (f) =>
    `https://cdn.jsdelivr.net/npm/@mediapipe/face_mesh/${f}` });
  fm.setOptions({ staticImageMode: true, maxNumFaces: 1,
                  refineLandmarks: false, minDetectionConfidence: 0.5 });
  const result = await new Promise((resolve) => {
    fm.onResults((r) => resolve(r));
    fm.send({ image: img });
  });
  if (!result.multiFaceLandmarks || !result.multiFaceLandmarks.length) {
    $("face-status").textContent =
      "Aucun visage détecté — essaie une photo de face, bien éclairée.";
    return;
  }
  const pts = result.multiFaceLandmarks[0]
    .map((p) => [p.x, 1 - p.y, p.z]);
  const tri = d3.Delaunay.from(pts, (p) => p[0], (p) => p[1]).triangles;
  const geom = new THREE.BufferGeometry();
  const pos = new Float32Array(tri.length * 3);
  const uv = new Float32Array(tri.length * 2);
  tri.forEach((idx, i) => {
    pos[i * 3] = (pts[idx][0] - 0.5) * 2.2;
    pos[i * 3 + 1] = (pts[idx][1] - 0.5) * 2.2;
    pos[i * 3 + 2] = -pts[idx][2] * 3;
    uv[i * 2] = pts[idx][0];
    uv[i * 2 + 1] = pts[idx][1];
  });
  geom.setAttribute("position", new THREE.BufferAttribute(pos, 3));
  geom.setAttribute("uv", new THREE.BufferAttribute(uv, 2));
  geom.computeVertexNormals();
  const tex = new THREE.Texture(img);
  tex.needsUpdate = true;
  const old = window._faceMesh.parent.children.filter(
    (o) => o.userData.isFace);
  old.forEach((o) => window._faceMesh.parent.remove(o));
  window._faceMesh.visible = false;
  const face = new THREE.Mesh(geom,
    new THREE.MeshStandardMaterial({ map: tex, side: THREE.DoubleSide,
                                     roughness: 0.7 }));
  face.userData.isFace = true;
  window._faceMesh.parent.add(face);
  $("face-status").textContent =
    "✅ Ton visage est texturé en 3D — tourne-le en admirant.";
}

/* ============================ ADMIN PROMPTS & RÉGLAGES ============================ */

let _promptsCache = [];

async function loadPrompts() {
  const { prompts } = await (await fetch("/api/prompts")).json();
  _promptsCache = prompts;
  const sel = $("prompt-select");
  const prev = sel.value;
  sel.innerHTML = prompts.map((p) =>
    `<option value="${p.id}">${p.label}${p.custom ? " ✎" : ""}</option>`).join("");
  if (prev && prompts.some((p) => p.id === prev)) sel.value = prev;
  showPrompt(sel.value);
}

function showPrompt(id) {
  const p = _promptsCache.find((x) => x.id === id);
  if (p) $("prompt-text").value = p.text;
}

async function savePrompt() {
  const id = $("prompt-select").value;
  await fetch("/api/prompts", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id, text: $("prompt-text").value }),
  });
  $("prompt-status").textContent = "Enregistré ✓";
  setTimeout(() => $("prompt-status").textContent = "", 2500);
  loadPrompts();
}

async function resetPrompt() {
  const id = $("prompt-select").value;
  await fetch("/api/prompts/reset", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id }),
  });
  loadPrompts();
}

async function loadSettings() {
  const s = await (await fetch("/api/settings")).json();
  $("set-title").value = s.site_title || "";
  $("set-cooldown").value = s.key_cooldown || 30;
  $("set-temp").value = s.temperature ?? 0.85;
  $("set-tokens").value = s.max_tokens || 900;
  $("set-voice").value = s.birth_voice || "fr-FR-DeniseNeural";
  $("set-fast").checked = !!s.fast_mode;
  $("set-asimov").checked = !!s.asimov_mode;
  $("set-wakeup").checked = !!s.wakeup_enabled;
  $("set-fullbulk").checked = !!s.full_bulk;
  $("set-brain").checked = !!(s.brain && s.brain.enabled);
  $("set-tick").value = (s.brain && s.brain.tick_sec) || 10;
  $("set-master").value = (s.brain && s.brain.master_sec) || 60;
  const mic = s.mic || {};
  $("set-mic-th").value = mic.threshold ?? 0.02;
  $("set-mic-sil").value = mic.silence_ms || 1200;
  $("set-mic-max").value = mic.max_ms || 30000;
  $("btn-asimov").classList.toggle("btn-success", !!s.asimov_mode);
  try {
    const h = await (await fetch("/api/health")).json();
    $("set-health").textContent =
      `Santé : ${h.keys_total} clés · TTS ${h.tts_available ? "OK" : "KO"} · ` +
      `Whisper ${h.whisper_loaded ? "prêt" : "en charge"} · mode ${h.ia_mode}`;
  } catch {}
}

async function saveSettings() {
  await fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      site_title: $("set-title").value,
      key_cooldown: $("set-cooldown").value,
      temperature: $("set-temp").value,
      max_tokens: $("set-tokens").value,
      voice: $("set-voice").value,
      fast_mode: $("set-fast").checked,
      asimov_mode: $("set-asimov").checked,
      wakeup_enabled: $("set-wakeup").checked,
      full_bulk: $("set-fullbulk").checked,
      brain: { enabled: $("set-brain").checked,
               tick_sec: $("set-tick").value,
               master_sec: $("set-master").value },
      mic: { threshold: $("set-mic-th").value,
             silence_ms: $("set-mic-sil").value,
             max_ms: $("set-mic-max").value },
    }),
  });
  loadSettings();
}

/* ============================ CHAT ============================ */

function stripHtml(text) {
  return String(text ?? "").replace(/<[^>]*>/g, "")
    .replace(/&lt;|&gt;/g, (m) => (m === "&lt;" ? "<" : ">"));
}

function addMsg(role, text) {
  const div = document.createElement("div");
  div.className = `msg ${role === "user" ? "user" : "assistant"}`;
  const when = new Date().toLocaleTimeString("fr-FR",
    { hour: "2-digit", minute: "2-digit" });
  div.innerHTML = `<div class="bubble"></div><div class="when">${when}</div>`;
  const bubble = div.querySelector(".bubble");
  const clean = stripHtml(text);
  if (role === "user") {
    bubble.textContent = clean;
  } else {
    typewrite(bubble, clean);
  }
  $("chat-box").appendChild(div);
  $("chat-box").scrollTop = $("chat-box").scrollHeight;
}

function typewrite(el, text) {
  /* Effet streaming : HAL écrit sa réponse mot à mot, façon Jarvis. */
  let i = 0;
  const step = Math.max(2, Math.ceil(text.length / 180));
  const timer = setInterval(() => {
    i = Math.min(text.length, i + step);
    el.textContent = text.slice(0, i);
    $("chat-box").scrollTop = $("chat-box").scrollHeight;
    if (i >= text.length) clearInterval(timer);
  }, 18);
}

/* Toute panne devient expliquable : un clic, HAL analyse l'erreur. */
function explainPanic(errText) {
  const toast = document.createElement("div");
  toast.className = "panic-toast";
  toast.innerHTML = `<div class="small mb-2">⚠️ Une opération a échoué.</div>`;
  const btn = document.createElement("button");
  btn.className = "btn btn-dark btn-sm";
  btn.textContent = "HAL, explique cette panne";
  btn.onclick = async () => {
    btn.textContent = "HAL analyse…";
    btn.disabled = true;
    try {
      const r = await (await fetch("/api/coach", { method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({text:
          `Explique cette panne et comment la réparer, pas à pas : ${errText}`})
      })).json();
      toast.innerHTML = `<div class="small">🛠 ${esc(stripHtml(r.reply ||
        r.error || "pas de réponse"))}</div>`;
    } catch (e) {
      toast.innerHTML = `<div class="small">Analyse impossible : ${e}</div>`;
    }
    setTimeout(() => toast.remove(), 25000);
  };
  toast.appendChild(btn);
  document.body.appendChild(toast);
  setTimeout(() => toast.remove(), 30000);
}
window.addEventListener("unhandledrejection", (e) => {
  explainPanic(String(e.reason).slice(0, 300));
});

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

let micRecorder = null;
let micTimeout = null;

async function sendVoice() {
  if (!window.isSecureContext) {
    alert("Le micro exige une origine sécurisée.\nOuvre le chat via " +
          "http://localhost:8000 (pas une IP locale type 192.168.x.x).");
    return;
  }
  if (!navigator.mediaDevices || !window.MediaRecorder) {
    alert("Micro non disponible dans ce navigateur.\n" +
          "Utilise Chrome, Edge ou Firefox récent, via http://localhost:8000.");
    return;
  }
  if (micRecorder && micRecorder.state === "recording") {
    micRecorder.stop();
    return;
  }
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (err) {
    alert("Micro refusé ou introuvable : " + err.name + "\n\n" +
          "1. Autorise le micro pour ce site (icône cadenas/barre d'adresse)\n" +
          "2. Vérifie le micro par défaut dans les réglages Windows\n" +
          "3. Recharge la page (F5)");
    return;
  }
  const chunks = [];
  micRecorder = new MediaRecorder(stream);
  micRecorder.ondataavailable = (e) => chunks.push(e.data);
  micRecorder.onstop = async () => {
    stream.getTracks().forEach((t) => t.stop());
    clearTimeout(micTimeout);
    $("btn-mic").classList.remove("btn-danger");
    $("btn-mic").textContent = "🎙";
    if (!chunks.length) return;
    const fd = new FormData();
    fd.append("audio", new Blob(chunks, { type: "audio/webm" }));
    const r = await fetch("/api/chat/voice", { method: "POST", body: fd });
    if (!r.ok) {
      addMsg("assistant", "Micro : je n'ai pas réussi à transcrire " +
            "(parle plus fort, plus près, ou vérifie que Whisper est " +
            "téléchargé — relance le .bat). ");
      return;
    }
    const data = await r.json();
    if (data.transcript) {
      addMsg("user", `🎙 ${data.transcript}`);
      addMsg("assistant", data.reply || "…");
      loadDeco();
    } else {
      addMsg("assistant", data.error || "Voix inaudible — réessaie.");
    }
  };
  micRecorder.start();
  $("btn-mic").classList.add("btn-danger");
  $("btn-mic").textContent = "⏹";
  micTimeout = setTimeout(() => micRecorder && micRecorder.stop(), 30000);
}

/* ============================ AUDIO SUR DEMANDE + RADIO D'ATTENTE ============================ */

async function generateAudio(text) {
  $("audio-loader").classList.remove("d-none");
  const data = await (await fetch("/api/audio/generate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  })).json();
  if (data.instant && data.url) {
    $("audio-loader").classList.add("d-none");
    await playUrl(data.url).catch(() => {});
    return;
  }
  const job_id = data.job_id;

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
  $("radio-playlist").innerHTML = episodes.map((e) => {
    let badge = "";
    if (e.status === "text_only") badge =
      '<span class="badge bg-warning text-dark" title="'
      + (e.error || "") + '">texte seul</span>';
    if (e.status === "failed") badge =
      '<span class="badge bg-danger" title="' + (e.error || "")
      + '">échec</span>';
    const retry = e.status !== "done"
      ? `<button class="btn btn-sm btn-outline-dark" onclick="retryEpisode(${e.id})">↻</button>` : "";
    const play = e.audio_url
      ? `<button class="btn btn-sm btn-outline-dark" onclick="playUrl('${e.audio_url}')">▶</button>` : "";
    const read = e.script
      ? `<button class="btn btn-sm btn-outline-dark" title="Lire le script" onclick="showScript(${e.id})">📄</button>` : "";
    return `<li class="list-group-item d-flex justify-content-between align-items-center">
      <div><strong>${e.title}</strong> ${badge}
        <div class="small">${e.category} · joué ${e.played_count}×</div></div>
      <div class="d-flex gap-1">${play}${read}${retry}</div>
    </li>`;
  }).join("");
  const stats = await (await fetch("/api/radio/stats")).json();
  let msg = `${stats.total} épisodes (${JSON.stringify(stats.by_status)})`;
  if (stats.tts_available === false) {
    msg += ` — TTS INDISPONIBLE : ${stats.tts_error}`;
  }
  $("radio-stats").textContent = msg;
}

async function retryEpisode(id) {
  await fetch("/api/radio/retry", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id }),
  });
  loadPlaylist();
}

async function showScript(id) {
  const { episodes } = await (await fetch("/api/radio/playlist")).json();
  const ep = episodes.find((e) => e.id === id);
  if (ep) alert(ep.script);
}

window.showScript = showScript;
window.retryEpisode = retryEpisode;
window.playUrl = playUrl;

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

function masterMsg(role, text) {
  const div = document.createElement("div");
  div.className = `msg ${role === "user" ? "user" : "assistant"}`;
  div.innerHTML = `<div class="bubble"></div>`;
  div.querySelector(".bubble").textContent = text;
  $("master-box").appendChild(div);
  $("master-box").scrollTop = $("master-box").scrollHeight;
}

async function loadMasterChat() {
  const { history } = await (await fetch("/api/master/chat")).json();
  $("master-box").innerHTML = "";
  history.forEach((m) => masterMsg(m.role, m.content));
}

async function sendMaster() {
  const text = $("master-input").value.trim();
  if (!text) return;
  $("master-input").value = "";
  masterMsg("user", text);
  const r = await (await fetch("/api/master/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  })).json();
  masterMsg("assistant", r.reply || "…");
  loadDrawers();
}

async function createDrawer() {
  const name = $("new-drawer-name").value.trim();
  if (!name) return;
  await fetch("/api/memory/drawer", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  });
  $("new-drawer-name").value = "";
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
  window._galleryImages = images;
  $("gallery-grid").innerHTML = images.map((i, idx) =>
    `<img src="${i.url}" style="cursor:pointer"
      onclick="showSlide(${idx})"
      title="${i.prompt.replace(/"/g, "&quot;")}">`).join("");
  if (images.length && !window._slideTimer) startSlideshow();
}

let slideIdx = 0;
let slidePlaying = true;

function showSlide(idx) {
  const images = window._galleryImages || [];
  if (!images.length) return;
  slideIdx = (idx + images.length) % images.length;
  const img = images[slideIdx];
  $("slide-img").src = img.url;
  $("slide-caption").textContent = img.prompt;
}

function startSlideshow() {
  stopSlideshow();
  slidePlaying = true;
  $("slide-toggle").textContent = "Pause";
  window._slideTimer = setInterval(() => {
    if (slidePlaying) showSlide(slideIdx + 1);
  }, 4000);
}

function stopSlideshow() {
  if (window._slideTimer) clearInterval(window._slideTimer);
  window._slideTimer = null;
}

async function galleryRadio() {
  $("gallery-radio-status").textContent =
    "Génération de l'émission d'art en cours (1-2 min, BULK)…";
  const r = await (await fetch("/api/gallery/radio", { method: "POST" })).json();
  if (!r.episode_id) {
    $("gallery-radio-status").textContent =
      "Échec : aucune image ou clé indisponible.";
    return;
  }
  $("gallery-radio-status").textContent =
    "Émission générée — lecture… (audio dispo dans l'onglet Radio)";
  for (let i = 0; i < 30; i++) {
    const { episodes } = await (await fetch("/api/radio/playlist")).json();
    const ep = episodes.find((e) => e.id === r.episode_id);
    if (ep && ep.audio_url) {
      $("gallery-player").classList.remove("d-none");
      $("gallery-player").src = ep.audio_url;
      $("gallery-player").play().catch(() => {});
      $("gallery-radio-status").textContent = "Lecture de l'émission 🎙";
      return;
    }
    if (ep && ep.status === "text_only") {
      $("gallery-radio-status").textContent =
        `TTS indisponible — script : ${ep.script.slice(0, 200)}…`;
      return;
    }
    await sleep(4000);
  }
}

async function loadBiography(regen = false) {
  $("bio-hal").textContent = regen ? "Régénération…" : "Chargement…";
  $("bio-user").textContent = "…";
  const r = await (await fetch(`/api/biography?regenerate=${regen}`)).json();
  const toHtml = (t) => (t || "").split(/\n\n|\n/)
    .map((p) => `<p>${p}</p>`).join("");
  $("bio-hal").innerHTML = toHtml(r.hal);
  $("bio-user").innerHTML = toHtml(r.user);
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
  const ready = data.keys.filter((k) => !k.blocked).length;
  $("keys-marquee").textContent =
    `⚡ ${data.total} clé(s) au total · ${ready} prête(s) · ` +
    `cooldown ${data.cooldown_sec}s · débit potentiel ≈ ` +
    `${Math.round(ready * 60 / (data.cooldown_sec || 30))} req/min · ` +
    data.keys.map((k) => `${k.key} ${k.blocked ? "⏳" : "✓"}`).join("  ·  ");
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

async function loadAnt() {
  const { proposals, mode } = await (await fetch("/api/ant/proposals")).json();
  $("ant-mode").checked = mode === "experimental";
  $("ant-list").innerHTML = proposals.map((p) => `
    <li class="list-group-item">
      <strong>${p.filename}</strong>
      <span class="badge bg-${p.status === "applied" ? "success" : "secondary"}">${p.status}</span>
      <div class="small">${p.summary}</div>
      ${p.status === "proposed"
        ? `<button class="btn btn-sm btn-dark mt-1"
            onclick="applyProposal(${p.id})">Appliquer (swap)</button>` : ""}
    </li>`).join("") || "<li class='list-group-item'>Aucune proposition — lance une passe fourmi.</li>";
}

async function applyProposal(id) {
  const r = await (await fetch("/api/ant/apply", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id }),
  })).json();
  alert(r.applied
    ? `Appliqué : ${r.applied}\nSauvegarde : ${r.backup}\n${r.note}`
    : `Erreur : ${r.error}`);
  loadAnt();
}

window.applyProposal = applyProposal;
window.showSlide = showSlide;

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
    const pill = $("keys-pill");
    if (pill) pill.textContent =
      `⚡ ${h.keys_total} clé(s) · TTS ${h.tts_available ? "prêt" : "KO"}` +
      ` · cerveau ${h.ia_mode} · ${h.whisper_loaded ? "oreille prête" : "oreille en charge"}`;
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
  if (name === "memory") { loadDrawers(); loadMasterChat(); }
  if (name === "gallery") { loadGallery(); }
  if (name === "bio") { loadBiography(); }
  if (name === "isac") { loadIsac(); }
  if (name === "codex") { loadCodex(); }
  if (name === "arsenal") { loadArsenal(); }
  if (name === "forge") { loadForge(); }
  if (name === "coach") { loadCoach(); }
  if (name === "face") { initFace3D(); }
  if (name === "admin") {
    loadKeys(); loadImagesConfig(); loadWakeupConfig(); loadPlugins();
    loadAnt(); loadPrompts(); loadSettings();
  }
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
$("btn-conv").onclick = toggleConversation;
$("btn-asimov").onclick = toggleAsimov;
$("isac-send").onclick = sendIsac;
$("isac-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter") sendIsac();
});
$("brain-run").onclick = async () => {
  $("brain-run").textContent = "Réflexion…";
  await fetch("/api/brain/run", { method: "POST" });
  $("brain-run").textContent = "Forcer une passe";
  loadIsac();
};
$("face-input").onchange = (e) => e.target.files[0] && applyFacePhoto(e.target.files[0]);
$("face-hal").onclick = halFaceMe;
$("face-reset").onclick = () => location.reload();
if (window.bootstrap) {
  document.querySelectorAll('[data-bs-toggle="tooltip"]').forEach((el) =>
    new bootstrap.Tooltip(el));
}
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
$("master-send").onclick = sendMaster;
$("master-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter") sendMaster();
});
$("new-drawer-btn").onclick = createDrawer;
$("gallery-radio").onclick = galleryRadio;
$("slide-prev").onclick = () => showSlide(slideIdx - 1);
$("slide-next").onclick = () => showSlide(slideIdx + 1);
$("slide-toggle").onclick = () => {
  slidePlaying = !slidePlaying;
  $("slide-toggle").textContent = slidePlaying ? "Pause" : "Lecture";
};
$("bio-regen").onclick = () => loadBiography(true);
$("birth-replay").onclick = async () => {
  await fetch("/api/birth/replay", { method: "POST" });
  localStorage.setItem("hal_installed", "0");
  location.reload();
};
$("ant-run").onclick = async () => {
  $("ant-run").textContent = "La fourmi travaille…";
  const r = await (await fetch("/api/ant/run", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: "{}",
  })).json();
  $("ant-run").textContent = "Lancer une passe fourmi";
  if (r.error) alert("Fourmi : " + r.error);
  loadAnt();
};
$("ant-mode").onchange = async () => {
  await fetch("/api/ant/mode", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ mode: $("ant-mode").checked ? "experimental" : "base" }),
  });
};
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
$("ant-feedback-save").onclick = async () => {
  const t = $("ant-feedback").value.trim();
  if (!t) return;
  const r = await (await fetch("/api/ant/feedback", { method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({text: t})})).json();
  $("ant-feedback-status").textContent =
    r.ok ? "✅ la fourmi en tiendra compte à sa prochaine passe" :
    (r.error || "erreur");
  if (r.ok) $("ant-feedback").value = "";
};
$("keys-reload").onclick = async () => {
  await fetch("/api/keys/reload", { method: "POST" }); loadKeys();
};
$("keys-save").onclick = async () => {
  const t = $("keys-add").value.trim();
  if (!t) { $("keys-status").textContent = "colle au moins une clé"; return; }
  try {
    const r = await (await fetch("/api/keys", { method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({keys: t})})).json();
    $("keys-status").textContent = r.error ||
      `+${r.added} clé(s) — pool : ${r.total}`;
    if (!r.error) $("keys-add").value = "";
    loadKeys();
  } catch (e) { $("keys-status").textContent = "erreur : " + e; }
};
$("keys-setup-save").onclick = async () => {
  const t = $("keys-setup-text").value.trim();
  if (t) {
    await fetch("/api/keys", { method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({keys: t})}).catch(() => {});
  }
  localStorage.setItem("hal_keys_done", "1");
  $("keys-setup").classList.add("d-none");
};
$("keys-setup-later").onclick = () => {
  localStorage.setItem("hal_keys_done", "1");
  $("keys-setup").classList.add("d-none");
};
$("img-save").onclick = saveImagesConfig;
$("wakeup-save").onclick = saveWakeupConfig;
$("prompt-select").onchange = (e) => showPrompt(e.target.value);
$("prompt-save").onclick = savePrompt;
$("prompt-reset").onclick = resetPrompt;
$("set-save").onclick = saveSettings;
$("plugins-reload").onclick = async () => {
  await fetch("/api/plugins/reload", { method: "POST" }); loadPlugins();
};

function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }

bindBirthEscape();
bootSequence();
setInterval(refreshHealth, 30000);

/* ============================ CODEX (moteur g.od) ============================ */

async function loadCodex() {
  try {
    const s = await (await fetch("/api/codex")).json();
    const badge = $("codex-bootstrap");
    if (s.bootstrap === "validated") {
      badge.textContent = `Bootstrap validé — ${s.bootstrap_score}/10`;
      badge.className = "badge bg-success";
    } else {
      badge.textContent = "Bootstrap non validé";
      badge.className = "badge bg-warning text-dark";
    }
    const verses = s.verses || [];
    const readingsBy = {};
    (s.readings || []).forEach((r) => {
      (readingsBy[r.verse_idx] = readingsBy[r.verse_idx] || []).push(r);
    });
    $("codex-verses").innerHTML = verses.length
      ? verses.slice().reverse().map((v) => {
          const rs = readingsBy[v.idx] || [];
          const notes = rs.map((r) =>
            `<span class="badge bg-${r.hallucination ? "danger" : "dark"} me-1">${r.lens_lbl} ${r.avg}/10</span>`).join(" ");
          return `<div class="border-bottom pb-2 mb-2">
            <div class="fw-semibold">Verset n°${v.idx} — ${v.chapter}</div>
            <div>${esc(v.text)}</div>
            <div class="mt-1">${notes}</div>
          </div>`;
        }).join("")
      : "<div class='text-muted'>Le Codex est vide — lance le bootstrap puis « Écrire un verset ».</div>";
    $("codex-method").innerHTML =
      `<div class="fw-semibold mb-1">Règles méthodologiques</div>` +
      (s.rules || []).map((r) => `<div>• <b>${esc(r.name)}</b> — ${esc(r.desc)}</div>`).join("") +
      `<div class="fw-semibold mt-2 mb-1">Lentilles (${(s.lenses || []).length})</div>` +
      (s.lenses || []).map((l) => `<span class="badge bg-dark me-1 mb-1">${esc(l.lbl)}</span>`).join("");
    $("codex-findings").innerHTML = (s.findings || []).length
      ? s.findings.map((f) =>
          `<li class="list-group-item py-1"><span class="badge bg-${f.kind === "invention" ? "success" : f.kind === "bootstrap" ? "dark" : "primary"} me-1">${f.kind}</span> ${esc(f.text)}</li>`).join("")
      : "<li class='list-group-item py-1 text-muted'>Aucune découverte encore — les lectures à bon score en produiront.</li>";
  } catch (e) { $("codex-verses").textContent = "Erreur : " + e; }
}

function bindCodex() {
  [["codex-btn-bootstrap", "bootstrap"], ["codex-btn-write", "write"],
   ["codex-btn-read", "read"], ["codex-btn-evolve", "evolve"]].forEach(
    ([id, action]) => {
      $(id).onclick = async () => {
        await fetch("/api/codex/run", {method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({action})});
        setTimeout(loadCodex, 2500);
      };
    });
}
bindCodex();

/* ============================ ARSENAL (dépôts transformés) ============================ */

let arsenalTools = {};

async function loadArsenal() {
  try {
    const s = await (await fetch("/api/arsenal")).json();
    arsenalTools = s.tools || {};
    const sel = $("arsenal-tool");
    if (!sel.options.length) {
      Object.entries(arsenalTools).forEach(([k, doc]) => {
        const o = document.createElement("option");
        o.value = k; o.textContent = k;
        sel.appendChild(o);
      });
    }
    $("arsenal-tools-doc").innerHTML =
      Object.entries(arsenalTools).map(([k, doc]) =>
        `<div>• <b>${k}</b> — ${esc(doc)}</div>`).join("") +
      `<div class="mt-2">📚 ${s.artists} styles d'artistes · 🤖 agents : ${Object.keys(s.agents || {}).join(", ")}</div>`;
    const out = s.outputs || [];
    $("arsenal-outputs").innerHTML = out.length
      ? out.map((o) => {
          let detail = "";
          const p = o.payload || {};
          if (o.tool === "bulk_optimize") detail = esc((p.final || "").slice(0, 600));
          else if (o.tool === "svg_diaporama") detail = (p.frames || []).map((f) => f.svg).join("");
          else if (o.tool === "mega_style") detail = `<b>${esc(p.style || "")}</b> — ${esc((p.scenes || []).map((x) => x.titre).join(" · "))}`;
          else if (o.tool === "app_factory") detail = (p.apps || []).map((a) => `<b>${esc(a.nom)}</b> — ${esc(a.but)}`).join("<br>");
          else if (o.tool === "video_analyze") detail = `${esc(p.resume || "")}<br>Hooks : ${esc((p.hooks || []).join(" · "))}`;
          return `<div class="border-bottom pb-2 mb-2">
            <div class="fw-semibold">${o.tool} — ${esc(o.title)} <span class="text-muted">(${new Date(o.ts * 1000).toLocaleString()})</span></div>
            <div>${detail}</div>
          </div>`;
        }).join("")
      : "<div class='text-muted'>Aucune sortie encore — choisis un outil, un sujet, et lance.</div>";
  } catch (e) { $("arsenal-outputs").textContent = "Erreur : " + e; }
}

function bindArsenal() {
  $("arsenal-run").onclick = async () => {
    const tool = $("arsenal-tool").value || "mega_style";
    const subject = $("arsenal-subject").value.trim();
    if (!subject) { $("arsenal-subject").focus(); return; }
    const args = tool === "bulk_optimize" ? {text: subject}
      : tool === "video_analyze" ? {transcript: subject}
      : tool === "app_factory" ? {theme: subject, n: 3}
      : {subject, n: 5};
    await fetch("/api/arsenal/run", {method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({tool, args})});
    setTimeout(loadArsenal, 3000);
  };
}
bindArsenal();

/* ============================ FORGE (repo → outil) ============================ */

async function loadForge() {
  try {
    const s = await (await fetch("/api/forge")).json();
    $("forge-tools").innerHTML = (s.tools || []).length
      ? s.tools.map((t) =>
          `<li class="list-group-item py-1">
             <b>${t.name}</b> <span class="text-muted">(${t.owner}/${t.repo})</span><br>
             ${esc(t.doc)} <span class="badge bg-dark">champ : ${t.field}</span>
           </li>`).join("")
      : "<li class='list-group-item py-1 text-muted'>Aucun outil forgé — colle l'URL d'un dépôt et forgé-le.</li>";
    $("forge-outputs").innerHTML = (s.outputs || []).length
      ? s.outputs.map((o) =>
          `<div class="border-bottom pb-2 mb-2">
             <div class="fw-semibold">${o.tool} <span class="text-muted">(${new Date(o.ts * 1000).toLocaleString()})</span></div>
             <div class="text-muted small">▸ ${esc((o.input || "").slice(0, 140))}</div>
             <div>${esc((o.output || "").slice(0, 700))}</div>
           </div>`).join("")
      : "<div class='text-muted'>Aucune sortie encore.</div>";
  } catch (e) { $("forge-outputs").textContent = "Erreur : " + e; }
}

function bindForge() {
  $("forge-go").onclick = async () => {
    const url = $("forge-url").value.trim();
    if (!url.includes("github.com")) { $("forge-url").focus(); return; }
    await fetch("/api/forge", {method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({url, note: $("forge-note").value.trim()})});
    setTimeout(loadForge, 8000);
  };
}
bindForge();

/* ============================ COACH + GRAPHIQUES + NEWS ============================ */

let halChart = null;

function addCoachBubble(role, text) {
  const box = $("coach-box");
  const div = document.createElement("div");
  div.className = `msg ${role === "user" ? "user" : "assistant"}`;
  div.innerHTML = `<b>${role === "user" ? "Toi" : "HAL coach"}</b> — ${esc(text)}`;
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
}

async function loadCoach() {
  try {
    const s = await (await fetch("/api/coach")).json();
    const box = $("coach-box");
    box.innerHTML = "";
    (s.entries || []).forEach((e) => {
      if (e.role === "user") addCoachBubble("user", e.text);
      else if (e.json) {
        const j = e.json;
        addCoachBubble("ia",
          `${j.observation || ""} ${j.conseil ? "💡 " + j.conseil : ""} ${j.question ? "❓ " + j.question : ""} ${j.stress != null ? `(stress ${j.stress}/10)` : ""}`);
      } else addCoachBubble("ia", e.text);
    });
    const charts = (await (await fetch("/api/chart")).json()).charts || [];
    $("chart-history").innerHTML = charts.map((c) =>
      `<div>• <b>${esc(c.title)}</b> (${c.type}) — ${esc(c.insight || "")}</div>`).join("");
    if (charts.length && !halChart) renderChart(charts[0]);
    const settings = (s.entries || []).filter((e) => e.json && e.json.reglage && e.json.reglage.key);
    $("coach-settings").innerHTML = settings.length
      ? settings.map((e) => {
          const r = e.json.reglage;
          return `<li class="list-group-item py-1"><code>${esc(r.key)}</code> → <b>${esc(String(r.value))}</b> <span class="text-muted">(${esc(r.pourquoi || "")})</span></li>`;
        }).join("")
      : "<li class='list-group-item py-1 text-muted'>Aucune suggestion pour l'instant.</li>";
  } catch (e) { $("coach-box").innerHTML = "Erreur : " + e; }
}

function renderChart(spec) {
  $("chart-insight").textContent = `${spec.title} — ${spec.insight || ""}`;
  const ctx = $("chart-canvas").getContext("2d");
  if (halChart) halChart.destroy();
  const dark = {backgroundColor: "rgba(13,43,22,.75)", borderColor: "#0d2b16"};
  halChart = new Chart(ctx, {
    type: spec.type === "pie" ? "pie" : (spec.type === "line" ? "line" : "bar"),
    data: {labels: spec.labels, datasets: [{label: spec.title, data: spec.data, ...dark}]},
    options: {responsive: true, plugins: {legend: {display: spec.type === "pie"}}}
  });
}

function bindCoach() {
  $("coach-send").onclick = sendCoach;
  $("coach-input").onkeydown = (e) => { if (e.key === "Enter") sendCoach(); };
  $("coach-pass").onclick = async () => {
    addCoachBubble("ia", "J'analyse ton activité récente…");
    await fetch("/api/coach/pass", {method: "POST"});
    setTimeout(loadCoach, 6000);
  };
  $("chart-new").onclick = async () => {
    $("chart-insight").textContent = "Je choisis le graphique le plus parlant…";
    await fetch("/api/chart", {method: "POST"});
    setTimeout(async () => {
      const c = (await (await fetch("/api/chart")).json()).charts || [];
      if (c.length) renderChart(c[0]);
    }, 8000);
  };
  $("news-go").onclick = loadNews;
  $("news-query").onkeydown = (e) => { if (e.key === "Enter") loadNews(); };
  $("sources-digest").onclick = async () => {
    await fetch("/api/sources/digest", {method: "POST"});
    setTimeout(loadSources, 12000);
  };
  loadSources();
}

async function loadSources() {
  const el = $("sources-list");
  if (!el) return;
  try {
    const s = await (await fetch("/api/sources")).json();
    el.innerHTML = Object.entries(s.sources || {}).map(([k, v]) => {
      const last = s.last_call && s.last_call[k] != null
        ? ` <span class="text-muted">(il y a ${Math.round(s.last_call[k])} s)</span>` : "";
      return `<li class="mb-1"><strong>${esc(k)}</strong> — ${esc(v)}${last}</li>`;
    }).join("") || "<li class='text-muted'>Aucune source.</li>";
  } catch (e) { el.innerHTML = `<li class='text-danger'>Erreur : ${e}</li>`; }
}

async function sendCoach() {
  const t = $("coach-input").value.trim();
  if (!t) return;
  $("coach-input").value = "";
  addCoachBubble("user", t);
  try {
    const r = await (await fetch("/api/coach", {method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({text: t})})).json();
    addCoachBubble("ia", r.reply || r.error || "…");
  } catch (e) { addCoachBubble("ia", "Erreur : " + e); }
}

async function loadNews() {
  const q = $("news-query").value.trim() || "intelligence artificielle";
  $("news-list").innerHTML = "<li>Chargement…</li>";
  try {
    const s = await (await fetch(`/api/news?query=${encodeURIComponent(q)}`)).json();
    $("news-list").innerHTML = (s.items || []).map((i) =>
      `<li class="mb-1"><a href="${i.link}" target="_blank" rel="noopener">${esc(i.title)}</a> <span class="text-muted">— ${esc(i.source)}</span></li>`).join("")
      || "<li class='text-muted'>Aucun résultat.</li>";
  } catch (e) { $("news-list").innerHTML = `<li class='text-danger'>Erreur : ${e}</li>`; }
}
bindCoach();
