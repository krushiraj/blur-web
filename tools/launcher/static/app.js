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
    menuIndex: 2,
    browserTimer: null,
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
  const screens = ["home", "browser", "setup", "progress", "settings", "logs", "playing"];

  function showScreen(name) {
    state.screen = name;
    document.body.dataset.screen = name;
    for (const s of screens) {
      const el = $(`screen-${s}`);
      if (el) el.hidden = s !== name;
    }
    if (name !== "playing") stopGamePolling();
    if (name === "playing") startGamePolling();
    if (name === "browser") startBrowserPolling();
    else stopBrowserPolling();
    if (name === "logs") refreshLog();
    if (name === "home") renderHome();
    $("hintSelect").hidden = $("hintMove").hidden = name !== "home";
    $("hintBack").hidden = name === "home";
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
    renderBrowserScreen();
  }

  function renderTop() {
    if (!state.server) return;
    const pill = $("pillStatus");
    const d = state.server.derived || {};
    const job = state.server.job;
    const game = state.server.game;
    pill.classList.remove("ok", "warn", "bad");
    if (job && job.state === "running") {
      pill.textContent = job.kind === "chrome" ? "Installing Chrome" : "Setup is running";
      pill.classList.add("warn");
    } else if (game && game.running) {
      pill.textContent = "Blur is running";
      pill.classList.add("ok");
    } else if (d.readyToPlay) {
      pill.textContent = "Ready to play";
      pill.classList.add("ok");
    } else {
      pill.textContent = "Setup needed";
      pill.classList.add("warn");
    }
  }

  function renderHome() {
    if (!state.server) return;
    const d = state.server.derived || {};
    const cfg = state.server.config || {};
    const addons = d.addons || {};
    const rt = d.runtime || {};

    const check = (id, text, cls) => {
      const el = $(id);
      el.textContent = text;
      el.className = cls || "";
    };
    const gameDir = d.linkedGameDir || cfg.gamePath;
    check("statusGame", gameDir ? "Found" : "Not selected", gameDir ? "" : "warn");
    $("statusGame").title = gameDir || "";
    if (rt.blurrt) check("statusRuntime", rt.mode === "interp" ? "Interpreter only" : "Ready", rt.mode === "interp" ? "warn" : "");
    else check("statusRuntime", "Not built", "bad");
    check("statusWebGPU", addons.wgslpack ? "Ready" : "Not built", addons.wgslpack ? "" : "warn");
    check("statusShaders", addons.shadercache ? "Ready" : "Not built", addons.shadercache ? "" : "warn");
    const browser = state.server.browser;
    check("statusBrowser", browser.target ? browser.target.name : "Not found", !browser.target ? "bad" : browser.warning ? "warn" : "");

    const warnings = $("homeWarnings");
    warnings.replaceChildren();
    for (const w of (state.server.warnings || []).concat(browser.warning || [])) {
      const div = document.createElement("div");
      div.className = "warning";
      div.textContent = w;
      warnings.appendChild(div);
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

  function menuLine(action) {
    const { derived: d, browser } = state.server;
    if (action === "play") {
      if (gameRunning()) return "Blur is running. Open the game controls";
      if (!d.readyToPlay) return d.readyReason || "Run setup first";
      return browser.target ? `Start Blur in ${browser.target.name}` : "Blur needs Chrome. See how to get it";
    }
    return {
      setup: "Choose your game files and build the game",
      settings: "Player name, graphics, browser and multiplayer",
      logs: "See what setup and the game printed",
      quit: "Stop the game and close the launcher",
    }[action];
  }

  function syncMenuSelection() {
    const items = document.querySelectorAll(".card");
    items.forEach((item, idx) => {
      const selected = idx === state.menuIndex;
      item.style.setProperty("--d", idx - state.menuIndex);
      item.classList.toggle("is-selected", selected);
      item.tabIndex = selected ? 0 : -1;
    });
    if (state.server) setText("menuLine", menuLine(items[state.menuIndex].dataset.action));
  }

  function moveMenu(delta) {
    const items = document.querySelectorAll(".card");
    state.menuIndex = Math.max(0, Math.min(items.length - 1, state.menuIndex + delta));
    syncMenuSelection();
    items[state.menuIndex].focus({ preventScroll: true });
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
    if (!state.server.browser.target) { showScreen("browser"); return; }
    await startGame();
  }

  function renderBrowserScreen() {
    const b = state.server.browser;
    const found = !!b.target;
    setText("browserTitle", found ? `${b.target.name} is ready` : "Blur needs a Chromium browser");
    $("btnChromeBrew").hidden = !b.canBrewInstall;
    const name = b.systemDefault ? b.systemDefault.name : "my default browser";
    setText("btnUseDefault", `Use ${name} anyway`);
    setText("browserStatus", found ? "" : "Checking for Chrome…");
  }

  function startBrowserPolling() {
    stopBrowserPolling();
    state.browserTimer = setInterval(async () => {
      try { state.server = await api("/api/state"); } catch { return; }
      if (state.screen !== "browser") return;
      renderTop();
      renderBrowserScreen();
      if (state.server.browser.target) {
        toast(`${state.server.browser.target.name} found. Press Play to start.`);
        showScreen("home");
      }
    }, 3000);
  }
  function stopBrowserPolling() {
    clearInterval(state.browserTimer);
    state.browserTimer = null;
  }

  async function openChromeDownload() {
    try {
      await api("/api/browser/install", { method: "download" });
      toast("Chrome download page opened.");
    } catch (e) { toast(e.message, "bad"); }
  }

  async function installChromeWithBrew() {
    const ok = await confirmModal("Install Google Chrome?", "This runs “brew install --cask google-chrome”, which downloads Chrome from Google and puts it in your Applications folder.", "Install Chrome", "btn-primary");
    if (!ok) return;
    await startInstallJob("/api/browser/install", { method: "homebrew" });
  }

  async function useDefaultBrowser() {
    const d = state.server.browser.systemDefault;
    const name = d ? d.name : "Your default browser";
    if (!d || !d.supported) {
      const ok = await confirmModal(`Use ${name}?`, `${name} is not supported. Blur may show a blank page or run badly. You can change this in Settings.`, "Use it anyway");
      if (!ok) return;
    }
    try {
      await api("/api/config", { play: { browser: "system" } });
      state.draftPlay = null;
      await loadState();
      await startGame();
    } catch (e) { toast(e.message, "bad"); }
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
    $("btnStartSetup").textContent = (state.server.derived && state.server.derived.runtime && state.server.derived.runtime.blurrt) ? "Rebuild" : "Install";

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
      summary.textContent = parts.join("\n");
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
      title.textContent = v.hashMatches ? "Blur.exe found, supported version" : "Blur.exe found (forced / unverified)";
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
        num.textContent = String(s.step);
        const name = document.createElement("div");
        name.className = "stage-name";
        name.textContent = s.title;
        item.appendChild(num);
        item.appendChild(name);
        rail.appendChild(item);
      }
    }

    const job = (state.server && state.server.job) || state.job || { state: "idle" };
    setText("progressTitle", { wgsl: "building webgpu pack", shaders: "building shader cache", chrome: "installing chrome" }[job.kind] || "installing");
    const staged = !job.kind || job.kind === "setup";
    rail.hidden = !staged;
    document.querySelector(".progress-bar").classList.toggle("is-busy", !staged && job.state === "running");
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
    if (jobState === "done") setText("progressStage", "Complete");
    else if (stage && stage.title) setText("progressStage", stage.title);
    else if (jobState === "failed") setText("progressStage", "Failed");
    else if (jobState === "canceled") setText("progressStage", "Canceled");
    else setText("progressStage", "Working…");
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
      title.textContent = "Done";
      const lines = [job.kind === "chrome" ? "Google Chrome is installed. Press Play to start Blur." : "The build finished."];
      // addon missing warnings
      const d = state.server && state.server.derived;
      if (d && job.kind === "setup") {
        if (state.server.config.setup.webgpu && !d.addons.wgslpack) lines.push("WebGPU pack is still missing. The game can fall back to WebGL2, or retry the WebGPU build.");
        if (!d.runtime || !d.runtime.blurrt) lines.push("The runtime binary was not found after setup.");
      }
      body.textContent = lines.join("\n");
    } else if (job.state === "canceled") {
      title.classList.add("warn");
      title.textContent = "Stopped";
      body.textContent = "Finished steps are kept. Retry to continue.";
    } else {
      title.classList.add("bad");
      title.textContent = job.kind === "chrome" ? "Chrome was not installed" : "Build failed";
      const tail = state.jobLogLines.slice(-8).map((x) => x.line).join("\n");
      const hint = diagnoseFailure(state.jobLogLines);
      body.textContent = (job.error || "The command exited with an error.") + (hint ? "\n\nHint: " + hint : "") + (tail ? "\n\nLast lines:\n" + tail : "");
    }
    card.appendChild(title);
    card.appendChild(body);
    wrap.appendChild(card);
  }

  function diagnoseFailure(lines) {
    const text = lines.map((l) => l.line).join("\n");
    if (state.job && state.job.kind === "chrome") return "Use the Chrome download page instead: go back, press Play and choose “Open the Chrome download page”.";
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
    const ok = await confirmModal("Stop this?", "Finished steps are kept, and you can run it again to continue.", "Stop");
    if (!ok) return;
    try {
      await api("/api/job/cancel", {});
      toast("Stopping…");
    } catch (e) {
      toast(e.message || "Could not stop setup.", "bad");
    }
  }

  const startAddon = (kind) => startInstallJob("/api/job/start", { kind });

  async function startInstallJob(path, body) {
    try {
      const res = await api(path, body);
      state.server.job = res.job;
      state.jobLogLines = [];
      renderAll();
      openProgressForCurrentJob();
    } catch (e) {
      toast(e.message || "Could not start build.", "bad");
    }
  }

  async function startGame() {
    try {
      setBusy(true);
      setText("menuLine", "Starting Blur…");
      const res = await api("/api/game/start", {});
      await loadState();
      renderPlaying(res.warnings || []);
      showScreen("playing");
      if (res.opened) toast(`Blur opened in ${res.browser}.`);
      else toast(`Could not open ${res.browser}. Copy the address into it instead.`, "bad");
    } catch (e) {
      await loadState().catch(() => {});
      if (e.data && e.data.needsBrowser) showScreen("browser");
      else toast(e.message || "Could not start the game.", "bad");
    } finally {
      setBusy(false);
    }
  }

  async function openGamePage() {
    try {
      const res = await api("/api/game/open", {});
      toast(`Blur opened in ${res.browser}.`);
    } catch (e) {
      if (e.data && e.data.needsBrowser) showScreen("browser");
      else toast(e.message, "bad");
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
    $("btnOpenGame").disabled = !url || !g.running;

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
      const stopped = g.exitCode === 0 || g.stopped;
      title.className = "result-title " + (stopped ? "ok" : "warn");
      title.textContent = stopped ? "Game stopped" : "Game exited";
      const body = document.createElement("div");
      body.className = "result-body";
      body.textContent = g.error || (stopped ? "" : `Exit code: ${g.exitCode}. See Logs for details.`);
      card.appendChild(title);
      card.appendChild(body);
      result.appendChild(card);
      setText("playingTitle", "game over");
    } else {
      setText("playingTitle", g.running ? "now playing" : "not playing");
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
    renderBrowserSetting(play.browser || "auto");
    $("settingsStatus").textContent = state.saveDirty ? "Unsaved changes." : "Settings saved locally.";
  }

  function renderBrowserSetting(choice) {
    const b = state.server.browser;
    const select = $("settingBrowser");
    const def = b.systemDefault;
    const options = [["auto", b.installed.length ? `Automatic (${b.installed[0].name})` : "Automatic"]]
      .concat(b.installed.map((x) => [x.id, x.name]))
      .concat([["system", def ? `System default (${def.name})` : "System default"]]);
    if (!options.some(([id]) => id === choice)) options.push([choice, `${choice} (not installed)`]);
    select.replaceChildren(...options.map(([id, label]) => new Option(label, id, false, id === choice)));
    syncBrowserHelp();
  }

  function syncBrowserHelp() {
    const b = state.server.browser;
    const choice = $("settingBrowser").value;
    const def = b.systemDefault;
    let text = "";
    let warn = true;
    if (choice === "system" && !(def && def.supported)) {
      text = `${def ? def.name : "Your default browser"} may not run Blur. It can show a blank page or run badly. Chrome is the safe choice.`;
    } else if (choice !== "system" && !b.installed.length) {
      text = "No supported browser is installed. Press Play to see how to get Chrome.";
    } else if (choice !== "system" && choice !== "auto" && !b.installed.some((x) => x.id === choice)) {
      text = "This browser is no longer installed. Choose another one.";
    } else {
      text = "Chrome, Edge, Brave and other Chromium browsers work.";
      warn = false;
    }
    $("browserHelp").textContent = text;
    $("browserHelp").classList.toggle("warn", warn);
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
      browser: $("settingBrowser").value,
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

  function confirmModal(title, body, okText, okClass) {
    return new Promise((resolve) => {
      const modal = $("modal");
      $("modalTitle").textContent = title;
      $("modalBody").textContent = body;
      $("modalOk").textContent = okText || "Continue";
      $("modalOk").className = `btn ${okClass || "btn-danger"}`;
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
    const h = document.createElement("h1");
    h.className = "screen-title";
    h.textContent = "launcher closed";
    const p = document.createElement("p");
    p.className = "copy";
    p.textContent = "You can close this tab.";
    document.querySelector(".main").replaceChildren(h, p);
    document.querySelector(".topbar").remove();
    document.querySelector(".footer").remove();
    try { window.close(); } catch {}
  }

  function wireEvents() {
    $("brandHome").addEventListener("click", () => showScreen("home"));
    $("hintBack").addEventListener("click", () => showScreen("home"));
    $("hintSelect").addEventListener("click", () => activateMenu(document.querySelectorAll(".card")[state.menuIndex].dataset.action));

    document.querySelectorAll(".card").forEach((item, idx) => {
      item.addEventListener("click", () => { state.menuIndex = idx; syncMenuSelection(); activateMenu(item.dataset.action); });
    });

    $("btnChromeDownload").addEventListener("click", openChromeDownload);
    $("btnChromeBrew").addEventListener("click", installChromeWithBrew);
    $("btnUseDefault").addEventListener("click", useDefaultBrowser);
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
      if (kind === "setup") startSetup("setup");
      else if (kind === "chrome") startInstallJob("/api/browser/install", { method: "homebrew" });
      else startAddon(kind);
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
    $("settingBrowser").addEventListener("change", syncBrowserHelp);
    ["settingPlayerName","settingBrowser","settingHud","settingLan","settingShare","settingPort"].forEach((id) => {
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
    $("btnOpenGame").addEventListener("click", openGamePage);

    document.addEventListener("keydown", (e) => {
      if ($("modal") && !$("modal").hidden) return;
      if (e.key === "Escape") {
        if (state.screen !== "home") { showScreen("home"); e.preventDefault(); }
        return;
      }
      if (state.screen === "home") {
        const el = document.activeElement;
        const onCard = !el || el === document.body || el.classList.contains("card");
        if (e.key === "ArrowRight" || e.key === "ArrowDown") { moveMenu(1); e.preventDefault(); }
        if (e.key === "ArrowLeft" || e.key === "ArrowUp") { moveMenu(-1); e.preventDefault(); }
        if (e.key === "Enter" && !e.repeat && onCard) { $("hintSelect").click(); e.preventDefault(); }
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
      setText("pillStatus", "Launcher not responding");
      toast("Could not load launcher state.", "bad");
      return;
    }
    if (!state.server.derived.readyToPlay) state.menuIndex = 1;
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
