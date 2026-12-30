(() => {
  "use strict";

  const STAGES = [
    { step: 1, title: "Locate game" },
    { step: 2, title: "Build dependencies" },
    { step: 3, title: "Runtime DLL" },
    { step: 4, title: "vkd3d + Unicorn" },
    { step: 5, title: "Python environment" },
    { step: 6, title: "Bootstrap runtime" },
    { step: 7, title: "Dump image" },
    { step: 8, title: "Lift + compile" },
    { step: 9, title: "Link runtime" },
  ];

  const state = {
    server: null,
    screen: "home",
    menuIndex: 0,
    validation: null,
    validating: false,
    validateTimer: null,
    job: null,
    jobEventSource: null,
    jobLogLines: [],
    jobLastRender: 0,
    elapsedTimer: null,
    pollTimer: null,
    currentLogName: "setup",
    draftSetup: null,
    draftPlay: null,
    saveDirty: false,
    busy: false,
  };

  const $ = (id) => document.getElementById(id);
  const screens = ["home", "setup", "progress", "settings", "logs", "playing"];

  function showScreen(name) {
    state.screen = name;
    for (const s of screens) {
      const el = $(`screen-${s}`);
      if (el) el.hidden = s !== name;
    }
    if (name !== "playing") stopGamePolling();
    if (name === "playing") startGamePolling();
    if (name === "logs") refreshLog();
    if (name === "home") renderHome();
    window.scrollTo({ top: 0, behavior: "auto" });
  }

  function toast(msg, kind) {
    const wrap = $("toastWrap");
    const el = document.createElement("div");
    el.className = "toast" + (kind === "bad" ? " bad" : "");
    el.textContent = msg;
    wrap.appendChild(el);
    setTimeout(() => { el.remove(); }, 3200);
  }

  function setText(id, value) {
    const el = $(id);
    if (el) el.textContent = value == null ? "" : String(value);
  }

  async function api(path, body) {
    const opts = { headers: { "Accept": "application/json" } };
    if (body !== undefined) {
      opts.method = "POST";
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const res = await fetch(path, opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = new Error(data && data.error ? data.error : `Request failed (${res.status})`);
      err.data = data;
      err.status = res.status;
      throw err;
    }
    return data;
  }

  async function loadState() {
    const data = await api("/api/state");
    state.server = data;
    if (!state.draftSetup) state.draftSetup = JSON.parse(JSON.stringify(data.config.setup));
    if (!state.draftPlay) state.draftPlay = JSON.parse(JSON.stringify(data.config.play));
    renderAll();
    return data;
  }

  function renderAll() {
    renderTop();
    renderHome();
    renderSetup();
    renderSettings();
    renderPlaying();
  }

  function renderTop() {
    if (!state.server) return;
    setText("pillOs", `${state.server.os || "LOCAL"} ${state.server.arch || ""}`.trim());
    const pill = $("pillStatus");
    const d = state.server.derived || {};
    const job = state.server.job;
    const game = state.server.game;
    pill.classList.remove("ok", "warn", "bad");
    if (job && job.state === "running") {
      pill.textContent = "BUILDING";
      pill.classList.add("warn");
    } else if (game && game.running) {
      pill.textContent = "RUNNING";
      pill.classList.add("ok");
    } else if (d.readyToPlay) {
      pill.textContent = "READY";
      pill.classList.add("ok");
    } else {
      pill.textContent = "SETUP NEEDED";
      pill.classList.add("warn");
    }
  }

  function renderHome() {
    if (!state.server) return;
    const d = state.server.derived || {};
    const cfg = state.server.config || {};
    const addons = d.addons || {};
    const rt = d.runtime || {};

    setText("statusGame", d.linkedGameDir || cfg.gamePath || "Not selected");
    const gameVal = $("statusGame");
    gameVal.className = "status-value mono" + (d.linkedGameDir ? "" : " warn");

    let rtText = "Not built";
    let rtClass = "bad";
    if (rt.blurrt && rt.mode === "interp") { rtText = "Built (interpreter only)"; rtClass = "warn"; }
    else if (rt.blurrt) { rtText = "Built (lifted)"; rtClass = "ok"; }
    const rtEl = $("statusRuntime");
    rtEl.textContent = rtText;
    rtEl.className = "status-value " + rtClass;

    const wg = $("statusWebGPU");
    wg.textContent = addons.wgslpack ? "Ready" : "Missing";
    wg.className = "status-value " + (addons.wgslpack ? "ok" : "warn");

    const sh = $("statusShaders");
    sh.textContent = addons.shadercache ? "Ready" : "Optional / missing";
    sh.className = "status-value " + (addons.shadercache ? "ok" : "warn");

    const warnings = $("homeWarnings");
    warnings.replaceChildren();
    for (const w of (state.server.warnings || [])) {
      const div = document.createElement("div");
      div.className = "warning" + (/unsupported|error|failed|missing/i.test(w) && !/fallback|optional/i.test(w) ? "" : "");
      if (/slideshow|changed since|fallback|optional/i.test(w)) div.className = "warning";
      if (/unsupported|failed|error/i.test(w) && !/fallback/i.test(w)) div.className = "warning danger";
      div.textContent = w;
      warnings.appendChild(div);
    }

    const menuPlaySub = $("menuPlaySub");
    if (d.readyToPlay) {
      menuPlaySub.textContent = gameRunning() ? "Game is running — open playing screen" : "Start the game in your browser";
    } else {
      menuPlaySub.textContent = d.readyReason || "Run setup first";
    }

    const buildWgsl = $("btnBuildWgsl");
    const buildShaders = $("btnBuildShaders");
    const canBuildAddons = !!rt.setupDone && !!addons.runtimeDump && !jobRunning() && !gameRunning();
    buildWgsl.hidden = !(canBuildAddons && !addons.wgslpack);
    buildShaders.hidden = !(canBuildAddons && !addons.shadercache);

    syncMenuSelection();
  }

  function jobRunning() {
    return !!(state.server && state.server.job && state.server.job.state === "running");
  }
  function gameRunning() {
    return !!(state.server && state.server.game && state.server.game.running);
  }

  function syncMenuSelection() {
    const items = Array.from(document.querySelectorAll(".menu-item"));
    items.forEach((item, idx) => {
      const selected = idx === state.menuIndex;
      item.classList.toggle("is-selected", selected);
      item.setAttribute("aria-selected", selected ? "true" : "false");
      item.tabIndex = selected ? 0 : -1;
      const action = item.dataset.action;
      if (action === "play" && state.server) {
        const ready = !!(state.server.derived && state.server.derived.readyToPlay);
        item.classList.toggle("is-disabled-look", !ready && !gameRunning());
      }
    });
  }

  function moveMenu(delta) {
    const items = document.querySelectorAll(".menu-item");
    if (!items.length) return;
    state.menuIndex = (state.menuIndex + delta + items.length) % items.length;
    syncMenuSelection();
    items[state.menuIndex].focus();
  }

  async function activateMenu(action) {
    if (action === "play") return handlePlay();
    if (action === "setup") return openSetup();
    if (action === "settings") return openSettings();
    if (action === "logs") return showScreen("logs");
    if (action === "quit") return handleQuit();
  }

  async function handlePlay() {
    await loadState();
    if (gameRunning()) { showScreen("playing"); return; }
    const d = state.server.derived || {};
    if (jobRunning()) { openProgressForCurrentJob(); return; }
    if (!d.readyToPlay) {
      openSetup();
      toast(d.readyReason || "Run Setup first.");
      return;
    }
    await startGame();
  }

  function openSetup() {
    if (!state.server) return;
    state.draftSetup = JSON.parse(JSON.stringify(state.server.config.setup));
    renderSetup();
    showScreen("setup");
    scheduleValidation();
  }

  function openSettings() {
    if (!state.server) return;
    state.draftPlay = JSON.parse(JSON.stringify(state.server.config.play));
    state.saveDirty = false;
    renderSettings();
    showScreen("settings");
  }

  function openProgressForCurrentJob() {
    renderProgress();
    showScreen("progress");
    attachJobEvents();
  }

  function renderSetup() {
    if (!state.server) return;
    const cfg = state.server.config;
    const d = cfg.setup;
    const gameInput = $("gamePathInput");
    const crtInput = $("crtPathInput");
    if (document.activeElement !== gameInput) gameInput.value = cfg.gamePath || "";
    if (document.activeElement !== crtInput) crtInput.value = cfg.crtPath || "";

    $("optWebgpu").checked = !!d.webgpu;
    $("optShaders").checked = !!d.shaders;
    $("optShaders").disabled = !!d.webgpu;
    $("optInstallDeps").checked = !!d.installDeps;
    $("optInterpOnly").checked = !!d.interpOnly;
    $("optForce").checked = !!d.force;
    $("optJobs").value = d.jobs == null ? "" : String(d.jobs);

    const active = jobRunning();
    $("btnStartSetup").disabled = active || state.validating || !(state.validation && state.validation.ok);
    $("btnStartSetup").textContent = (state.server.derived && state.server.derived.runtime && state.server.derived.runtime.blurrt) ? "REBUILD / APPLY OPTIONS" : "INSTALL BLUR-WEB";

    const summary = $("setupSummary");
    const v = state.validation;
    if (active) {
      summary.textContent = "Setup is already running.";
    } else if (!v) {
      summary.textContent = "Select a game folder to continue.";
    } else if (v.ok) {
      const parts = [];
      parts.push(`Game: ${v.gamePath}`);
      parts.push(`Runtime: ${v.crt && v.crt.effectivePath ? v.crt.effectivePath : "auto"}`);
      const opts = [];
      if (d.webgpu) opts.push("WebGPU pack");
      else if (d.shaders) opts.push("shader cache");
      if (d.interpOnly) opts.push("interpreter only");
      if (d.force) opts.push("--force");
      if (!d.installDeps) opts.push("--skip-deps");
      parts.push(`Options: ${opts.length ? opts.join(", ") : "default"}`);
      summary.textContent = parts.join(" · ");
    } else {
      summary.textContent = "Fix the issues above before installing.";
    }

    renderValidationCard();
  }

  function renderValidationCard() {
    const card = $("gameValidation");
    card.className = "validation-card";
    const title = card.querySelector(".validation-title");
    const body = card.querySelector(".validation-body");
    title.textContent = "";
    body.textContent = "";

    if (state.validating) {
      card.classList.add("warn");
      title.textContent = "Checking game files…";
      body.textContent = "Looking for Blur.exe and the VC++ runtime.";
      return;
    }
    const v = state.validation;
    if (!v) {
      title.textContent = "No game selected yet";
      body.textContent = `Unzip your Blur game ZIP next to Blur Launcher.app (${state.server.repoRoot}) to pick it automatically, or click Browse… to choose it.`;
      return;
    }
    if (v.ok) card.classList.add("ok");
    else card.classList.add("bad");

    if (v.ok) {
      title.textContent = v.hashMatches ? "Blur.exe found — supported retail build" : "Blur.exe found (forced / unverified)";
    } else {
      title.textContent = "Game files need attention";
    }
    const lines = [];
    if (state.server.derived && state.server.derived.autoDetectedGame) lines.push("Auto-detected next to launcher.");
    if (v.exePath) lines.push(`Blur.exe: ${v.exePath}`);
    if (v.exeSha256) lines.push(`SHA-256: ${v.exeSha256}`);
    if (v.expectedSha256) lines.push(`Expected: ${v.expectedSha256}`);
    lines.push(`Cache folder: ${v.cachePresent ? "present" : "missing"}`);
    lines.push(`Cinematics: ${v.movieCount ?? 0}/${v.expectedMovies ?? 31} .bik files`);
    if (v.crt) {
      if (v.crt.effectivePath) lines.push(`Runtime: ${v.crt.effectivePath} (${v.crt.source || "selected"})`);
      else lines.push("Runtime: not found");
    }
    for (const w of (v.warnings || [])) lines.push(`Warning: ${w}`);
    for (const b of (v.blocking || [])) lines.push(`Problem: ${b}`);
    body.textContent = lines.join("\n");
  }

  function scheduleValidation() {
    clearTimeout(state.validateTimer);
    state.validateTimer = setTimeout(runValidation, 250);
  }

  async function runValidation() {
    if (!state.server) return;
    const path = $("gamePathInput").value.trim();
    const crtPath = $("crtPathInput").value.trim() || null;
    const force = $("optForce").checked;
    if (!path) {
      state.validation = null;
      state.validating = false;
      renderSetup();
      return;
    }
    state.validating = true;
    renderSetup();
    try {
      const v = await api("/api/validate-game", { path, crtPath, force });
      // only apply if inputs still match
      if ($("gamePathInput").value.trim() !== path) return;
      state.validation = v;
    } catch (e) {
      state.validation = { ok: false, blocking: [e.message], warnings: [], crt: {} };
    } finally {
      state.validating = false;
      renderSetup();
    }
  }

  function collectSetupDraft() {
    const jobsRaw = $("optJobs").value.trim();
    return {
      webgpu: $("optWebgpu").checked,
      shaders: $("optShaders").checked,
      installDeps: $("optInstallDeps").checked,
      interpOnly: $("optInterpOnly").checked,
      force: $("optForce").checked,
      jobs: jobsRaw ? Math.max(1, Math.min(256, parseInt(jobsRaw, 10) || 0)) || null : null,
    };
  }

  async function startSetup(kind) {
    try {
      $("setupActionError").textContent = "";
      const setup = collectSetupDraft();
      const body = {
        gamePath: $("gamePathInput").value.trim(),
        crtPath: $("crtPathInput").value.trim() || null,
        setup,
      };
      await api("/api/config", body);
      await loadState();
      // run validation server-side by starting job
      const res = await api("/api/job/start", { kind: kind || "setup" });
      state.server.job = res.job;
      state.jobLogLines = [];
      renderAll();
      openProgressForCurrentJob();
    } catch (e) {
      const blocking = e.data && e.data.blocking;
      if (blocking && blocking.length) {
        $("setupActionError").textContent = blocking.join("\n");
      } else {
        $("setupActionError").textContent = e.message || String(e);
      }
      toast(e.message || "Could not start setup.", "bad");
    }
  }

  function renderProgress() {
    const rail = $("stageRail");
    if (!rail.children.length) {
      for (const s of STAGES) {
        const item = document.createElement("div");
        item.className = "stage-item";
        item.dataset.step = String(s.step);
        const num = document.createElement("div");
        num.className = "stage-num";
        num.textContent = String(s.step).padStart(2, "0");
        const name = document.createElement("div");
        name.className = "stage-name";
        name.textContent = s.title;
        item.appendChild(num);
        item.appendChild(name);
        rail.appendChild(item);
      }
    }

    const job = (state.server && state.server.job) || state.job || { state: "idle" };
    setText("progressEyebrow", job.kind === "wgsl" ? "ADD-ON" : job.kind === "shaders" ? "ADD-ON" : "BUILDING");
    setText("progressTitle", job.kind === "wgsl" ? "BUILDING WEBGPU PACK" : job.kind === "shaders" ? "BUILDING SHADER CACHE" : "INSTALLING BLUR-WEB");
    updateProgressStage(job.stage || null, job.state);

    const running = job.state === "running";
    $("btnCancelJob").hidden = !running;
    $("btnProgressRetry").hidden = running;
    $("btnProgressPlay").hidden = !(job.state === "done" && state.server && state.server.derived && state.server.derived.readyToPlay);
    $("btnProgressLogs").hidden = running;
    $("btnProgressHome").hidden = running;

    renderResult(job);
    renderJobLog();
    updateElapsed();
  }

  function updateProgressStage(stage, jobState) {
    const items = Array.from(document.querySelectorAll(".stage-item"));
    let activeStep = 0;
    if (stage && stage.step) activeStep = stage.step;
    else if (jobState === "done") activeStep = 9;
    items.forEach((item) => {
      const step = parseInt(item.dataset.step || "0", 10);
      item.classList.toggle("is-active", jobState === "running" && step === activeStep);
      item.classList.toggle("is-done", step < activeStep || (jobState === "done" && step <= 9));
    });
    const pct = jobState === "done" ? 100 : Math.max(0, Math.min(100, ((activeStep - (jobState === "running" ? 0.5 : 0)) / 9) * 100));
    $("progressBarFill").style.width = pct + "%";
    if (stage && stage.title) setText("progressStage", stage.title);
    else if (jobState === "done") setText("progressStage", "Complete");
    else if (jobState === "failed") setText("progressStage", "Failed");
    else if (jobState === "canceled") setText("progressStage", "Canceled");
    else setText("progressStage", "Starting…");
  }

  function updateElapsed() {
    const job = (state.server && state.server.job) || state.job;
    if (!job || !job.startedAt) { setText("progressElapsed", "00:00"); return; }
    const end = job.endedAt || (Date.now() / 1000);
    const sec = Math.max(0, Math.floor(end - job.startedAt));
    const mm = String(Math.floor(sec / 60)).padStart(2, "0");
    const ss = String(sec % 60).padStart(2, "0");
    setText("progressElapsed", `${mm}:${ss}`);
  }

  function renderResult(job) {
    const wrap = $("progressResult");
    wrap.replaceChildren();
    if (!job || job.state === "running" || !job.state) return;
    const card = document.createElement("div");
    card.className = "result-card";
    const title = document.createElement("div");
    title.className = "result-title";
    const body = document.createElement("div");
    body.className = "result-body";

    if (job.state === "done") {
      title.classList.add("ok");
      title.textContent = "READY";
      const lines = ["Build finished successfully."];
      // addon missing warnings
      const d = state.server && state.server.derived;
      if (d && job.kind === "setup") {
        if (state.server.config.setup.webgpu && !d.addons.wgslpack) lines.push("WebGPU pack is still missing. The game can fall back to WebGL2, or retry the WebGPU build.");
        if (!d.runtime || !d.runtime.blurrt) lines.push("The runtime binary was not found after setup.");
      }
      body.textContent = lines.join("\n");
    } else if (job.state === "canceled") {
      title.classList.add("warn");
      title.textContent = "STOPPED";
      body.textContent = "Setup was stopped. Completed stages are kept. Click Retry setup to continue.";
    } else {
      title.classList.add("bad");
      title.textContent = "BUILD FAILED";
      const tail = state.jobLogLines.slice(-8).map((x) => x.line).join("\n");
      const hint = diagnoseFailure(state.jobLogLines);
      body.textContent = (job.error || "The setup script exited with an error.") + (hint ? "\n\nHint: " + hint : "") + (tail ? "\n\nLast lines:\n" + tail : "");
    }
    card.appendChild(title);
    card.appendChild(body);
    wrap.appendChild(card);
  }

  function diagnoseFailure(lines) {
    const text = lines.map((l) => l.line).join("\n");
    const rules = [
      [/different build of Blur\.exe/i, "Unsupported Blur.exe build. Use the retail copy or enable Advanced → Allow unsupported version."],
      [/msvcr90\.dll.*not found|not found.*msvcr90/i, "Add msvcr90.dll or vcredist_x86.exe in Setup → Game files."],
      [/no compiler|xcode-select/i, "Install Xcode Command Line Tools (xcode-select --install), then retry."],
      [/Homebrew is needed/i, "Install Homebrew from https://brew.sh, then retry."],
      [/no working python3|Bad CPU type/i, "Install Python 3 (for example: brew install python), then retry."],
      [/checksum mismatch/i, "Download/checksum problem. Retry setup."],
      [/could not dump|vp[0-9]/i, "Image dump failed; check logs for dump details."],
    ];
    for (const [re, hint] of rules) {
      if (re.test(text)) return hint;
    }
    return "See the log above and Logs.";
  }

  function renderJobLog() {
    const view = $("jobLog");
    const follow = $("followLog").checked;
    const wasNearBottom = (view.scrollHeight - view.scrollTop - view.clientHeight) < 40;
    view.replaceChildren();
    const frag = document.createDocumentFragment();
    for (const item of state.jobLogLines.slice(-2000)) {
      const line = document.createElement("div");
      line.className = "log-line " + classifyLogLine(item.line, item.type);
      if (item.source && item.source !== "setup" && item.source !== "launcher") {
        const src = document.createElement("span");
        src.className = "log-src";
        src.textContent = `[${item.source}]`;
        line.appendChild(src);
      }
      line.appendChild(document.createTextNode(item.line));
      frag.appendChild(line);
    }
    view.appendChild(frag);
    if (follow && wasNearBottom || follow && state.jobLogLines.length < 5) {
      view.scrollTop = view.scrollHeight;
    }
  }

  function classifyLogLine(line, type) {
    if (type === "stage") return "stage";
    if (/^error:|failed|fatal/i.test(line)) return "err";
    if (/warning:|warn|note:/i.test(line)) return "warn";
    if (/^==>/.test(line) || /Done\./.test(line)) return "stage";
    return "";
  }

  function appendJobEvent(ev) {
    if (ev.type === "log") {
      state.jobLogLines.push({ line: ev.line || "", source: ev.source || "" });
      if (state.jobLogLines.length > 2500) state.jobLogLines = state.jobLogLines.slice(-2000);
      scheduleJobLogRender();
    } else if (ev.type === "stage") {
      if (state.server && state.server.job) state.server.job.stage = { step: ev.step, total: ev.total, title: ev.title };
      if (state.job) state.job.stage = { step: ev.step, total: ev.total, title: ev.title };
      state.jobLogLines.push({ line: `==> ${ev.title}`, source: "stage", type: "stage" });
      scheduleJobLogRender();
      renderProgress();
    } else if (ev.type === "done") {
      if (state.server && state.server.job) {
        state.server.job.state = ev.canceled ? "canceled" : (ev.ok ? "done" : "failed");
        state.server.job.exitCode = ev.exitCode;
        state.server.job.endedAt = Date.now() / 1000;
      }
      if (state.job) {
        state.job.state = ev.canceled ? "canceled" : (ev.ok ? "done" : "failed");
        state.job.exitCode = ev.exitCode;
        state.job.endedAt = Date.now() / 1000;
      }
      closeJobEvents();
      loadState().then(() => { renderProgress(); renderHome(); }).catch(() => { renderProgress(); });
    } else if (ev.type === "snapshot") {
      state.job = ev.job;
      if (state.server) state.server.job = ev.job;
      renderProgress();
    }
  }

  function scheduleJobLogRender() {
    const now = Date.now();
    if (now - state.jobLastRender < 80) return;
    state.jobLastRender = now;
    renderJobLog();
    updateElapsed();
  }

  function attachJobEvents() {
    closeJobEvents();
    if (!(state.server && state.server.job)) {
      // maybe show last state
      renderProgress();
      return;
    }
    state.job = state.server.job;
    state.jobLogLines = [];
    renderProgress();
    startElapsedTimer();
    const es = new EventSource("/api/job/events");
    state.jobEventSource = es;
    es.onmessage = (e) => {
      try {
        const ev = JSON.parse(e.data);
        appendJobEvent(ev);
      } catch {}
    };
    es.onerror = () => {
      // If job ended, close; otherwise browser will retry.
      if (state.job && state.job.state !== "running") closeJobEvents();
    };
  }

  function closeJobEvents() {
    if (state.jobEventSource) {
      try { state.jobEventSource.close(); } catch {}
      state.jobEventSource = null;
    }
    stopElapsedTimer();
  }

  function startElapsedTimer() {
    stopElapsedTimer();
    state.elapsedTimer = setInterval(updateElapsed, 1000);
  }
  function stopElapsedTimer() {
    if (state.elapsedTimer) { clearInterval(state.elapsedTimer); state.elapsedTimer = null; }
  }

  async function cancelJob() {
    const ok = await confirmModal("Stop setup?", "Stop the running setup? Completed stages are kept, and you can run Setup again to continue.", "Stop setup");
    if (!ok) return;
    try {
      await api("/api/job/cancel", {});
      toast("Stopping setup…");
    } catch (e) {
      toast(e.message || "Could not stop setup.", "bad");
    }
  }

  async function startAddon(kind) {
    try {
      const res = await api("/api/job/start", { kind });
      state.server.job = res.job;
      state.jobLogLines = [];
      renderAll();
      openProgressForCurrentJob();
    } catch (e) {
      toast(e.message || "Could not start build.", "bad");
    }
  }

  async function startGame() {
    let gameWindow = null;
    try {
      gameWindow = window.open("", "_blank");
      if (gameWindow) {
        try { gameWindow.opener = null; gameWindow.document.title = "Blur"; gameWindow.document.body.textContent = "Starting Blur…"; } catch {}
      }
    } catch {}
    try {
      setBusy(true);
      const res = await api("/api/game/start", {});
      const url = res.url;
      if (gameWindow) {
        try { gameWindow.location.href = url; } catch { window.open(url, "_blank"); }
      } else {
        // popup blocked
      }
      await loadState();
      state.server.game = res.game || state.server.game;
      renderPlaying(res.warnings || []);
      showScreen("playing");
      toast("Game starting.");
    } catch (e) {
      if (gameWindow) { try { gameWindow.close(); } catch {} }
      toast(e.message || "Could not start the game.", "bad");
      await loadState().catch(() => {});
    } finally {
      setBusy(false);
    }
  }

  async function stopGame() {
    try {
      await api("/api/game/stop", {});
      await loadState();
      renderPlaying();
      toast("Game stopped.");
    } catch (e) {
      toast(e.message || "Could not stop the game.", "bad");
    }
  }

  function renderPlaying(extraWarnings) {
    if (!state.server) return;
    const g = state.server.game || {};
    const url = g.url || "";
    setText("playingUrl", url || (g.running ? "Starting…" : "Not running"));
    const a = $("btnOpenGame");
    a.href = url || "#";
    a.classList.toggle("btn-disabled", !url);
    a.setAttribute("aria-disabled", url ? "false" : "true");

    const warnWrap = $("playingWarnings");
    warnWrap.replaceChildren();
    const warnings = (extraWarnings && extraWarnings.length ? extraWarnings : (g.warnings || []));
    for (const w of warnings) {
      const div = document.createElement("div");
      div.className = "warning";
      div.textContent = w;
      warnWrap.appendChild(div);
    }

    const result = $("playingResult");
    result.replaceChildren();
    $("btnStopGame").hidden = !g.running;
    $("btnPlayAgain").hidden = !!g.running;
    $("btnPlayingHome").hidden = !!g.running;
    if (!g.running && (g.exitCode !== null || g.error)) {
      const card = document.createElement("div");
      card.className = "result-card";
      const title = document.createElement("div");
      title.className = "result-title " + (g.exitCode === 0 ? "ok" : "warn");
      title.textContent = g.exitCode === 0 ? "GAME STOPPED" : "GAME EXITED";
      const body = document.createElement("div");
      body.className = "result-body";
      body.textContent = g.error ? g.error : `Exit code: ${g.exitCode}`;
      card.appendChild(title);
      card.appendChild(body);
      result.appendChild(card);
      setText("playingTitle", "SESSION ENDED");
    } else {
      setText("playingTitle", g.running ? "BLUR IS RUNNING" : "READY TO PLAY");
    }
  }

  function startGamePolling() {
    stopGamePolling();
    state.pollTimer = setInterval(async () => {
      if (state.screen !== "playing") return;
      try {
        const st = await api("/api/state");
        state.server = st;
        renderTop();
        renderPlaying();
        if (!st.game.running && $("btnPlayAgain").hidden === false) {
          // stopped
        }
      } catch {}
    }, 2000);
  }
  function stopGamePolling() {
    if (state.pollTimer) { clearInterval(state.pollTimer); state.pollTimer = null; }
  }

  function renderSettings() {
    if (!state.server) return;
    const play = state.draftPlay || state.server.config.play;
    $("settingPlayerName").value = play.playerName || "";
    $("settingHud").checked = !!play.hud;
    $("settingLan").checked = !!play.lan;
    $("settingShare").checked = !!play.share;
    $("settingPort").value = String(play.port || 8765);
    syncRendererSeg(play.renderer || "webgpu");
    $("settingsStatus").textContent = state.saveDirty ? "Unsaved changes." : "Settings saved locally.";
  }

  function syncRendererSeg(renderer) {
    document.querySelectorAll("#rendererSeg .seg-btn").forEach((btn) => {
      btn.classList.toggle("is-active", btn.dataset.renderer === renderer);
    });
    const help = $("rendererHelp");
    const hasPack = !!(state.server && state.server.derived && state.server.derived.addons && state.server.derived.addons.wgslpack);
    if (renderer === "webgpu" && !hasPack) {
      help.textContent = "WebGPU needs the WGSL pack. It is not built yet, so the game page will fall back to WebGL2 until you build it in Setup.";
    } else {
      help.textContent = "WebGPU needs the WGSL pack. If it is missing, the game page falls back to WebGL2.";
    }
  }

  function collectPlayDraft() {
    const renderer = document.querySelector("#rendererSeg .seg-btn.is-active")?.dataset.renderer || "webgpu";
    return {
      playerName: $("settingPlayerName").value.trim(),
      renderer,
      hud: $("settingHud").checked,
      lan: $("settingLan").checked,
      share: $("settingShare").checked,
      port: Math.max(1024, Math.min(65535, parseInt($("settingPort").value, 10) || 8765)),
    };
  }

  async function saveSettings() {
    try {
      const play = collectPlayDraft();
      await api("/api/config", { play });
      state.draftPlay = play;
      state.saveDirty = false;
      await loadState();
      renderSettings();
      toast("Settings saved.");
    } catch (e) {
      toast(e.message || "Could not save settings.", "bad");
    }
  }

  async function refreshLog() {
    const name = state.currentLogName || "setup";
    try {
      const res = await api(`/api/log?name=${encodeURIComponent(name)}&tail=800`);
      const pre = $("logOutput");
      const lines = res.lines || [];
      pre.textContent = lines.length ? lines.join("\n") : "No log yet.";
    } catch (e) {
      $("logOutput").textContent = e.message || "Could not load log.";
    }
  }

  async function copyLog() {
    const text = $("logOutput").textContent || "";
    try {
      await navigator.clipboard.writeText(text);
      toast("Log copied.");
    } catch {
      toast("Could not copy log.", "bad");
    }
  }

  function setBusy(busy) {
    state.busy = busy;
    document.body.style.cursor = busy ? "progress" : "";
  }

  function confirmModal(title, body, okText) {
    return new Promise((resolve) => {
      const modal = $("modal");
      $("modalTitle").textContent = title;
      $("modalBody").textContent = body;
      $("modalOk").textContent = okText || "Continue";
      modal.hidden = false;
      const cleanup = (val) => {
        modal.hidden = true;
        $("modalCancel").onclick = null;
        $("modalOk").onclick = null;
        modal.onclick = null;
        document.removeEventListener("keydown", onKey);
        resolve(val);
      };
      const onKey = (e) => { if (e.key === "Escape") cleanup(false); };
      $("modalCancel").onclick = () => cleanup(false);
      $("modalOk").onclick = () => cleanup(true);
      modal.onclick = (e) => { if (e.target === modal) cleanup(false); };
      document.addEventListener("keydown", onKey);
      $("modalOk").focus();
    });
  }

  async function handleQuit() {
    if (jobRunning() || gameRunning()) {
      const ok = await confirmModal("Quit launcher?", "Stop the running setup/game and close the launcher?", "Quit");
      if (!ok) return;
    }
    try {
      await api("/api/quit", {});
    } catch {}
    document.body.innerHTML = "";
    const wrap = document.createElement("div");
    wrap.style.padding = "40px";
    wrap.style.color = "#d7e7f5";
    wrap.style.fontFamily = "-apple-system, Segoe UI, Roboto, Helvetica Neue, Arial, sans-serif";
    const h = document.createElement("h1");
    h.textContent = "Launcher closed";
    h.style.fontFamily = "Impact, Arial Narrow, Arial Black, sans-serif";
    h.style.fontStyle = "italic";
    h.style.letterSpacing = "0.04em";
    const p = document.createElement("p");
    p.textContent = "You can close this tab.";
    wrap.appendChild(h);
    wrap.appendChild(p);
    document.body.appendChild(wrap);
    try { window.close(); } catch {}
  }

  function wireEvents() {
    $("brandHome").addEventListener("click", () => showScreen("home"));
    $("brandHome").addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); showScreen("home"); } });

    document.querySelectorAll(".menu-item").forEach((item) => {
      item.addEventListener("mouseenter", () => { state.menuIndex = parseInt(item.dataset.index, 10) || 0; syncMenuSelection(); });
      item.addEventListener("click", () => activateMenu(item.dataset.action));
    });

    $("btnSetupBack").addEventListener("click", () => showScreen("home"));
    $("btnSettingsBack").addEventListener("click", () => showScreen("home"));
    $("btnLogsBack").addEventListener("click", () => showScreen("home"));
    $("btnProgressBack").addEventListener("click", () => showScreen("home"));
    $("btnPlayingBack").addEventListener("click", () => showScreen("home"));
    $("btnProgressHome").addEventListener("click", () => showScreen("home"));
    $("btnPlayingHome").addEventListener("click", () => showScreen("home"));

    $("btnBrowseGame").addEventListener("click", async () => {
      try {
        const r = await api("/api/pick", { kind: "dir" });
        if (r.path) { $("gamePathInput").value = r.path; scheduleValidation(); }
        else if (r.unsupported) toast("Folder picker unavailable. Paste the path manually.");
      } catch (e) { toast(e.message, "bad"); }
    });
    $("btnBrowseCrt").addEventListener("click", async () => {
      try {
        const r = await api("/api/pick", { kind: "file" });
        if (r.path) { $("crtPathInput").value = r.path; scheduleValidation(); }
        else if (r.unsupported) toast("File picker unavailable. Paste the path manually.");
      } catch (e) { toast(e.message, "bad"); }
    });

    ["gamePathInput", "crtPathInput"].forEach((id) => {
      $(id).addEventListener("input", () => { scheduleValidation(); });
      $(id).addEventListener("change", () => { scheduleValidation(); });
    });

    ["optWebgpu", "optShaders", "optInstallDeps", "optInterpOnly", "optForce", "optJobs"].forEach((id) => {
      $(id).addEventListener("change", () => {
        if (id === "optWebgpu" && $("optWebgpu").checked) $("optShaders").checked = false;
        $("optShaders").disabled = $("optWebgpu").checked;
        renderSetup();
      });
    });

    $("btnStartSetup").addEventListener("click", () => startSetup("setup"));
    $("btnCancelJob").addEventListener("click", cancelJob);
    $("btnProgressRetry").addEventListener("click", () => {
      const kind = (state.job && state.job.kind) || (state.server && state.server.job && state.server.job.kind) || "setup";
      if (kind === "setup") startSetup("setup"); else startAddon(kind);
    });
    $("btnProgressPlay").addEventListener("click", () => handlePlay());
    $("btnProgressLogs").addEventListener("click", () => { state.currentLogName = (state.job && state.job.kind) || "setup"; showScreen("logs"); syncLogTabs(); refreshLog(); });

    $("btnBuildWgsl").addEventListener("click", () => startAddon("wgsl"));
    $("btnBuildShaders").addEventListener("click", () => startAddon("shaders"));

    $("btnSaveSettings").addEventListener("click", saveSettings);
    document.querySelectorAll("#rendererSeg .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.draftPlay = collectPlayDraft();
        state.draftPlay.renderer = btn.dataset.renderer;
        state.saveDirty = true;
        syncRendererSeg(state.draftPlay.renderer);
        $("settingsStatus").textContent = "Unsaved changes.";
      });
    });
    ["settingPlayerName","settingHud","settingLan","settingShare","settingPort"].forEach((id) => {
      $(id).addEventListener("change", () => { state.saveDirty = true; $("settingsStatus").textContent = "Unsaved changes."; });
      $(id).addEventListener("input", () => { state.saveDirty = true; $("settingsStatus").textContent = "Unsaved changes."; });
    });
    $("settingShare").addEventListener("change", async (e) => {
      if (e.target.checked) {
        const ok = await confirmModal("Share on local network?", "Anyone who can reach this port can control your game. Only use this on a network you trust.", "Enable sharing");
        if (!ok) { e.target.checked = false; }
      }
    });

    $("btnRefreshLog").addEventListener("click", refreshLog);
    $("btnCopyLog").addEventListener("click", copyLog);
    $("btnOpenLogs").addEventListener("click", async () => {
      try { await api("/api/open", { target: "logs" }); } catch (e) { toast(e.message, "bad"); }
    });
    document.querySelectorAll("#logTabs .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.currentLogName = btn.dataset.log;
        syncLogTabs();
        refreshLog();
      });
    });

    $("btnStopGame").addEventListener("click", stopGame);
    $("btnPlayAgain").addEventListener("click", startGame);
    $("btnOpenGame").addEventListener("click", (e) => {
      const g = state.server && state.server.game;
      if (!g || !g.url) e.preventDefault();
    });

    document.addEventListener("keydown", (e) => {
      if ($("modal") && !$("modal").hidden) return;
      if (e.key === "Escape") {
        if (state.screen !== "home") { showScreen("home"); e.preventDefault(); }
        return;
      }
      if (state.screen === "home") {
        const tag = (document.activeElement && document.activeElement.tagName) || "";
        if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
        if (e.key === "ArrowDown") { moveMenu(1); e.preventDefault(); }
        if (e.key === "ArrowUp") { moveMenu(-1); e.preventDefault(); }
        if (e.key === "Enter") { const item = document.querySelectorAll(".menu-item")[state.menuIndex]; if (item) { activateMenu(item.dataset.action); e.preventDefault(); } }
      }
    });
  }

  function syncLogTabs() {
    document.querySelectorAll("#logTabs .seg-btn").forEach((btn) => {
      btn.classList.toggle("is-active", btn.dataset.log === state.currentLogName);
    });
  }

  async function boot() {
    wireEvents();
    syncLogTabs();
    try {
      await loadState();
    } catch (e) {
      setText("pillStatus", "ERROR");
      toast("Could not load launcher state.", "bad");
      return;
    }
    renderAll();
    renderValidationCard();
    if (state.server.config && state.server.config.gamePath) {
      $("gamePathInput").value = state.server.config.gamePath;
      $("crtPathInput").value = state.server.config.crtPath || "";
    }
    scheduleValidation();
    // restore active job/game screen
    if (jobRunning()) {
      openProgressForCurrentJob();
    } else if (gameRunning()) {
      renderPlaying();
      showScreen("playing");
    } else {
      showScreen("home");
    }
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
