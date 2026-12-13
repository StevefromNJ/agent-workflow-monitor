(() => {
  const initialParams = new URLSearchParams(window.location.search);
  const csrfMeta = document.querySelector('meta[name="csrf-token"]');
  const CSRF_TOKEN = csrfMeta ? csrfMeta.getAttribute("content") || "" : "";

  const ALL_PIPELINE_ROLES = [
    { key: "product-manager", label: "Product Manager" },
    { key: "pm-cold-review", label: "Cold Review (PM)" },
    { key: "software-architect", label: "Software Architect" },
    { key: "architect-cold-review", label: "Cold Review (Architect)" },
    { key: "orchestrator", label: "Orchestrator" },
    { key: "implementer", label: "Implementer" },
    { key: "technical-artist", label: "Technical Artist" },
    { key: "character-artist", label: "Character Artist" },
    { key: "designer", label: "Designer" },
    { key: "art-reviewer", label: "Art Reviewer" },
    { key: "code-reviewer", label: "Code Reviewer" },
  ];

  const state = {
    data: null,
    projectId: initialParams.get("project") || null,
    version: initialParams.get("version") || null,
    requestedPr: initialParams.get("pr") ? Number(initialParams.get("pr")) : null,
    selectedId: null,
    selectedLogFile: null,
    selectedBriefFile: null,
    inspDocMode: "log",
    logContent: "",
    briefContent: "",
    autoRefresh: true,
    timer: null,
    lastUpdatedAt: null,
    bottomCollapsed: false,
    githubPrs: [],
    githubRepo: null,
    githubCheckedUtc: null,
    selectedPrNumber: null,
    modelCatalog: null,
    usageData: null,
    pmChatOpen: false,
    pmChatData: null,
    pmChatModel: null,
    pmChatPollTimer: null,
    activePage: "pipeline",
    pipelineViewMode: "delegation",
    delegRailTab: "activity",
    glassHudTab: "active",
    glassHudCollapsed: false,
    glassHudHidden: false,
    office3d: null,
    hubProfiles: [],
    hubSelectedAgent: "product-manager",
    hubChatData: null,
    hubAgentModels: {},
    hubCommands: [],
    hubSlashOpen: false,
    hubSlashIdx: 0,
    hubSlashMatches: [],
    hubPendingAttachments: [],
    hubUploadingCount: 0,
    hubPollTimer: null,
    uiModelEdits: {},
    launchModelsCollapsed: false,
    prFeedback: "",
    prFeedbackType: "",
    pipelineBusy: false,
  };

  const els = {
    appShell: document.querySelector(".app-shell"),
    pageSwitch: document.getElementById("page-switch"),
    agentHubView: document.getElementById("agent-hub-view"),
    agentHubList: document.getElementById("agent-hub-list"),
    agentHubMobileSelect: document.getElementById("agent-hub-mobile-select"),
    hubAgentTitle: document.getElementById("hub-agent-title"),
    hubAgentDesc: document.getElementById("hub-agent-desc"),
    hubSelProvider: document.getElementById("hub-sel-provider"),
    hubSelModel: document.getElementById("hub-sel-model"),
    hubSelThinking: document.getElementById("hub-sel-thinking"),
    hubChatMessages: document.getElementById("hub-chat-messages"),
    hubComposer: document.getElementById("hub-composer"),
    hubAttachmentsTray: document.getElementById("hub-attachments-tray"),
    hubFileInput: document.getElementById("hub-file-input"),
    btnHubAttach: document.getElementById("btn-hub-attach"),
    hubSlashMenu: document.getElementById("hub-slash-menu"),
    hubChatInput: document.getElementById("hub-chat-input"),
    btnHubSend: document.getElementById("btn-hub-send"),
    btnHubStop: document.getElementById("btn-hub-stop"),
    btnHubReset: document.getElementById("btn-hub-reset"),
    btnHubRefreshProfiles: document.getElementById("btn-hub-refresh-profiles"),
    projectName: document.getElementById("project-name"),
    projectSubtitle: document.getElementById("project-subtitle"),
    watchdogDot: document.getElementById("watchdog-dot"),
    projectSelect: document.getElementById("project-select"),
    btnCloneProject: document.getElementById("btn-clone-project"),
    versionSelect: document.getElementById("version-select"),
    summaryPills: document.getElementById("summary-pills"),
    updatedLabel: document.getElementById("updated-label"),
    autoStartWrap: document.getElementById("auto-start-wrap"),
    autoStartPrs: document.getElementById("auto-start-prs"),
    autoStartLabel: document.getElementById("auto-start-label"),
    autoRefresh: document.getElementById("auto-refresh"),
    pmChatDrawer: document.getElementById("pm-chat-drawer"),
    pmChatSub: document.getElementById("pm-chat-sub"),
    pmChatMessages: document.getElementById("pm-chat-messages"),
    pmChatInput: document.getElementById("pm-chat-input"),
    pmSelProvider: document.getElementById("pm-sel-provider"),
    pmSelModel: document.getElementById("pm-sel-model"),
    pmSelThinking: document.getElementById("pm-sel-thinking"),
    btnPmSend: document.getElementById("btn-pm-send"),
    btnPmStop: document.getElementById("btn-pm-stop"),
    btnPmReset: document.getElementById("btn-pm-reset"),
    btnPmClose: document.getElementById("btn-pm-close"),
    imgLightbox: document.getElementById("img-lightbox"),
    lightboxImg: document.getElementById("lightbox-img"),
    lightboxCaption: document.getElementById("lightbox-caption"),
    btnLightboxClose: document.getElementById("btn-lightbox-close"),
    btnCheckPrs: document.getElementById("btn-check-prs"),
    btnRefresh: document.getElementById("btn-refresh"),
    btnMobileHubToggle: document.getElementById("btn-mobile-hub-toggle"),
    mobileHubSummary: document.getElementById("mobile-hub-summary"),
    hubStrip: document.getElementById("hub-strip"),
    mobileNav: document.getElementById("mobile-nav"),
    usageStrip: document.getElementById("usage-strip"),
    prLaunchBar: document.getElementById("pr-launch-bar"),
    hubWatchdog: document.getElementById("hub-watchdog"),
    hubActive: document.getElementById("hub-active"),
    hubWin: document.getElementById("hub-win"),
    hubPipeline: document.getElementById("hub-pipeline"),
    hubDisk: document.getElementById("hub-disk"),
    dagStage: document.getElementById("dag-stage"),
    dagEdges: document.getElementById("dag-edges"),
    dagColumns: document.getElementById("dag-columns"),
    dagScroll: document.getElementById("dag-scroll"),
    pipelineViewSwitch: document.getElementById("pipeline-view-switch"),
    canvasHint: document.getElementById("canvas-hint"),
    delegationView: document.getElementById("delegation-view"),
    delegRailList: document.getElementById("deleg-rail-list"),
    glassHud: document.getElementById("glass-hud"),
    glassHudTabs: document.getElementById("glass-hud-tabs"),
    glassHudModelPill: document.getElementById("glass-hud-model-pill"),
    glassHudModelLabel: document.getElementById("glass-hud-model-label"),
    glassHudActions: document.getElementById("glass-hud-actions"),
    btnGlassHudCollapse: document.getElementById("btn-glass-hud-collapse"),
    glassHudBody: document.getElementById("glass-hud-body"),
    office3dStage: document.getElementById("office3d-stage"),
    office3dCanvasHost: document.getElementById("office3d-canvas-host"),
    office3dOverlay: document.getElementById("office3d-overlay"),
    office3dTeamPill: document.getElementById("office3d-team-pill"),
    office3dSub: document.getElementById("office3d-sub"),
    btnOffice3dReset: document.getElementById("btn-office3d-reset"),
    btnOffice3dExpand: document.getElementById("btn-office3d-expand"),
    inspector: document.getElementById("inspector"),
    inspId: document.getElementById("insp-id"),
    inspTitle: document.getElementById("insp-title"),
    inspBody: document.getElementById("insp-body"),
    btnCloseInspector: document.getElementById("btn-close-inspector"),
    tabsBody: document.getElementById("tabs-body"),
    btnToggleBottom: document.getElementById("btn-toggle-bottom"),
    tabTimeline: document.getElementById("tab-timeline"),
    tabWatchdog: document.getElementById("tab-watchdog"),
    tabProcesses: document.getElementById("tab-processes"),
  };

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtDuration(sec) {
    if (sec == null || Number.isNaN(sec)) return "--";
    sec = Math.max(0, Math.floor(sec));
    const h = Math.floor(sec / 3600);
    const m = Math.floor((sec % 3600) / 60);
    const s = sec % 60;
    if (h > 0) return `${h}h ${m}m ${s}s`;
    if (m > 0) return `${m}m ${s}s`;
    return `${s}s`;
  }

  function fmtBytes(b) {
    if (b == null) return "--";
    if (b < 1024) return `${b} B`;
    if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
    return `${(b / (1024 * 1024)).toFixed(1)} MB`;
  }

  function roleClass(role) {
    const r = (role || "").toLowerCase();
    if (r.includes("architect")) return "role-software-architect";
    if (r.includes("product")) return "role-product-manager";
    if (r.includes("implementer") || r.includes("engineer") || r.includes("dev")) return "role-implementer";
    if (r.includes("designer")) return "role-designer";
    if (r.includes("character")) return "role-character-artist";
    if (r.includes("technical")) return "role-technical-artist";
    if (r.includes("code") && r.includes("review")) return "role-code-reviewer";
    if (r.includes("reviewer") || r.includes("auditor") || r.includes("qa")) return "role-art-reviewer";
    if (r.includes("orchestrator")) return "role-orchestrator";
    return "";
  }

  function formatModelLabel(model, thinking, provider) {
    if (!model) return "";
    const base = provider ? `${provider}/${model}` : model;
    return thinking ? `${base} (${thinking})` : base;
  }

  function buildQuery(params) {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) {
      if (v != null && v !== "") qs.set(k, String(v));
    }
    const str = qs.toString();
    return str ? `?${str}` : "";
  }

  function fmtResetCountdown(sec) {
    if (sec == null || Number.isNaN(sec)) return "";
    sec = Math.max(0, Math.floor(sec));
    const d = Math.floor(sec / 86400);
    const h = Math.floor((sec % 86400) / 3600);
    const m = Math.floor((sec % 3600) / 60);
    if (d > 0) return `resets ${d}d ${h}h`;
    if (h > 0) return `resets ${h}h ${m}m`;
    return `resets ${m}m`;
  }

  function usageLevelClass(pct) {
    if (pct >= 85) return "lvl-hot";
    if (pct >= 60) return "lvl-warn";
    return "lvl-ok";
  }

  async function fetchUsage(forceRefresh = false) {
    try {
      const url = `/api/usage${buildQuery({ project: state.projectId, refresh: forceRefresh ? 1 : 0 })}`;
      const res = await fetch(url, { cache: "no-store" });
      if (!res.ok) return;
      state.usageData = await res.json();
      renderUsageStrip();
    } catch {
      // ignore transient usage fetch errors
    }
  }

  function renderUsageStrip() {
    if (!els.usageStrip) return;
    const u = state.usageData;
    if (!u || (!(u.providers && u.providers.length) && !(u.system && u.system.length))) {
      els.usageStrip.style.display = "none";
      return;
    }

    const provHtml = (u.providers || [])
      .map((item) => {
        if (item.status !== "ok") {
          return `
            <div class="usage-item">
              <div class="usage-row">
                <span class="usage-label">${esc(item.label)}</span>
                <span class="usage-err">${esc(item.error || "Unavailable")}</span>
              </div>
            </div>
          `;
        }
        const pct = Math.max(0, Math.min(100, Number(item.used_pct || 0)));
        const rem = Math.max(0, Math.min(100, Number(item.remaining_pct ?? (100 - pct))));
        const resetTxt = fmtResetCountdown(item.reset_in_sec);
        const subLeft = item.detail ? `${item.detail} • ${Math.round(rem)}% left` : `${Math.round(rem)}% left`;
        return `
          <div class="usage-item" title="${esc(item.label)}: ${pct}% used (${rem}% left)${item.reset_at_utc ? ` • Resets ${item.reset_at_utc}` : ""}">
            <div class="usage-row">
              <span class="usage-label">${esc(item.label)}</span>
              <span class="usage-val">${Math.round(pct)}% used</span>
            </div>
            <div class="usage-track"><div class="usage-fill ${usageLevelClass(pct)}" style="width:${pct}%"></div></div>
            <div class="usage-sub"><span>${esc(subLeft)}</span><span>${esc(resetTxt)}</span></div>
          </div>
        `;
      })
      .join("");

    const sysHtml = (u.system || [])
      .map((item) => {
        const pct = Math.max(0, Math.min(100, Number(item.used_pct || 0)));
        return `
          <div class="usage-item sys-item" title="${esc(item.label)}: ${esc(item.detail || `${pct}%`)}">
            <div class="usage-row">
              <span class="usage-label">${esc(item.label)}</span>
              <span class="usage-val">${esc(item.detail || `${Math.round(pct)}%`)}</span>
            </div>
            <div class="usage-track"><div class="usage-fill ${usageLevelClass(pct)}" style="width:${pct}%"></div></div>
          </div>
        `;
      })
      .join("");

    els.usageStrip.style.display = "flex";
    els.usageStrip.innerHTML = `
      <div class="usage-group">
        <span class="usage-group-title">Quotas</span>
        ${provHtml || `<span class="usage-val">No provider quota tokens found</span>`}
      </div>
      <div class="usage-group">
        <span class="usage-group-title">System</span>
        ${sysHtml}
        <button id="btn-refresh-usage" class="usage-refresh-btn" title="Refresh quota & system usage bars">↻</button>
      </div>
    `;

    const refBtn = document.getElementById("btn-refresh-usage");
    if (refBtn) {
      refBtn.addEventListener("click", () => fetchUsage(true));
    }
  }

  function openLightbox(src, caption) {
    if (!els.imgLightbox || !els.lightboxImg) return;
    els.lightboxImg.src = src;
    if (els.lightboxCaption) els.lightboxCaption.textContent = caption || "";
    els.imgLightbox.style.display = "flex";
  }

  function closeLightbox() {
    if (!els.imgLightbox) return;
    els.imgLightbox.style.display = "none";
    if (els.lightboxImg) els.lightboxImg.src = "";
  }

  function renderPmMediaHtml(m) {
    const decks = m.look_lock || [];
    const imgs = m.images || [];
    const pdfs = m.pdf_versions || [];
    if (!decks.length && !imgs.length && !pdfs.length) return "";

    const parts = [];

    for (const deck of decks) {
      for (const item of deck.items || []) {
        const cards = (item.options || [])
          .map((opt) => {
            const imgUrl = `/api/project-file${buildQuery({ project: state.projectId, path: opt.image })}`;
            const fullCap = `${item.art_id} ${item.name} — Option ${opt.label}: ${opt.title}${opt.summary ? ` (${opt.summary})` : ""}`;
            return `
              <div class="pm-img-card ${opt.is_recommended ? "is-rec" : ""}" data-full-src="${esc(imgUrl)}" data-full-cap="${esc(fullCap)}">
                <img src="${esc(imgUrl)}" alt="${esc(fullCap)}" loading="lazy" />
                <div class="pm-img-cap">
                  <span><strong>${esc(opt.label)}</strong> ${esc(opt.title)}</span>
                  ${opt.is_recommended ? `<span class="pm-rec-star">★ REC</span>` : ""}
                </div>
              </div>
            `;
          })
          .join("");
        parts.push(`
          <div class="pm-looklock-group">
            <div class="pm-looklock-head">
              <span>${esc(item.art_id)} · ${esc(item.name)}</span>
              ${item.recommendation ? `<span>Rec: ${esc(item.recommendation)}</span>` : ""}
            </div>
            <div class="pm-img-grid">${cards}</div>
          </div>
        `);
      }
    }

    if (imgs.length) {
      const imgCards = imgs
        .map((im) => {
          const imgUrl = `/api/project-file${buildQuery({ project: state.projectId, path: im.path })}`;
          return `
            <div class="pm-img-card" data-full-src="${esc(imgUrl)}" data-full-cap="${esc(im.path)}">
              <img src="${esc(imgUrl)}" alt="${esc(im.label || im.path)}" loading="lazy" />
              <div class="pm-img-cap"><strong>${esc(im.label || im.path)}</strong></div>
            </div>
          `;
        })
        .join("");
      parts.push(`<div class="pm-img-grid">${imgCards}</div>`);
    }

    if (pdfs.length) {
      const pdfLinks = pdfs
        .map((ver) => {
          const pdfUrl = `/api/pm-chat/pdf${buildQuery({ project: state.projectId, version: ver })}`;
          return `<a class="pm-pdf-link" href="${esc(pdfUrl)}" target="_blank" rel="noopener noreferrer">📄 Open ${esc(ver)}-look-lock.pdf</a>`;
        })
        .join("");
      parts.push(`<div class="pm-pdf-row">${pdfLinks}</div>`);
    }

    return `<div class="pm-media-wrap">${parts.join("")}</div>`;
  }

  function renderChatMarkdown(rawText) {
    const escaped = esc(rawText || "");
    // Fenced code blocks first
    let out = escaped.replace(/```[^\n]*\n([\s\S]*?)```/g, (_, code) => `<pre>${code}</pre>`);
    // Inline code
    out = out.replace(/`([^`\n]+)`/g, "<code>$1</code>");
    // Bold
    out = out.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
    return out;
  }

  function syncPmModelSelectors() {
    if (!els.pmSelProvider || !els.pmSelModel || !els.pmSelThinking) return;
    const def = (state.pmChatData && state.pmChatData.defaults) || { provider: "antigravity", model: "gemini-4-neon", thinking: "high" };
    const sel = state.pmChatModel || { provider: def.provider, model: def.model, thinking: def.thinking };
    state.pmChatModel = sel;
    const { providerNames, modelsForProv, thinkingLevels } = buildSelectOptionsHtml(sel);
    els.pmSelProvider.innerHTML = providerNames
      .map((p) => `<option value="${esc(p)}" ${p === sel.provider ? "selected" : ""}>${esc(p)}</option>`)
      .join("");
    els.pmSelModel.innerHTML = modelsForProv
      .map((m) => `<option value="${esc(m)}" ${m === sel.model ? "selected" : ""}>${esc(m)}</option>`)
      .join("");
    els.pmSelThinking.innerHTML = thinkingLevels
      .map((t) => `<option value="${esc(t)}" ${t === sel.thinking ? "selected" : ""}>${esc(t)}</option>`)
      .join("");
  }

  async function fetchPmChat() {
    try {
      const url = `/api/pm-chat${buildQuery({ project: state.projectId })}`;
      const res = await fetch(url, { cache: "no-store" });
      if (!res.ok) return;
      const prevBusy = Boolean(state.pmChatData && state.pmChatData.busy);
      state.pmChatData = await res.json();
      if (!state.pmChatModel && state.pmChatData.defaults) {
        state.pmChatModel = { ...state.pmChatData.defaults };
      }
      renderPmChat();
      // If PM just finished responding, refresh GitHub PRs & state in case a new PR was pushed!
      if (prevBusy && !state.pmChatData.busy) {
        fetchGithubPrs(true);
        fetchState();
      }
    } catch {
      // ignore transient chat poll errors
    }
  }

  function renderPmChat() {
    if (!els.pmChatDrawer || !els.pmChatMessages) return;
    const d = state.pmChatData;
    const projName = (state.data && state.data.project && (state.data.project.display_name || state.data.project.name)) || state.projectId || "";
    if (els.pmChatSub) {
      els.pmChatSub.textContent = projName ? `${projName} • agents/product-manager.md` : "agents/product-manager.md";
    }
    syncPmModelSelectors();

    if (!d) return;
    const busy = Boolean(d.busy);
    if (els.btnPmSend) els.btnPmSend.disabled = busy || !d.available;
    if (els.btnPmStop) els.btnPmStop.style.display = busy ? "" : "none";
    if (els.pmChatInput) els.pmChatInput.disabled = !d.available;

    if (!d.available) {
      els.pmChatMessages.innerHTML = `<div class="empty-state">${esc(d.reason || "Clone this project locally to chat with its Product Manager.")}</div>`;
      return;
    }

    const wasNearBottom =
      els.pmChatMessages.scrollHeight - els.pmChatMessages.scrollTop - els.pmChatMessages.clientHeight < 60;

    const msgs = d.messages || [];
    let htmlParts = msgs.map((m) => {
      const isUser = m.role === "user";
      const cls = isUser ? "pm-msg pm-msg-user" : "pm-msg pm-msg-assistant";
      const metaLeft = isUser ? "You" : `Product Manager${m.model ? ` · ${m.model}` : ""}`;
      const timeOnly = m.utc ? m.utc.slice(11, 19) + "Z" : "";
      const mediaHtml = !isUser ? renderPmMediaHtml(m) : "";
      return `
        <div class="${cls}">
          <div class="pm-msg-meta"><span>${esc(metaLeft)}</span><span>${esc(timeOnly)}</span></div>
          <div class="pm-msg-body">${renderChatMarkdown(m.text)}</div>
          ${mediaHtml}
        </div>
      `;
    });

    if (busy) {
      const liveText = d.live_output || "Product Manager is reading docs & thinking...";
      htmlParts.push(`
        <div class="pm-msg pm-msg-assistant pm-msg-live">
          <div class="pm-msg-meta"><span>● Product Manager working...</span><span>${fmtDuration(d.elapsed_sec || 0)}</span></div>
          <div class="pm-msg-body">${renderChatMarkdown(liveText)}</div>
        </div>
      `);
    }

    if (!htmlParts.length) {
      els.pmChatMessages.innerHTML = `
        <div class="empty-state">
          <p>Chat directly with <code>agents/product-manager.md</code> in <strong>${esc(projName)}</strong>.</p>
          <p style="margin-top:6px;">Ask it to plan a new version spec, spawn the Designer for a look-lock PDF, or push a <code>vX.Y.Z-spec</code> PR to GitHub.</p>
        </div>
      `;
    } else {
      els.pmChatMessages.innerHTML = htmlParts.join("");
      els.pmChatMessages.querySelectorAll(".pm-img-card").forEach((card) => {
        card.addEventListener("click", () => {
          openLightbox(card.dataset.fullSrc, card.dataset.fullCap);
        });
      });
      if (wasNearBottom || busy) {
        els.pmChatMessages.scrollTop = els.pmChatMessages.scrollHeight;
      }
    }
  }

  function setPmChatOpen(open) {
    state.pmChatOpen = open;
    if (els.pmChatDrawer) els.pmChatDrawer.classList.toggle("collapsed", !open);
    if (els.btnPmChat) els.btnPmChat.classList.toggle("active", open);
    if (open) {
      fetchPmChat();
      if (!state.pmChatPollTimer) {
        state.pmChatPollTimer = setInterval(() => {
          if (state.pmChatOpen || (state.pmChatData && state.pmChatData.busy)) {
            fetchPmChat();
          }
        }, 1500);
      }
    }
  }

  async function sendPmMessage() {
    if (!els.pmChatInput) return;
    const text = els.pmChatInput.value.trim();
    if (!text) return;
    els.pmChatInput.value = "";
    const sel = state.pmChatModel || { provider: "antigravity", model: "gemini-4-neon", thinking: "high" };
    try {
      const res = await fetch("/api/pm-chat/send", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": CSRF_TOKEN },
        body: JSON.stringify({
          project: state.projectId,
          message: text,
          provider: sel.provider,
          model: sel.model,
          thinking: sel.thinking,
        }),
      });
      const data = await res.json();
      if (res.ok) {
        state.pmChatData = data;
        renderPmChat();
      } else {
        state.prFeedback = data.error || "Failed to send message to PM";
        state.prFeedbackType = "err";
        renderPrLaunchBar();
      }
    } catch (err) {
      state.prFeedback = `PM Chat error: ${err.message}`;
      state.prFeedbackType = "err";
      renderPrLaunchBar();
    }
  }

  /* ---------- Centralized Agent Hub (talk to any Pi agent profile) ---------- */

  function syncHubModelSelectors() {
    if (!els.hubSelProvider || !els.hubSelModel || !els.hubSelThinking) return;
    const aid = state.hubSelectedAgent || "product-manager";
    const def = (state.hubChatData && state.hubChatData.defaults) || { provider: "antigravity", model: "gemini-4-neon", thinking: "medium" };
    const sel = state.hubAgentModels[aid] || { provider: def.provider, model: def.model, thinking: def.thinking };
    state.hubAgentModels[aid] = sel;
    const { providerNames, modelsForProv, thinkingLevels } = buildSelectOptionsHtml(sel);
    els.hubSelProvider.innerHTML = providerNames
      .map((p) => `<option value="${esc(p)}" ${p === sel.provider ? "selected" : ""}>${esc(p)}</option>`)
      .join("");
    els.hubSelModel.innerHTML = modelsForProv
      .map((m) => `<option value="${esc(m)}" ${m === sel.model ? "selected" : ""}>${esc(m)}</option>`)
      .join("");
    els.hubSelThinking.innerHTML = thinkingLevels
      .map((t) => `<option value="${esc(t)}" ${t === sel.thinking ? "selected" : ""}>${esc(t)}</option>`)
      .join("");
  }

  async function fetchHubProfiles() {
    try {
      const url = `/api/agent-chat/profiles${buildQuery({ project: state.projectId })}`;
      const res = await fetch(url, { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      state.hubProfiles = data.profiles || [];
      if (!state.hubProfiles.some((p) => p.id === state.hubSelectedAgent) && state.hubProfiles.length) {
        state.hubSelectedAgent = state.hubProfiles[0].id;
      }
      renderHubProfiles();
    } catch {
      // ignore transient errors
    }
  }

  function renderHubProfiles() {
    const profiles = state.hubProfiles || [];
    if (els.agentHubList) {
      els.agentHubList.innerHTML = profiles
        .map((p) => {
          const isSel = p.id === state.hubSelectedAgent;
          const dotCls = p.busy ? "running" : p.message_count > 0 ? "completed" : "pending";
          const modelStr = p.defaults ? `${p.defaults.model} (${p.defaults.thinking})` : "";
          const badge = p.busy ? `<span class="status-pill running">LIVE</span>` : p.message_count ? `<span class="agent-hub-count">${p.message_count}</span>` : "";
          return `
            <button class="agent-hub-item ${isSel ? "active" : ""}" data-agent="${esc(p.id)}" type="button">
              <div class="agent-hub-item-top">
                <span class="agent-hub-item-name">
                  <span class="substep-dot ${dotCls}"></span>
                  <span>${esc(p.label)}</span>
                </span>
                ${badge}
              </div>
              <div class="agent-hub-item-meta">${esc(modelStr)}</div>
            </button>
          `;
        })
        .join("");

      els.agentHubList.querySelectorAll(".agent-hub-item").forEach((btn) => {
        btn.addEventListener("click", () => {
          state.hubSelectedAgent = btn.dataset.agent;
          state.hubChatData = null;
          hideHubSlashMenu();
          renderHubProfiles();
          fetchHubChat();
          fetchHubCommands();
        });
      });
    }

    if (els.agentHubMobileSelect) {
      els.agentHubMobileSelect.innerHTML = profiles
        .map((p) => `<option value="${esc(p.id)}" ${p.id === state.hubSelectedAgent ? "selected" : ""}>${esc(p.label)}${p.busy ? " ●" : ""}</option>`)
        .join("");
    }
  }

  async function fetchHubCommands(forceRefresh = false) {
    try {
      const aid = state.hubSelectedAgent || "product-manager";
      const url = `/api/agent-chat/commands${buildQuery({ project: state.projectId, agent: aid, refresh: forceRefresh ? 1 : "" })}`;
      const res = await fetch(url, { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      state.hubCommands = data.commands || [];
      if (state.hubSlashOpen) updateHubSlashMenu();
    } catch {
      // ignore transient errors
    }
  }

  function hideHubSlashMenu() {
    state.hubSlashOpen = false;
    state.hubSlashIdx = 0;
    state.hubSlashMatches = [];
    if (els.hubSlashMenu) {
      els.hubSlashMenu.style.display = "none";
      els.hubSlashMenu.innerHTML = "";
    }
  }

  function applyHubSlashSelection(cmd) {
    if (!cmd || !els.hubChatInput) return;
    els.hubChatInput.value = `/${cmd.name} `;
    hideHubSlashMenu();
    els.hubChatInput.focus();
  }

  function updateHubSlashMenu() {
    if (!els.hubSlashMenu || !els.hubChatInput) return;
    const raw = els.hubChatInput.value || "";
    const m = raw.match(/^\/([^\s]*)$/);
    if (!m) {
      hideHubSlashMenu();
      return;
    }
    const q = m[1].toLowerCase();
    const all = state.hubCommands || [];
    const matches = all
      .filter((c) => !q || c.name.toLowerCase().includes(q) || (c.description || "").toLowerCase().includes(q))
      .slice(0, 14);
    if (!matches.length) {
      hideHubSlashMenu();
      return;
    }
    state.hubSlashMatches = matches;
    state.hubSlashOpen = true;
    if (state.hubSlashIdx >= matches.length) state.hubSlashIdx = 0;
    if (state.hubSlashIdx < 0) state.hubSlashIdx = matches.length - 1;

    els.hubSlashMenu.innerHTML = matches
      .map((c, idx) => {
        const activeCls = idx === state.hubSlashIdx ? " active" : "";
        const src = c.source || "cmd";
        return `
          <button type="button" class="hub-slash-item${activeCls}" data-slash-idx="${idx}" role="option">
            <span class="hub-slash-name">/${esc(c.name)}</span>
            <span class="hub-slash-src src-${esc(src)}">${esc(src)}</span>
            <span class="hub-slash-desc">${esc(c.description || "")}</span>
          </button>
        `;
      })
      .join("");
    els.hubSlashMenu.style.display = "flex";
    els.hubSlashMenu.querySelectorAll(".hub-slash-item").forEach((btn) => {
      btn.addEventListener("mousedown", (ev) => {
        ev.preventDefault();
        const idx = Number(btn.dataset.slashIdx);
        applyHubSlashSelection(state.hubSlashMatches[idx]);
      });
      btn.addEventListener("click", (ev) => {
        ev.preventDefault();
        const idx = Number(btn.dataset.slashIdx);
        applyHubSlashSelection(state.hubSlashMatches[idx]);
      });
    });
  }

  async function fetchHubChat() {
    try {
      const aid = state.hubSelectedAgent || "product-manager";
      const url = `/api/agent-chat${buildQuery({ project: state.projectId, agent: aid })}`;
      const res = await fetch(url, { cache: "no-store" });
      if (!res.ok) return;
      const prevBusy = Boolean(state.hubChatData && state.hubChatData.busy);
      state.hubChatData = await res.json();
      if (!state.hubAgentModels[aid] && state.hubChatData.defaults) {
        state.hubAgentModels[aid] = { ...state.hubChatData.defaults };
      }
      renderHubChat();
      if (prevBusy && !state.hubChatData.busy) {
        fetchHubProfiles();
        fetchGithubPrs(true);
        fetchState();
      }
    } catch {
      // ignore transient errors
    }
  }

  function renderHubAttachmentsHtml(attachments) {
    if (!attachments || !attachments.length) return "";
    const parts = attachments.map((att) => {
      const url = att.url || "";
      const name = att.name || att.stored_name || "file";
      const sizeStr = att.size ? fmtBytes(att.size) : "";
      if (att.kind === "image" && url) {
        return `<div class="pm-img-card" data-full-src="${esc(url)}" data-full-cap="${esc(name)}" title="Click to enlarge"><img src="${esc(url)}" alt="${esc(name)}" loading="lazy" /><div class="pm-img-cap">${esc(name)}</div></div>`;
      }
      if (att.kind === "video" && url) {
        return `<div style="display:flex; flex-direction:column; gap:4px;"><video class="hub-msg-video" controls preload="metadata" src="${esc(url)}"></video><span style="font-size:11px; color:var(--text-muted);">🎬 ${esc(name)}${sizeStr ? ` (${esc(sizeStr)})` : ""}</span></div>`;
      }
      const icon = att.kind === "audio" ? "🎵" : "📄";
      return `<a class="hub-msg-file-chip" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${icon} <span>${esc(name)}</span>${sizeStr ? `<span class="hub-att-size">(${esc(sizeStr)})</span>` : ""}</a>`;
    });
    return `<div class="hub-msg-attachments">${parts.join("")}</div>`;
  }

  function renderHubAttachmentsTray() {
    if (!els.hubAttachmentsTray) return;
    const list = state.hubPendingAttachments || [];
    const up = state.hubUploadingCount || 0;
    if (!list.length && up <= 0) {
      els.hubAttachmentsTray.style.display = "none";
      els.hubAttachmentsTray.innerHTML = "";
      return;
    }
    const chips = list.map((att, idx) => {
      const thumb =
        att.kind === "image" && att.url
          ? `<img src="${esc(att.url)}" alt="${esc(att.name)}" />`
          : `<span>${att.kind === "video" ? "🎬" : att.kind === "audio" ? "🎵" : "📄"}</span>`;
      return `
        <div class="hub-att-chip" title="${esc(att.abs_path || att.name)}">
          ${thumb}
          <span class="hub-att-name">${esc(att.name)}</span>
          <span class="hub-att-size">${esc(fmtBytes(att.size || 0))}</span>
          <button class="hub-att-remove" type="button" data-att-idx="${idx}" title="Remove attachment">×</button>
        </div>
      `;
    });
    if (up > 0) {
      chips.push(`<div class="hub-att-chip"><span class="hub-att-name">Uploading ${up} file${up > 1 ? "s" : ""}...</span></div>`);
    }
    els.hubAttachmentsTray.innerHTML = chips.join("");
    els.hubAttachmentsTray.style.display = "flex";
    els.hubAttachmentsTray.querySelectorAll(".hub-att-remove").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.attIdx);
        if (!Number.isNaN(idx)) {
          state.hubPendingAttachments.splice(idx, 1);
          renderHubAttachmentsTray();
        }
      });
    });
  }

  async function uploadHubFiles(fileList) {
    const files = Array.from(fileList || []).filter(Boolean);
    if (!files.length) return;
    const aid = state.hubSelectedAgent || "product-manager";
    state.hubUploadingCount = (state.hubUploadingCount || 0) + files.length;
    renderHubAttachmentsTray();
    for (const file of files) {
      try {
        const url = `/api/agent-chat/upload${buildQuery({
          project: state.projectId,
          agent: aid,
          filename: file.name || "upload.bin",
        })}`;
        const res = await fetch(url, {
          method: "POST",
          headers: {
            "Content-Type": "application/octet-stream",
            "X-CSRF-Token": CSRF_TOKEN,
            "X-File-Type": file.type || "",
          },
          body: file,
        });
        const data = await res.json();
        if (res.ok && data.stored_name) {
          state.hubPendingAttachments.push(data);
        }
      } catch {
        // ignore single-file error
      } finally {
        state.hubUploadingCount = Math.max(0, (state.hubUploadingCount || 1) - 1);
        renderHubAttachmentsTray();
      }
    }
  }

  function renderHubChat() {
    const d = state.hubChatData;
    if (!d || !els.hubChatMessages) return;
    if (els.hubAgentTitle) els.hubAgentTitle.textContent = d.label || state.hubSelectedAgent;
    if (els.hubAgentDesc) {
      const cwdBit = d.cwd ? ` • ${d.cwd}` : "";
      els.hubAgentDesc.textContent = `${d.description || "Interactive pi.dev agent"}${cwdBit}`;
    }
    if (els.hubChatInput) {
      els.hubChatInput.placeholder = `Message ${d.label || state.hubSelectedAgent} (type / for pi.dev slash commands)...`;
      els.hubChatInput.disabled = !d.available;
    }
    syncHubModelSelectors();

    const busy = Boolean(d.busy);
    if (els.btnHubSend) els.btnHubSend.disabled = busy || !d.available;
    if (els.btnHubStop) els.btnHubStop.style.display = busy ? "" : "none";

    if (!d.available) {
      els.hubChatMessages.innerHTML = `<div class="empty-state">${esc(d.reason || "Unavailable")}</div>`;
      return;
    }

    const wasNearBottom =
      els.hubChatMessages.scrollHeight - els.hubChatMessages.scrollTop - els.hubChatMessages.clientHeight < 60;

    const msgs = d.messages || [];
    const htmlParts = msgs.map((m) => {
      const isUser = m.role === "user";
      const cls = isUser ? "pm-msg pm-msg-user" : "pm-msg pm-msg-assistant";
      const metaLeft = isUser ? "You" : `${d.label || state.hubSelectedAgent}${m.model ? ` · ${m.model}` : ""}`;
      const timeOnly = m.utc ? m.utc.slice(11, 19) + "Z" : "";
      const mediaHtml = !isUser ? renderPmMediaHtml(m) : renderHubAttachmentsHtml(m.attachments);
      return `
        <div class="${cls}">
          <div class="pm-msg-meta"><span>${esc(metaLeft)}</span><span>${esc(timeOnly)}</span></div>
          ${m.text ? `<div class="pm-msg-body">${renderChatMarkdown(m.text)}</div>` : ""}
          ${mediaHtml}
        </div>
      `;
    });

    if (busy) {
      const liveText = d.live_output || `${d.label || "Agent"} is working...`;
      htmlParts.push(`
        <div class="pm-msg pm-msg-assistant pm-msg-live">
          <div class="pm-msg-meta"><span>● ${esc(d.label || "Agent")} working...</span><span>${fmtDuration(d.elapsed_sec || 0)}</span></div>
          <div class="pm-msg-body">${renderChatMarkdown(liveText)}</div>
        </div>
      `);
    }

    if (!htmlParts.length) {
      els.hubChatMessages.innerHTML = `
        <div class="empty-state">
          <p>Start a centralized <code>pi.dev</code> session with <strong>${esc(d.label || state.hubSelectedAgent)}</strong>.</p>
          <p style="margin-top:6px;">Select any agent profile on the left (or dropdown on mobile) to switch roles while keeping separate persistent histories.</p>
        </div>
      `;
    } else {
      els.hubChatMessages.innerHTML = htmlParts.join("");
      els.hubChatMessages.querySelectorAll(".pm-img-card").forEach((card) => {
        card.addEventListener("click", () => openLightbox(card.dataset.fullSrc, card.dataset.fullCap));
      });
      if (wasNearBottom || busy) {
        els.hubChatMessages.scrollTop = els.hubChatMessages.scrollHeight;
      }
    }
  }

  async function sendHubMessage() {
    if (!els.hubChatInput) return;
    const text = els.hubChatInput.value.trim();
    const attachments = (state.hubPendingAttachments || []).slice();
    if (!text && !attachments.length) return;
    if (state.hubUploadingCount > 0) return;
    els.hubChatInput.value = "";
    state.hubPendingAttachments = [];
    renderHubAttachmentsTray();
    hideHubSlashMenu();
    const aid = state.hubSelectedAgent || "product-manager";
    const sel = state.hubAgentModels[aid] || { provider: "antigravity", model: "gemini-4-neon", thinking: "medium" };
    try {
      const res = await fetch("/api/agent-chat/send", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": CSRF_TOKEN },
        body: JSON.stringify({
          project: state.projectId,
          agent: aid,
          message: text,
          provider: sel.provider,
          model: sel.model,
          thinking: sel.thinking,
          attachments,
        }),
      });
      const data = await res.json();
      if (res.ok) {
        state.hubChatData = data;
        if (data.defaults && (text.startsWith("/model") || text.startsWith("/thinking"))) {
          state.hubAgentModels[aid] = { ...data.defaults };
        }
        renderHubChat();
        fetchHubProfiles();
      }
    } catch {
      // ignore
    }
  }

  function setActivePage(page) {
    state.activePage = page;
    if (els.appShell) els.appShell.dataset.page = page;
    if (els.pageSwitch) {
      els.pageSwitch.querySelectorAll(".page-switch-btn").forEach((b) => {
        b.classList.toggle("active", b.dataset.page === page);
      });
    }
    if (page === "agents") {
      setPmChatOpen(false);
      els.inspector.classList.add("collapsed");
      fetchHubProfiles().then(() => {
        fetchHubChat();
        fetchHubCommands();
      });
      if (!state.hubPollTimer) {
        state.hubPollTimer = setInterval(() => {
          if (state.activePage === "agents" || (state.hubChatData && state.hubChatData.busy)) {
            fetchHubChat();
            fetchHubProfiles();
          }
        }, 1800);
      }
    } else if (state.data) {
      requestAnimationFrame(() => drawEdges(state.data));
    }
  }

  async function fetchModels() {
    try {
      const url = `/api/models${buildQuery({ project: state.projectId })}`;
      const res = await fetch(url, { cache: "no-store" });
      if (!res.ok) return;
      state.modelCatalog = await res.json();
      if (!isUserEditingSelect()) {
        renderPrLaunchBar();
        if (state.data) {
          renderDelegationView(state.data);
          renderDAG(state.data);
          renderInspector(state.data);
        }
      }
      syncPmModelSelectors();
      syncHubModelSelectors();
    } catch {
      // ignore transient model fetch errors
    }
  }

  async function fetchGithubPrs(forceRefresh = false) {
    try {
      const url = `/api/github/prs${buildQuery({ project: state.projectId, refresh: forceRefresh ? 1 : 0 })}`;
      const res = await fetch(url, { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      state.githubPrs = data.prs || [];
      state.githubRepo = data.repo || null;
      state.githubCheckedUtc = data.checked_utc || null;

      if (state.githubPrs.length) {
        const exists = state.githubPrs.some((p) => p.number === state.selectedPrNumber);
        if (!exists) {
          const reqMatch = state.requestedPr ? state.githubPrs.find((p) => p.number === state.requestedPr) : null;
          const newMatch = state.githubPrs.find((p) => p.is_new);
          const pick = reqMatch || newMatch || state.githubPrs[0];
          state.selectedPrNumber = pick.number;
          if (state.requestedPr && pick.version && !state.version) {
            state.version = pick.version;
          }
        }
      } else {
        state.selectedPrNumber = null;
      }

      renderPrLaunchBar();
      if (forceRefresh) {
        await fetchState();
      }
    } catch {
      // ignore transient gh poll errors
    }
  }

  function isUserEditingSelect() {
    const active = document.activeElement;
    return Boolean(active && active.tagName === "SELECT" && active.classList.contains("stage-model-select"));
  }

  function getActiveVersionForOverrides(pr) {
    return (pr && pr.version) || (state.data && state.data.project && state.data.project.version) || state.version || "";
  }

  function resolveRoleSelection(pr, roleKey) {
    const defaults = (state.modelCatalog && state.modelCatalog.defaults) || {};
    const defCfg = defaults[roleKey] || { provider: "antigravity", model: "gemini-4-neon", thinking: "high" };
    const version = getActiveVersionForOverrides(pr);
    const savedRoles = (state.data && state.data.run_overrides && state.data.run_overrides.roles) || {};
    const savedSources = (state.data && state.data.run_overrides && state.data.run_overrides.sources) || {};
    const savedOv = savedRoles[roleKey] || null;
    const specOv = (pr && pr.spec_overrides && pr.spec_overrides[roleKey]) || null;
    const editKey = `${version || "default"}:${roleKey}`;
    const customOv = state.uiModelEdits[editKey] || null;

    const provider = (customOv && customOv.provider) || (savedOv && savedOv.provider) || (specOv && specOv.provider) || defCfg.provider;
    const model = (customOv && customOv.model) || (savedOv && savedOv.model) || (specOv && specOv.model) || defCfg.model;
    const thinking = (customOv && customOv.thinking) || (savedOv && savedOv.thinking) || (specOv && specOv.thinking) || defCfg.thinking;
    const source = customOv ? "custom" : savedOv ? savedSources[roleKey] || "custom" : specOv ? "spec" : "default";
    return { provider, model, thinking, source };
  }

  async function persistRoleOverride(version, roleKey, cfg) {
    const editKey = `${version || "default"}:${roleKey}`;
    state.uiModelEdits[editKey] = { provider: cfg.provider, model: cfg.model, thinking: cfg.thinking };

    const syncAllViews = () => {
      // Re-render all model pickers immediately (even if a select still held focus)
      renderPrLaunchBar(true);
      if (state.data) {
        renderDelegationView(state.data);
        renderDAG(state.data);
        renderInspector(state.data);
      }
    };

    // Optimistically update all sibling dropdowns (Provider -> Model list, badges, HUD pill) right away
    syncAllViews();

    if (version && state.projectId) {
      try {
        const res = await fetch("/api/pipeline/overrides", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": CSRF_TOKEN,
          },
          body: JSON.stringify({
            project: state.projectId,
            version,
            role: roleKey,
            provider: cfg.provider,
            model: cfg.model,
            thinking: cfg.thinking,
          }),
        });
        if (res.ok) {
          const saved = await res.json();
          if (state.data) {
            state.data.run_overrides = {
              version,
              roles: saved.roles || {},
              sources: saved.sources || {},
            };
          }
          state.prFeedback = `Saved ${roleKey} model: ${cfg.provider}/${cfg.model} (${cfg.thinking})`;
          state.prFeedbackType = "ok";
        }
      } catch {
        // local uiModelEdits still preserves selection for Start
      }
    }

    syncAllViews();
  }

  function buildSelectOptionsHtml(sel) {
    const providersMap = (state.modelCatalog && state.modelCatalog.providers) || {};
    const providerNames = Object.keys(providersMap);
    if (sel.provider && !providerNames.includes(sel.provider)) providerNames.unshift(sel.provider);

    const modelsForProv = [...(providersMap[sel.provider] || [])];
    if (sel.model && !modelsForProv.includes(sel.model)) modelsForProv.unshift(sel.model);

    const thinkingLevels = (state.modelCatalog && state.modelCatalog.thinking_levels) || ["off", "minimal", "low", "medium", "high", "xhigh"];
    return { providerNames, modelsForProv, thinkingLevels };
  }

  function buildRolePickerHtml(pr, roleDef) {
    const sel = resolveRoleSelection(pr, roleDef.key);
    const { providerNames, modelsForProv, thinkingLevels } = buildSelectOptionsHtml(sel);
    const srcLabel = sel.source === "custom" ? "Custom" : sel.source === "spec" ? "From Spec" : "Default";
    const srcClass = `src-${sel.source}`;

    return `
      <div class="pr-role-box" data-role="${esc(roleDef.key)}">
        <div class="pr-role-head">
          <span class="pr-role-name">${esc(roleDef.label)}</span>
          <span class="src-badge ${srcClass}">${esc(srcLabel)}</span>
        </div>
        <div class="pr-select-row">
          <select class="pr-select stage-model-select pr-sel-provider" data-role="${esc(roleDef.key)}" title="Provider">
            ${providerNames.map((p) => `<option value="${esc(p)}" ${p === sel.provider ? "selected" : ""}>${esc(p)}</option>`).join("")}
          </select>
          <select class="pr-select stage-model-select pr-sel-model" data-role="${esc(roleDef.key)}" title="Model">
            ${modelsForProv.map((m) => `<option value="${esc(m)}" ${m === sel.model ? "selected" : ""}>${esc(m)}</option>`).join("")}
          </select>
          <select class="pr-select stage-model-select pr-sel-thinking" data-role="${esc(roleDef.key)}" title="Thinking level">
            ${thinkingLevels.map((t) => `<option value="${esc(t)}" ${t === sel.thinking ? "selected" : ""}>${esc(t)}</option>`).join("")}
          </select>
        </div>
      </div>
    `;
  }

  async function triggerStageAction(stageId, roleKey, action) {
    const d = state.data;
    const version = (d && d.project && d.project.version) || state.version || "";
    const activePr = (state.githubPrs || []).find((p) => p.version === version) || null;
    const sel = roleKey ? resolveRoleSelection(activePr, roleKey) : { provider: "", model: "", thinking: "" };
    const actionVerb = action === "stop" ? "Stopping" : action === "resume" ? "Resuming" : "Starting";

    state.prFeedback = `${actionVerb} ${stageId}${action !== "stop" && sel.model ? ` with ${sel.provider}/${sel.model} (${sel.thinking})` : ""}...`;
    state.prFeedbackType = "";
    renderPrLaunchBar();

    try {
      const res = await fetch("/api/stage/action", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": CSRF_TOKEN,
        },
        body: JSON.stringify({
          project: state.projectId,
          version,
          stage_id: stageId,
          action,
          pr_number: activePr ? activePr.number : null,
          branch: activePr ? activePr.branch : `${version}-spec`,
          role: roleKey || "",
          provider: sel.provider || "",
          model: sel.model || "",
          thinking: sel.thinking || "",
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        state.prFeedback = data.error || `Stage ${action} failed for ${stageId} (HTTP ${res.status})`;
        state.prFeedbackType = "err";
      } else {
        state.prFeedback =
          action === "stop"
            ? `Stopped ${stageId} — you can now change its model and click Resume.`
            : `${action === "resume" ? "Resumed" : "Started"} ${stageId} (PID ${data.pid || "?"}) with ${sel.provider}/${sel.model} (${sel.thinking}).`;
        state.prFeedbackType = "ok";
      }
      await fetchGithubPrs(false);
      await fetchState();
    } catch (err) {
      state.prFeedback = `Error on ${stageId} ${action}: ${err.message}`;
      state.prFeedbackType = "err";
      renderPrLaunchBar();
    }
  }

  function bindStageActionButtons(containerEl) {
    containerEl.querySelectorAll(".btn-stage").forEach((btn) => {
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const stageId = btn.dataset.stageId;
        const roleKey = btn.dataset.roleKey || "";
        const action = btn.dataset.action;
        if (stageId && action) {
          triggerStageAction(stageId, roleKey, action);
        }
      });
    });
  }

  function renderStageActionsHtml(n, extraClass = "node-stage-actions") {
    if (!n.role_key) return "";
    const hasRunner = Boolean(state.data && state.data.pipeline && state.data.pipeline.has_pipeline_runner);
    if (!hasRunner) return "";
    const isRunning = n.status === "running";
    return `
      <div class="${extraClass}">
        <button class="btn-stage btn-stage-start" data-stage-id="${esc(n.id)}" data-role-key="${esc(n.role_key)}" data-action="start" ${isRunning ? "disabled" : ""} title="Start fresh with the selected model">Start</button>
        <button class="btn-stage btn-stage-stop" data-stage-id="${esc(n.id)}" data-role-key="${esc(n.role_key)}" data-action="stop" ${!isRunning ? "disabled" : ""} title="Stop running stage (preserves worktree so you can switch models & Resume)">Stop</button>
        <button class="btn-stage btn-stage-resume" data-stage-id="${esc(n.id)}" data-role-key="${esc(n.role_key)}" data-action="resume" ${isRunning ? "disabled" : ""} title="Resume stage from existing worktree using the selected model">Resume</button>
      </div>
    `;
  }

  function bindModelSelectContainer(containerEl, version) {
    containerEl.querySelectorAll(".pr-sel-provider, .pr-sel-model, .pr-sel-thinking").forEach((selEl) => {
      selEl.addEventListener("click", (ev) => ev.stopPropagation());
      selEl.addEventListener("mousedown", (ev) => ev.stopPropagation());
      selEl.addEventListener("change", (ev) => {
        ev.stopPropagation();
        const box = selEl.closest(".node-model-picker, .pr-role-box");
        const roleKey = (box && box.dataset.role) || selEl.dataset.role;
        if (!box || !roleKey) return;
        const provEl = box.querySelector(".pr-sel-provider");
        const modEl = box.querySelector(".pr-sel-model");
        const thinkEl = box.querySelector(".pr-sel-thinking");
        if (!provEl || !modEl || !thinkEl) return;
        const prov = provEl.value;
        let mod = modEl.value;
        const think = thinkEl.value;
        if (selEl.classList.contains("pr-sel-provider")) {
          const provModels = (state.modelCatalog && state.modelCatalog.providers && state.modelCatalog.providers[prov]) || [];
          if (provModels.length && !provModels.includes(mod)) {
            mod = provModels[0];
          }
        }
        persistRoleOverride(version, roleKey, { provider: prov, model: mod, thinking: think });
      });
    });
  }

  function renderPrLaunchBar(force = false) {
    if (!els.prLaunchBar || (!force && isUserEditingSelect())) return;
    const prs = state.githubPrs || [];
    const hasRunner = Boolean(state.data && state.data.pipeline && state.data.pipeline.has_pipeline_runner);
    if (!prs.length) {
      els.prLaunchBar.style.display = "none";
      return;
    }

    const pr = prs.find((p) => p.number === state.selectedPrNumber) || prs[0];
    state.selectedPrNumber = pr.number;
    const pStatus = pr.pipeline_status || "idle";
    const isRunning = pStatus === "running";
    const pillClass =
      pStatus === "running"
        ? "pr-running"
        : pStatus === "completed"
          ? "pr-completed"
          : pStatus === "failed"
            ? "pr-failed"
            : "";
    const pillText =
      pStatus === "running"
        ? `Pipeline Running (${pr.pipeline_phase || "active"})`
        : pStatus === "completed"
          ? "Pipeline Completed"
          : pStatus === "failed"
            ? "Pipeline Failed"
            : pr.is_new
              ? "New Spec PR Detected"
              : "Spec PR Ready";

    const specCount = Object.keys(pr.spec_overrides || {}).length;
    const specHint = specCount
      ? `${specCount} model selection${specCount === 1 ? "" : "s"} loaded from product spec`
      : "No overrides in product spec — using defaults";

    const prSelectorHtml =
      prs.length > 1
        ? `<select id="pr-picker-select" class="pr-select" style="width:auto;">
            ${prs.map((item) => `<option value="${item.number}" ${item.number === pr.number ? "selected" : ""}>PR #${item.number} (${esc(item.version)})</option>`).join("")}
          </select>`
        : "";

    const feedbackHtml = state.prFeedback
      ? `<div class="pr-feedback ${esc(state.prFeedbackType)}">${esc(state.prFeedback)}</div>`
      : pr.pipeline_error
        ? `<div class="pr-feedback err">${esc(pr.pipeline_error)}</div>`
        : "";

    els.prLaunchBar.style.display = "flex";
    els.prLaunchBar.innerHTML = `
      <div class="pr-launch-header">
        <div class="pr-launch-title-group">
          <span class="pr-pill ${pillClass}">${esc(pillText)}</span>
          ${prSelectorHtml}
          <a class="pr-link" href="${esc(pr.url)}" target="_blank" rel="noopener noreferrer">PR #${pr.number}: ${esc(pr.title)}</a>
          <span class="pr-meta">branch <code>${esc(pr.branch)}</code> • ${esc(specHint)}</span>
        </div>
        <div class="pr-launch-actions">
          ${
            isRunning
              ? `<button id="btn-stop-pipeline" class="btn-danger" ${state.pipelineBusy ? "disabled" : ""}>Stop Pipeline</button>`
              : `<button id="btn-start-pipeline" class="btn-primary" ${!hasRunner || state.pipelineBusy ? "disabled" : ""} title="${hasRunner ? "Start Software Architect -> Orchestrator -> Execution Pipeline" : "tools/orchestrator/pipeline.py not present in this repo"}">Start Pipeline (${esc(pr.version)})</button>`
          }
        </div>
      </div>
      ${feedbackHtml ? `<div>${feedbackHtml}</div>` : ""}
    `;

    const prSel = document.getElementById("pr-picker-select");
    if (prSel) {
      prSel.addEventListener("change", () => {
        state.selectedPrNumber = Number(prSel.value);
        state.prFeedback = "";
        const picked = state.githubPrs.find((p) => p.number === state.selectedPrNumber);
        if (picked && picked.version) {
          state.version = picked.version;
          fetchState();
        }
        renderPrLaunchBar();
      });
    }

    const startBtn = document.getElementById("btn-start-pipeline");
    if (startBtn) {
      startBtn.addEventListener("click", () => startPipelineForPr(pr));
    }
    const stopBtn = document.getElementById("btn-stop-pipeline");
    if (stopBtn) {
      stopBtn.addEventListener("click", () => stopPipelineForPr(pr));
    }
  }

  async function startPipelineForPr(pr) {
    state.pipelineBusy = true;
    state.prFeedback = `Starting Software Architect -> Orchestrator pipeline for ${pr.version}...`;
    state.prFeedbackType = "";
    renderPrLaunchBar();

    const overrides = {};
    for (const r of ALL_PIPELINE_ROLES) {
      const sel = resolveRoleSelection(pr, r.key);
      if (sel.source === "custom" || sel.source === "spec") {
        overrides[r.key] = { provider: sel.provider, model: sel.model, thinking: sel.thinking };
      }
    }

    try {
      const res = await fetch("/api/pipeline/start", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": CSRF_TOKEN,
        },
        body: JSON.stringify({
          project: state.projectId,
          pr_number: pr.number,
          version: pr.version,
          branch: pr.branch,
          head_sha: pr.head_sha,
          overrides,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        state.prFeedback = data.error || `Failed to start pipeline (HTTP ${res.status})`;
        state.prFeedbackType = "err";
      } else {
        state.version = pr.version;
        state.selectedId = "SOFTWARE-ARCHITECT";
        state.prFeedback = `Pipeline launched (PID ${data.pid}) — starting Software Architect for ${pr.version}.`;
        state.prFeedbackType = "ok";
        await fetchGithubPrs(false);
        await fetchState();
      }
    } catch (err) {
      state.prFeedback = `Error starting pipeline: ${err.message}`;
      state.prFeedbackType = "err";
    } finally {
      state.pipelineBusy = false;
      renderPrLaunchBar();
    }
  }

  async function stopPipelineForPr(pr) {
    state.pipelineBusy = true;
    state.prFeedback = `Stopping pipeline for ${pr.version}...`;
    state.prFeedbackType = "";
    renderPrLaunchBar();

    try {
      const res = await fetch("/api/pipeline/stop", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": CSRF_TOKEN,
        },
        body: JSON.stringify({
          project: state.projectId,
          version: pr.version,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        state.prFeedback = data.error || `Failed to stop pipeline (HTTP ${res.status})`;
        state.prFeedbackType = "err";
      } else {
        state.prFeedback = `Pipeline stopped for ${pr.version}.`;
        state.prFeedbackType = "ok";
        await fetchGithubPrs(false);
        await fetchState();
      }
    } catch (err) {
      state.prFeedback = `Error stopping pipeline: ${err.message}`;
      state.prFeedbackType = "err";
    } finally {
      state.pipelineBusy = false;
      renderPrLaunchBar();
    }
  }

  async function fetchState() {
    const url = `/api/state${buildQuery({ project: state.projectId, version: state.version })}`;
    try {
      const res = await fetch(url, { cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      state.data = data;
      state.projectId = data.project.id;
      state.version = data.project.version;
      state.lastUpdatedAt = Date.now();

      renderAll();

      if (state.selectedId) {
        const node = data.nodes.find((n) => n.id === state.selectedId);
        if (node) {
          if (state.inspDocMode === "brief" && node.brief_rel_path) {
            await fetchBrief(node.brief_rel_path);
          } else if (node.runs && node.runs.length) {
            const targetLog = state.selectedLogFile || node.runs[node.runs.length - 1].rel_path;
            await fetchLog(targetLog);
          }
        }
      }
    } catch (err) {
      els.projectSubtitle.textContent = `Error connecting: ${err.message}`;
    }
  }

  async function fetchLog(relPath) {
    if (!relPath) return;
    state.selectedLogFile = relPath;
    try {
      const url = `/api/log${buildQuery({ project: state.projectId, file: relPath, tail: 220 })}`;
      const res = await fetch(url, { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      state.logContent = data.content || "(empty log)";
      if (state.inspDocMode === "log") {
        const logEl = document.getElementById("insp-log-box");
        if (logEl) {
          const wasAtBottom = logEl.scrollHeight - logEl.scrollTop - logEl.clientHeight < 40;
          logEl.textContent = state.logContent;
          if (wasAtBottom) logEl.scrollTop = logEl.scrollHeight;
        }
      }
    } catch {
      // ignore transient log fetch errors
    }
  }

  async function fetchBrief(relPath) {
    if (!relPath) return;
    state.selectedBriefFile = relPath;
    try {
      const url = `/api/brief${buildQuery({ project: state.projectId, file: relPath })}`;
      const res = await fetch(url, { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      state.briefContent = data.content || "(empty brief)";
      if (state.inspDocMode === "brief") {
        const boxEl = document.getElementById("insp-log-box");
        if (boxEl) {
          boxEl.textContent = state.briefContent;
        }
      }
    } catch {
      // ignore transient brief fetch errors
    }
  }

  function openAgentInHub(agentId) {
    state.hubSelectedAgent = agentId || "product-manager";
    if (window.innerWidth <= 768 && els.mobileNav) {
      const agTab = els.mobileNav.querySelector('[data-view="agents"]');
      if (agTab) agTab.click();
    } else {
      setActivePage("agents");
    }
  }

  function ensureOffice3D() {
    if (state.office3d || !els.office3dCanvasHost || !els.office3dOverlay) return;
    if (typeof window.createAgentOffice3D !== "function") return;
    try {
      state.office3d = window.createAgentOffice3D(
        els.office3dCanvasHost,
        els.office3dOverlay,
        (nodeId, roleKey) => {
          if (nodeId) {
            selectStageNode(nodeId);
          } else if (roleKey === "product-manager") {
            openAgentInHub("product-manager");
          }
        }
      );
    } catch {
      // Fallback gracefully if WebGL is unavailable
      if (els.office3dSub) els.office3dSub.textContent = "3D WebGL unavailable — using HUD & DAG";
    }
  }

  function selectStageNode(id) {
    state.selectedId = id;
    state.selectedLogFile = null;
    state.selectedBriefFile = null;
    state.inspDocMode = "log";
    state.logContent = "Loading log...";
    state.briefContent = "Loading context packet...";
    els.inspector.classList.remove("collapsed");
    const node = (state.data && state.data.nodes || []).find((n) => n.id === id);
    if (node && !(node.runs && node.runs.length) && node.brief_rel_path) {
      state.inspDocMode = "brief";
    }
    if (state.data) {
      renderDelegationView(state.data);
      renderDAG(state.data);
      renderInspector(state.data);
    }
    if (node) {
      if (state.inspDocMode === "brief" && node.brief_rel_path) {
        fetchBrief(node.brief_rel_path);
      } else if (node.runs && node.runs.length) {
        fetchLog(node.runs[node.runs.length - 1].rel_path);
      }
    }
  }

  function roleDotColor(role) {
    const r = (role || "").toLowerCase();
    if (r.includes("product")) return "#14b8a6";
    if (r.includes("architect")) return "#7c3aed";
    if (r.includes("orchestrator")) return "#2563eb";
    if (r.includes("implementer")) return "#0ea5e9";
    if (r.includes("technical")) return "#10b981";
    if (r.includes("character")) return "#a855f7";
    if (r.includes("designer")) return "#f59e0b";
    if (r.includes("art") && r.includes("review")) return "#ec4899";
    if (r.includes("code") && r.includes("review")) return "#ef4444";
    return "#64748b";
  }

  function stageGateBadge(n) {
    const subs = n.substeps || [];
    if (n.status === "failed" || subs.some((s) => s.status === "failed")) {
      return { label: "Gate: Failed", cls: "gate-failed" };
    }
    if (n.status === "completed" || n.status === "merged") {
      return { label: "Gate: Approved", cls: "gate-approved" };
    }
    const runningSub = subs.find((s) => s.status === "running");
    if (runningSub) {
      return { label: `Gate: ${runningSub.label}`, cls: "gate-review" };
    }
    if (n.status === "running") {
      return { label: "Gate: Review", cls: "gate-review" };
    }
    if (n.status === "ready") {
      return { label: "Gate: Ready", cls: "gate-ready" };
    }
    return { label: "Gate: Pending", cls: "gate-pending" };
  }

  function stageHudStatusBadge(n) {
    if (n.status === "completed" || n.status === "merged") {
      return { label: "Completed", cls: "hud-st-done", progress: false };
    }
    if (n.status === "running") {
      return { label: "In Progress", cls: "hud-st-running", progress: true };
    }
    if (n.status === "ready") {
      return { label: "Ready", cls: "hud-st-ready", progress: false };
    }
    if (n.status === "failed") {
      return { label: "Failed", cls: "hud-st-failed", progress: false };
    }
    if (n.status === "blocked") {
      return { label: "Blocked", cls: "hud-st-waiting", progress: false };
    }
    return { label: "Waiting", cls: "hud-st-waiting", progress: false };
  }

  function pickHudTargetNode(nodes) {
    if (!nodes.length) return null;
    if (state.selectedId) {
      const sel = nodes.find((n) => n.id === state.selectedId);
      if (sel) return sel;
    }
    return (
      nodes.find((n) => n.status === "running") ||
      nodes.find((n) => n.status === "failed") ||
      nodes.find((n) => n.status === "ready") ||
      nodes[0]
    );
  }

  function selectHudActiveRows(nodes) {
    const picked = [];
    const seen = new Set();
    const add = (n) => {
      if (!n || seen.has(n.id)) return;
      seen.add(n.id);
      picked.push(n);
    };
    const completed = nodes.filter((n) => n.status === "completed" || n.status === "merged");
    if (completed.length) add(completed[completed.length - 1]);
    for (const n of nodes) if (n.status === "running") add(n);
    for (const n of nodes) if (n.status === "failed") add(n);
    for (const n of nodes) if (n.status === "ready" && picked.length < 4) add(n);
    for (const n of nodes) if (picked.length < 3) add(n);
    // Keep original pipeline order for crisp readability
    const order = new Map(nodes.map((n, i) => [n.id, i]));
    picked.sort((a, b) => (order.get(a.id) ?? 0) - (order.get(b.id) ?? 0));
    return picked;
  }

  function renderGlassHudRow(n, indexNum) {
    const colHex = roleDotColor(n.owner);
    const gate = stageGateBadge(n);
    const st = stageHudStatusBadge(n);
    const selCls = n.id === state.selectedId ? "selected" : "";
    const numStr = String(indexNum + 1).padStart(2, "0");
    return `
      <div class="glass-hud-row status-${esc(n.status)} ${selCls}" data-id="${esc(n.id)}">
        <span class="gh-num">${numStr}</span>
        <div class="gh-main">
          <span class="gh-title">${esc(n.title)}</span>
          <span class="gh-id">${esc(n.id)}</span>
        </div>
        <span class="gh-agent" title="${esc(n.owner)}">
          <span class="gh-status-dot status-${esc(n.status)}"></span>
          <span class="gh-avatar" style="background:${colHex}">${esc((n.owner || "A").slice(0, 1).toUpperCase())}</span>
          <span class="gh-role-name">${esc(n.owner)}</span>
        </span>
        <span class="gh-gate ${esc(gate.cls)}">${esc(gate.label)}</span>
        <span class="gh-status ${esc(st.cls)}">
          <span>${esc(st.label)}</span>
          ${st.progress ? '<span class="gh-prog-track"><span class="gh-prog-bar"></span></span>' : ""}
        </span>
      </div>
    `;
  }

  function renderDelegationView(d) {
    if (!els.delegationView || state.pipelineViewMode !== "delegation") return;
    ensureOffice3D();

    const nodes = d.nodes || [];
    if (state.office3d) {
      state.office3d.updateFromState(d, state.selectedId);
    }
    if (els.office3dTeamPill) {
      const runningCount = nodes.filter((n) => n.status === "running").length;
      els.office3dTeamPill.textContent = runningCount ? `👥 ${runningCount} Working` : `👥 9 Agents`;
    }
    if (els.office3dSub) {
      const ver = (d.project && d.project.version) || "No open PRs";
      els.office3dSub.textContent = `${d.project.display_name || d.project.name} · ${ver}`;
    }

    // Left Logs Rail (Activity | Technical)
    if (els.delegRailList) {
      if (state.delegRailTab === "technical") {
        const alerts = d.alerts || [];
        const ticks = (d.ticks || []).slice(-12).reverse();
        const items = [];
        for (const a of alerts.slice(0, 8)) {
          items.push(`
            <div class="deleg-log-entry">
              <div class="deleg-log-top">
                <span class="deleg-log-role"><span class="dot dot-failed"></span>ALERT</span>
                <span class="deleg-pill deleg-pill-fail">WARN</span>
              </div>
              <div class="deleg-log-msg">${esc(a)}</div>
            </div>
          `);
        }
        for (const t of ticks) {
          items.push(`
            <div class="deleg-log-entry">
              <div class="deleg-log-top">
                <span class="deleg-log-role"><span class="dot dot-completed"></span>WATCHDOG #${t.seq}</span>
                <span class="deleg-log-time">${esc((t.time || "").slice(11, 19))}</span>
              </div>
              <div class="deleg-log-badges">
                <span class="deleg-pill deleg-pill-info">${t.active} active</span>
                <span class="deleg-pill deleg-pill-ok">${t.tick_ms} ms</span>
                ${t.win ? `<span class="deleg-pill deleg-pill-info">${t.win} win</span>` : ""}
              </div>
            </div>
          `);
        }
        els.delegRailList.innerHTML = items.length
          ? items.join("")
          : `<div class="kanban-empty">NO TECHNICAL LOGS YET</div>`;
      } else {
        const tl = d.timeline || [];
        if (tl.length) {
          els.delegRailList.innerHTML = tl
            .slice(0, 30)
            .map((e) => {
              const pillCls = e.type === "complete" ? "deleg-pill-ok" : e.type === "fail" ? "deleg-pill-fail" : "deleg-pill-info";
              const col = roleDotColor(e.role || e.ticket);
              return `
                <div class="deleg-log-entry" data-ticket="${esc(e.ticket || "")}">
                  <div class="deleg-log-top">
                    <span class="deleg-log-role"><span class="dot" style="background:${col}"></span>${esc((e.role || e.ticket || "AGENT").toUpperCase())}</span>
                    <span class="deleg-log-time">${esc((e.time || "").slice(11, 19))}</span>
                  </div>
                  <div class="deleg-log-badges">
                    <span class="deleg-pill ${pillCls}">${esc(e.type)}</span>
                    ${e.model ? `<span class="deleg-pill deleg-pill-info">${esc(e.model)}</span>` : ""}
                  </div>
                  <div class="deleg-log-msg">${esc(e.message)}</div>
                </div>
              `;
            })
            .join("");
          els.delegRailList.querySelectorAll(".deleg-log-entry[data-ticket]").forEach((el) => {
            el.addEventListener("click", () => {
              if (el.dataset.ticket) selectStageNode(el.dataset.ticket);
            });
          });
        } else {
          // Show live stage summary when no runs have logged yet
          els.delegRailList.innerHTML = nodes.length
            ? nodes
                .slice(0, 14)
                .map((n) => {
                  const col = roleDotColor(n.owner);
                  const pillCls = n.status === "completed" || n.status === "merged" ? "deleg-pill-ok" : n.status === "failed" ? "deleg-pill-fail" : "deleg-pill-info";
                  return `
                    <div class="deleg-log-entry" data-ticket="${esc(n.id)}">
                      <div class="deleg-log-top">
                        <span class="deleg-log-role"><span class="dot" style="background:${col}"></span>${esc(n.id)}</span>
                        <span class="deleg-pill ${pillCls}">${esc(n.status)}</span>
                      </div>
                      <div class="deleg-log-msg">${esc(n.title)}</div>
                    </div>
                  `;
                })
                .join("")
            : `<div class="kanban-empty">NO OPEN PR ACTIVITY</div>`;
          els.delegRailList.querySelectorAll(".deleg-log-entry[data-ticket]").forEach((el) => {
            el.addEventListener("click", () => {
              if (el.dataset.ticket) selectStageNode(el.dataset.ticket);
            });
          });
        }
      }
    }

    // Option #10: Floating Frosted-Glass Bottom Command HUD
    if (els.glassHud && els.glassHudBody) {
      els.glassHud.classList.toggle("hidden", Boolean(state.glassHudHidden));
      els.glassHud.classList.toggle("collapsed", Boolean(state.glassHudCollapsed));
      if (els.btnGlassHudCollapse) {
        els.btnGlassHudCollapse.textContent = state.glassHudCollapsed ? "▴" : "▾";
      }
      if (els.glassHudTabs) {
        els.glassHudTabs.querySelectorAll(".glass-hud-tab").forEach((btn) => {
          btn.classList.toggle("active", btn.dataset.hudTab === state.glassHudTab);
        });
      }

      const targetNode = pickHudTargetNode(nodes);
      if (els.glassHudModelLabel) {
        if (targetNode) {
          const activePr = (state.githubPrs || []).find((p) => p.version === (d.project && d.project.version)) || null;
          const eff = targetNode.role_key ? resolveRoleSelection(activePr, targetNode.role_key) : targetNode;
          const ml = formatModelLabel(eff.model || targetNode.model, eff.thinking || targetNode.thinking, eff.provider || targetNode.provider);
          els.glassHudModelLabel.textContent = ml ? `Model: ${ml}` : `Model: ${targetNode.id}`;
        } else {
          els.glassHudModelLabel.textContent = "Model: Auto";
        }
      }
      if (els.glassHudActions) {
        els.glassHudActions.innerHTML = targetNode ? renderStageActionsHtml(targetNode, "glass-hud-stage-actions") : "";
        bindStageActionButtons(els.glassHudActions);
      }

      const indexMap = new Map(nodes.map((n, i) => [n.id, i]));
      const ver = d.project && d.project.version ? d.project.version : "";
      const prevHudScroll = els.glassHudBody.scrollTop;

      if (!nodes.length) {
        els.glassHudBody.innerHTML = `<div class="kanban-empty">NO OPEN PR STAGES YET</div>`;
      } else if (state.glassHudTab === "active") {
        const rows = selectHudActiveRows(nodes);
        els.glassHudBody.innerHTML = rows.map((n) => renderGlassHudRow(n, indexMap.get(n.id) ?? 0)).join("");
      } else if (state.glassHudTab === "all") {
        els.glassHudBody.innerHTML = nodes.map((n, idx) => renderGlassHudRow(n, idx)).join("");
      } else if (state.glassHudTab === "gates") {
        const withGates = nodes.filter((n) => n.substeps && n.substeps.length);
        const list = withGates.length ? withGates : nodes;
        els.glassHudBody.innerHTML = list
          .map((n) => {
            const colHex = roleDotColor(n.owner);
            const gate = stageGateBadge(n);
            const selCls = n.id === state.selectedId ? "selected" : "";
            return `
              <div class="glass-hud-gate-card ${selCls}" data-id="${esc(n.id)}">
                <div class="gh-gate-card-head">
                  <span class="gh-id">${esc(n.id)}</span>
                  <span class="gh-title">${esc(n.title)}</span>
                  <span class="gh-agent"><span class="gh-avatar" style="background:${colHex}">${esc((n.owner || "A").slice(0, 1).toUpperCase())}</span></span>
                  <span class="gh-gate ${esc(gate.cls)}">${esc(gate.label)}</span>
                </div>
                ${renderNodeSubsteps(n)}
              </div>
            `;
          })
          .join("");
      } else if (state.glassHudTab === "models") {
        els.glassHudBody.innerHTML = nodes
          .map((n) => {
            const colHex = roleDotColor(n.owner);
            const selCls = n.id === state.selectedId ? "selected" : "";
            return `
              <div class="glass-hud-model-card ${selCls}" data-id="${esc(n.id)}">
                <div class="gh-model-card-top">
                  <span class="gh-id">${esc(n.id)}</span>
                  <span class="gh-title">${esc(n.title)}</span>
                  <span class="gh-agent">
                    <span class="gh-avatar" style="background:${colHex}">${esc((n.owner || "A").slice(0, 1).toUpperCase())}</span>
                    <span class="gh-role-name">${esc(n.owner)}</span>
                  </span>
                  <span class="status-pill ${esc(n.status)}">${esc(n.status.toUpperCase())}</span>
                </div>
                <div class="gh-model-card-controls">
                  ${renderNodeModelPicker(n)}
                  ${renderStageActionsHtml(n, "node-stage-actions")}
                </div>
                ${renderColdReviewControls(n)}
              </div>
            `;
          })
          .join("");
        bindModelSelectContainer(els.glassHudBody, ver);
        bindStageActionButtons(els.glassHudBody);
      }

      els.glassHudBody.querySelectorAll(".glass-hud-row, .glass-hud-gate-card, .glass-hud-model-card").forEach((el) => {
        el.addEventListener("click", (e) => {
          if (e.target.closest("button, select, input, a")) return;
          selectStageNode(el.dataset.id);
        });
      });
      els.glassHudBody.scrollTop = prevHudScroll;
    }
  }

  function setPipelineViewMode(mode) {
    state.pipelineViewMode = mode;
    if (els.pipelineViewSwitch) {
      els.pipelineViewSwitch.querySelectorAll(".view-mode-btn").forEach((b) => {
        b.classList.toggle("active", b.dataset.mode === mode);
      });
    }
    const isDeleg = mode === "delegation";
    if (els.delegationView) els.delegationView.style.display = isDeleg ? "flex" : "none";
    if (els.dagScroll) els.dagScroll.style.display = isDeleg ? "none" : "";
    if (els.canvasHint) {
      els.canvasHint.textContent = isDeleg
        ? "Drag to orbit 3D office · Click any agent or floating HUD row to inspect & control"
        : "Click any agent card to inspect live file edits, commits & logs";
    }
    if (state.data) {
      if (isDeleg) {
        renderDelegationView(state.data);
        if (state.office3d) setTimeout(() => state.office3d.resize(), 40);
      } else {
        renderDAG(state.data);
      }
    }
  }

  function renderAll() {
    const d = state.data;
    if (!d) return;

    // Header
    els.projectName.textContent = d.project.display_name || d.project.name;
    const pipe = d.pipeline || {};
    const srcTag = d.project.version_source === "github" ? "  •  GitHub Open PRs" : "";
    const toolkitTag = pipe.orchestrator_toolkit ? "  •  DAG Toolkit" : "";
    const verDisplay = d.project.version || "No open PRs";
    const locDisplay = d.project.local_cloned === false ? "GitHub only (not cloned locally)" : d.project.path;
    els.projectSubtitle.textContent = `${locDisplay}  •  ${verDisplay}${srcTag}${toolkitTag}`;

    if (els.btnCloneProject) {
      els.btnCloneProject.style.display = d.project.local_cloned === false && d.project.github_slug ? "" : "none";
    }

    const wd = d.watchdog || {};
    const wdh = d.watchdog_health || {};
    const wdAlive = Boolean(wdh.healthy);
    els.watchdogDot.classList.toggle("alive", wdAlive);

    // Sync Auto-Start PRs toggle with server state (off by default on boot)
    if (d.automation && els.autoStartPrs && els.autoStartWrap) {
      const armed = Boolean(d.automation.enabled);
      els.autoStartPrs.checked = armed;
      els.autoStartWrap.classList.toggle("armed", armed);
      if (els.autoStartLabel) {
        els.autoStartLabel.textContent = armed ? "Auto-Start: ON" : "Auto-Start PRs";
      }
      const ev = d.automation.last_event;
      if (ev && ev.started && !state.prFeedback) {
        state.prFeedback = `Auto-started PR #${ev.pr_number} (${ev.version}, PID ${ev.pid || "?"}) at ${ev.time_utc}`;
        state.prFeedbackType = "ok";
      }
    }

    // Project dropdown (always visible across all GitHub owner repos + local projects)
    const projects = d.projects || [];
    if (projects.length) {
      els.projectSelect.style.display = "";
      const projKey = projects
        .map((p) => `${p.id}:${p.active_count}:${p.watchdog_healthy}:${p.local_cloned}`)
        .join("|");
      if (els.projectSelect.dataset.key !== projKey) {
        els.projectSelect.dataset.key = projKey;
        els.projectSelect.innerHTML = projects
          .map((p) => {
            const label = p.display_name || p.name;
            const indicator =
              p.local_cloned === false
                ? " (GitHub only)"
                : p.active_count > 0
                  ? ` (${p.active_count} active)`
                  : p.watchdog_healthy
                    ? " (live)"
                    : "";
            return `<option value="${esc(p.id)}" ${p.id === d.project.id ? "selected" : ""}>${esc(label)}${esc(indicator)}</option>`;
          })
          .join("");
      } else {
        els.projectSelect.value = d.project.id;
      }
    } else {
      els.projectSelect.style.display = "none";
    }

    // Version dropdown (tracked strictly from OPEN GitHub PRs when repo has a GitHub remote)
    const versions = d.project.versions || [];
    const vMeta = d.project.version_meta || {};
    const verKey = versions.length
      ? versions
          .map((v) => {
            const m = vMeta[v];
            return m ? `${v}:${m.state}:${m.pr_number}` : v;
          })
          .join("|")
      : "__empty__";
    if (els.versionSelect.dataset.key !== verKey) {
      els.versionSelect.dataset.key = verKey;
      if (!versions.length) {
        els.versionSelect.innerHTML = `<option value="">No open PRs</option>`;
        els.versionSelect.disabled = true;
      } else {
        els.versionSelect.disabled = false;
        els.versionSelect.innerHTML = versions
          .map((v) => {
            const m = vMeta[v];
            const suffix = m && m.pr_number ? ` (PR #${m.pr_number})` : "";
            return `<option value="${esc(v)}" ${v === d.project.version ? "selected" : ""}>${esc(v)}${esc(suffix)}</option>`;
          })
          .join("");
      }
    } else if (versions.length) {
      els.versionSelect.value = d.project.version;
    }

    // Summary pills
    const s = d.summary || {};
    els.summaryPills.innerHTML = `
      <span class="stat-pill running">${s.running || 0} Running</span>
      <span class="stat-pill completed">${s.completed || 0} / ${s.total || 0} Done</span>
      <span class="stat-pill">${s.ready || 0} Ready${s.next_wave ? ` (${s.next_wave} Wave)` : ""}</span>
      ${s.failed ? `<span class="stat-pill failed">${s.failed} Failed</span>` : ""}
    `;

    // Hub strip: Watchdog
    const verLabel = wdh.version ? `v${wdh.version} ` : "";
    if (wd.state) {
      const staleNote = wdh.stale ? " [STALE]" : wdh.state === "RUNNING" && !wdh.pid_alive ? " [DEAD PID]" : "";
      els.hubWatchdog.textContent = `${verLabel}${wd.state}${staleNote}  •  hb #${wd.heartbeat_seq ?? "--"} (${wd.tick_ms ?? "--"} ms)`;
    } else {
      els.hubWatchdog.textContent = "IDLE / Offline";
    }
    if (els.mobileHubSummary) {
      const isOpen = els.hubStrip && els.hubStrip.classList.contains("mobile-open");
      els.mobileHubSummary.textContent = `${wd.state || "IDLE"} · ${isOpen ? "Hide ▴" : "Details ▾"}`;
    }

    // Hub strip: Active Agents
    const runningNodes = (d.nodes || []).filter((n) => n.status === "running");
    const nextWave = (d.dag_plan && d.dag_plan.next_wave) || [];
    if (runningNodes.length) {
      els.hubActive.textContent = runningNodes
        .map((n) => `${n.id}${n.hardware_flag === "GRANTED" ? " [HW]" : ""} (${n.owner})`)
        .join(", ");
    } else if (nextWave.length) {
      els.hubActive.textContent = `Idle  •  Next wave: ${nextWave.join(", ")}`;
    } else {
      els.hubActive.textContent = "None active";
    }

    // Hub strip: External / Windows Workers
    const crashCount = (wdh.crash_dialogs || []).length;
    const probeWarn = wdh.win_probe_ok === false ? "  •  probe ERR" : "";
    const crashNote = crashCount ? `  •  ${crashCount} crash dialog${crashCount === 1 ? "" : "s"}` : "";
    els.hubWin.textContent = `${wd.win_workers ?? 0} active${wd.win_names && wd.win_names.length ? ` (${wd.win_names.join(", ")})` : ""}${crashNote}${probeWarn}`;

    // Hub strip: Pipeline & Environment
    if (els.hubPipeline) {
      if (pipe.mirror_configured || pipe.has_uproject || pipe.ue_step_chaining) {
        let mirrorLabel = "Direct (no mirror)";
        if (pipe.mirror_configured) {
          const warmParts = [
            pipe.warm_intermediate ? "Int" : null,
            pipe.warm_cooked ? "Cook" : null,
            pipe.warm_ddc ? "DDC" : null,
          ].filter(Boolean);
          if (pipe.mirror_exists && warmParts.length) {
            mirrorLabel = `Mirror Warm (${warmParts.join("/")})`;
          } else if (pipe.mirror_exists) {
            mirrorLabel = "Mirror Cold";
          } else {
            mirrorLabel = "Mirror Pending";
          }
        }
        const extras = [
          pipe.playtest_config || null,
          pipe.batch_playtest ? "Batch PT" : null,
          pipe.ue_step_chaining ? "UE-Chain" : null,
        ].filter(Boolean);
        els.hubPipeline.textContent = extras.length ? `${mirrorLabel}  •  ${extras.join(" · ")}` : mirrorLabel;
      } else {
        const wtCount = (d.worktrees || []).length;
        const modeLabel = pipe.orchestrator_toolkit ? "DAG Toolkit" : "Log Monitor";
        els.hubPipeline.textContent = `${modeLabel}  •  ${wtCount} worktree${wtCount === 1 ? "" : "s"}`;
      }
    }

    // Hub strip: Disk
    const disk = wd.disk_free_gb || {};
    const repoGb = disk.repo != null ? `${disk.repo} GB repo` : "";
    const buildKey = Object.keys(disk).find((k) => k !== "repo");
    const buildGb = buildKey ? `${disk[buildKey]} GB build` : "";
    els.hubDisk.textContent = [repoGb, buildGb].filter(Boolean).join("  •  ") || "--";

    if (!isUserEditingSelect()) {
      renderPrLaunchBar();
      renderDelegationView(d);
      renderDAG(d);
      renderInspector(d);
    }
    renderBottomTabs(d);
    updateClock();
  }

  function renderDAG(d) {
    const colMap = new Map();
    for (const n of d.nodes || []) {
      const idx = n.group_index ?? 99;
      if (!colMap.has(idx)) {
        colMap.set(idx, {
          index: idx,
          name: n.group_name || `Stage ${idx}`,
          parallel: Boolean(n.parallel),
          nodes: [],
        });
      }
      colMap.get(idx).nodes.push(n);
    }

    const cols = Array.from(colMap.values()).sort((a, b) => a.index - b.index);

    if (!cols.length) {
      const emptyMsg =
        d.project.version_source === "github" && !d.project.version
          ? `No open <code>vX.Y.Z-spec</code> / <code>vX.Y.Z-impl</code> pull requests detected on GitHub for <strong>${esc(d.project.name)}</strong>.`
          : `No tasks or technical spec detected for <strong>${esc(d.project.name)}</strong> (${esc(d.project.version)}).`;
      els.dagColumns.innerHTML = `<div class="empty-state" style="padding:32px;">${emptyMsg}</div>`;
      els.dagEdges.innerHTML = "";
      return;
    }

    els.dagColumns.innerHTML = cols
      .map((col) => {
        const cardsHtml = col.nodes.map((n) => renderNodeCard(n)).join("");
        return `
          <div class="dag-col">
            <div class="col-header">
              <span class="col-title">${esc(col.name)}</span>
              ${col.parallel ? `<span class="badge-parallel">PARALLEL</span>` : ""}
            </div>
            <div class="col-cards ${col.parallel && col.nodes.length > 1 ? "parallel-box" : ""}">
              ${cardsHtml}
            </div>
          </div>
        `;
      })
      .join("");

    els.dagColumns.querySelectorAll(".node-card").forEach((card) => {
      card.addEventListener("click", () => selectStageNode(card.dataset.id));
    });

    bindModelSelectContainer(els.dagColumns, d.project && d.project.version ? d.project.version : "");
    bindStageActionButtons(els.dagColumns);

    requestAnimationFrame(() => drawEdges(d));
  }

  function renderNodeModelPicker(n) {
    if (!n.role_key) return "";
    const activePr = (state.githubPrs || []).find((p) => p.version === (state.data && state.data.project && state.data.project.version)) || null;
    const sel = resolveRoleSelection(activePr, n.role_key);
    const { providerNames, modelsForProv, thinkingLevels } = buildSelectOptionsHtml(sel);
    const srcLabel = sel.source === "custom" ? "Custom" : sel.source === "spec" ? "From Spec" : "Default";
    const srcClass = `src-${sel.source}`;
    const locked = n.status === "running";
    const disAttr = locked ? "disabled" : "";

    return `
      <div class="node-model-picker" data-role="${esc(n.role_key)}">
        <div class="node-model-picker-head">
          <span>Model (${esc(n.role_key)})</span>
          <span class="src-badge ${srcClass}">${esc(srcLabel)}</span>
        </div>
        <div class="node-select-row">
          <select class="node-select stage-model-select pr-sel-provider" data-role="${esc(n.role_key)}" title="Provider" ${disAttr}>
            ${providerNames.map((p) => `<option value="${esc(p)}" ${p === sel.provider ? "selected" : ""}>${esc(p)}</option>`).join("")}
          </select>
          <select class="node-select stage-model-select pr-sel-model" data-role="${esc(n.role_key)}" title="Model" ${disAttr}>
            ${modelsForProv.map((m) => `<option value="${esc(m)}" ${m === sel.model ? "selected" : ""}>${esc(m)}</option>`).join("")}
          </select>
          <select class="node-select stage-model-select pr-sel-thinking" data-role="${esc(n.role_key)}" title="Thinking" ${disAttr}>
            ${thinkingLevels.map((t) => `<option value="${esc(t)}" ${t === sel.thinking ? "selected" : ""}>${esc(t)}</option>`).join("")}
          </select>
        </div>
      </div>
    `;
  }

  function renderColdReviewControls(n) {
    if (!n || (n.id !== "SOFTWARE-ARCHITECT" && !n.cold_review_stage)) return "";
    const crStage = n.cold_review_stage || {
      id: "ARCHITECT-COLD-REVIEW",
      role_key: "architect-cold-review",
      label: "Independent Cold Review",
      status: (n.architect_details && n.architect_details.cold_review && n.architect_details.cold_review.status) || "pending",
    };
    const crNodeLike = {
      id: crStage.id || "ARCHITECT-COLD-REVIEW",
      role_key: crStage.role_key || "architect-cold-review",
      status: crStage.status || "pending",
    };
    return `
      <div class="cold-review-subpanel" data-stage-sub="ARCHITECT-COLD-REVIEW">
        <div class="cold-review-subpanel-head">
          <span class="cold-review-subpanel-title">🔍 Independent Cold Review</span>
          <span class="status-pill ${esc(crNodeLike.status)}">${esc(crNodeLike.status.toUpperCase())}</span>
        </div>
        <div class="cold-review-subpanel-controls">
          ${renderNodeModelPicker(crNodeLike)}
          ${renderStageActionsHtml(crNodeLike, "node-stage-actions")}
        </div>
      </div>
    `;
  }

  function renderNodeSubsteps(n) {
    if (!n.substeps || !n.substeps.length) return "";
    const rows = n.substeps
      .map(
        (s) => `
        <div class="substep-row" title="${esc(s.label)}: ${esc(s.detail)}">
          <span class="substep-left">
            <span class="substep-dot ${esc(s.status)}"></span>
            <span>${esc(s.label)}</span>
          </span>
          <span class="substep-detail">${esc(s.detail)}</span>
        </div>`
      )
      .join("");
    return `<div class="node-substeps">${rows}</div>`;
  }

  function renderNodeCard(n) {
    const selected = n.id === state.selectedId ? "selected" : "";
    const statusLabel = n.status === "merged" ? "MERGED" : n.status.toUpperCase();
    const lastRun = n.runs && n.runs.length ? n.runs[n.runs.length - 1] : null;
    const live = n.live;
    const act = n.active_meta;

    const modelText = formatModelLabel(n.model, n.thinking, "");
    const waveBadge = n.next_wave && n.status === "ready" ? `<span class="badge-wave">NEXT WAVE</span>` : "";
    const hwBadge =
      n.hardware_flag === "GRANTED"
        ? `<span class="badge-hw badge-hw-granted">HW: GRANTED</span>`
        : n.needs_hardware && n.status === "ready"
          ? `<span class="badge-hw badge-hw-deferred">HW: DEFERRED</span>`
          : "";
    const alertBadge =
      live && live.pattern_alerts && live.pattern_alerts.length
        ? `<span class="badge-alert">${live.pattern_alerts.length} ALERT</span>`
        : "";

    let footerHtml = "";
    if (n.status === "running" && live) {
      const maxWall = (act && act.max_wall_sec) || 7200;
      const pct = Math.min(100, Math.round(((live.elapsed_sec || 0) / maxWall) * 100));
      const dirty = n.git && n.git.dirty_count ? `<span class="dirty-tag">${n.git.dirty_count} edited</span>` : `<span>clean</span>`;
      const attemptNum = live.attempt ?? (act && act.attempt) ?? 1;
      const rescues = live.bridge_rescues ? ` • ${live.bridge_rescues}r` : "";
      footerHtml = `
        <div class="live-bar-wrap"><div class="live-bar" style="width:${pct}%"></div></div>
        <div class="footer-row">
          <span>⏱ ${fmtDuration(live.elapsed_sec)}</span>
          ${dirty}
        </div>
        <div class="footer-row">
          <span>idle ${live.idle_sec ?? 0}s • fs ${live.fs_idle_sec ?? 0}s${rescues}</span>
          <span>try ${attemptNum}</span>
        </div>
      `;
    } else if (n.status === "completed" || n.status === "merged") {
      const dur = lastRun && lastRun.duration_sec != null ? fmtDuration(lastRun.duration_sec) : "--";
      const commit = n.git && n.git.commits && n.git.commits[0];
      footerHtml = `
        <div class="footer-row">
          <span>✓ ${dur}</span>
          <span>${n.runs.length} run${n.runs.length === 1 ? "" : "s"}</span>
        </div>
        ${commit ? `<div class="commit-tag" title="${esc(commit.subject)}">${esc(commit.sha)} ${esc(commit.subject)}</div>` : ""}
      `;
    } else if (n.status === "failed") {
      footerHtml = `
        <div class="footer-row">
          <span style="color:var(--failed)">Exit ${lastRun && lastRun.exit_code != null ? lastRun.exit_code : "?"}</span>
          <span>${n.runs.length} attempt${n.runs.length === 1 ? "" : "s"}</span>
        </div>
      `;
    } else if (n.block_reason) {
      footerHtml = `<div class="footer-row"><span style="color:var(--ready)">⚠ ${esc(n.block_reason)}</span></div>`;
    } else {
      const deps = n.depends_on && n.depends_on.length ? `← ${n.depends_on.join(", ")}` : "No dependencies";
      footerHtml = `<div class="footer-row"><span>${esc(deps)}</span></div>`;
    }

    return `
      <div class="node-card status-${esc(n.status)} kind-${esc(n.kind)} ${selected}" data-id="${esc(n.id)}">
        <div class="node-top">
          <span class="node-id">
            <span class="status-dot ${esc(n.status)}"></span>
            ${esc(n.id)}
          </span>
          <span class="status-pill ${esc(n.status)}">${esc(statusLabel)}</span>
        </div>
        <div class="node-meta-row">
          <span class="role-badge ${roleClass(n.owner)}">${esc(n.owner)}</span>
          ${modelText ? `<span class="model-badge">${esc(modelText)}</span>` : ""}
          ${waveBadge}
          ${hwBadge}
          ${alertBadge}
        </div>
        <div class="node-title" title="${esc(n.title)}">${esc(n.title)}</div>
        ${renderNodeSubsteps(n)}
        ${renderNodeModelPicker(n)}
        ${renderStageActionsHtml(n, "node-stage-actions")}
        ${renderColdReviewControls(n)}
        <div class="node-footer">${footerHtml}</div>
      </div>
    `;
  }

  function drawEdges(d) {
    if (window.innerWidth <= 768) {
      els.dagEdges.innerHTML = "";
      return;
    }
    const stageRect = els.dagStage.getBoundingClientRect();
    const svg = els.dagEdges;
    svg.setAttribute("width", String(els.dagStage.scrollWidth));
    svg.setAttribute("height", String(els.dagStage.scrollHeight));

    const posMap = new Map();
    els.dagColumns.querySelectorAll(".node-card").forEach((el) => {
      const r = el.getBoundingClientRect();
      posMap.set(el.dataset.id, {
        left: r.left - stageRect.left,
        right: r.right - stageRect.left,
        cy: r.top - stageRect.top + r.height / 2,
      });
    });

    const selected = state.selectedId;
    const paths = [];

    for (const e of d.edges || []) {
      const a = posMap.get(e.from);
      const b = posMap.get(e.to);
      if (!a || !b) continue;

      const x1 = a.right;
      const y1 = a.cy;
      const x2 = b.left;
      const y2 = b.cy;
      const dx = Math.max(36, (x2 - x1) * 0.48);

      const classes = ["dag-edge"];
      if (e.active) classes.push("active");
      else if (e.done) classes.push("done");

      if (selected) {
        if (e.from === selected || e.to === selected) classes.push("highlight");
        else classes.push("dim");
      }

      const dAttr = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
      paths.push(`<path class="${classes.join(" ")}" d="${dAttr}" />`);
    }

    svg.innerHTML = paths.join("");
  }

  function renderInspector(d) {
    if (!state.selectedId) return;
    const n = (d.nodes || []).find((x) => x.id === state.selectedId);
    if (!n) return;

    els.inspId.innerHTML = `
      <span class="status-dot ${esc(n.status)}"></span>
      <span>${esc(n.id)}</span>
      <span class="status-pill ${esc(n.status)}">${esc(n.status.toUpperCase())}</span>
    `;
    els.inspTitle.textContent = n.title;

    const live = n.live;
    const act = n.active_meta;
    const git = n.git || {};
    const modelText = formatModelLabel(n.model, n.thinking, n.provider) || "Pending";

    let sections = "";

    sections += `
      <div class="insp-section">
        <h3>Agent Assignment</h3>
        <div class="kv-grid">
          <div class="kv-item"><div class="kv-k">Role</div><div class="kv-v">${esc(n.owner)}</div></div>
          <div class="kv-item"><div class="kv-k">Model</div><div class="kv-v">${esc(modelText)}</div></div>
          <div class="kv-item"><div class="kv-k">Stage</div><div class="kv-v">${esc(n.group_name)}</div></div>
          <div class="kv-item"><div class="kv-k">Branch</div><div class="kv-v">${esc(n.branch || "--")}</div></div>
          <div class="kv-item"><div class="kv-k">Runtime / HW</div><div class="kv-v">${esc(n.runtime || "default")} • ${esc(n.hardware_flag || (n.needs_hardware ? "HW" : "CPU"))}</div></div>
          <div class="kv-item"><div class="kv-k">Context Packet</div><div class="kv-v">${n.brief_rel_path ? fmtBytes(n.brief_bytes) : "Not built yet"}</div></div>
        </div>
        ${n.mirror_dir ? `<div style="margin-top:6px; font-size:11px; color:var(--text-dim);">Mirror: <code>${esc(n.mirror_dir)}</code></div>` : ""}
      </div>
    `;

    if (n.architect_details) {
      const ad = n.architect_details;
      const stepsRows = (ad.substeps || [])
        .map(
          (s) => `
          <div class="substep-row" style="padding:5px 8px; font-size:11.5px;">
            <span class="substep-left">
              <span class="substep-dot ${esc(s.status)}"></span>
              <span>${esc(s.label)}</span>
            </span>
            <span class="substep-detail" style="max-width:none; font-size:11px;">${esc(s.detail)}</span>
          </div>`
        )
        .join("");

      const gatesList = ad.gates || [];
      const gatesTable = gatesList.length
        ? `
          <table class="gate-mini-table">
            <thead><tr><th>Gate</th><th>Decision</th><th>Findings (C/H/M/L)</th></tr></thead>
            <tbody>
              ${gatesList
                .map((g) => {
                  const cls = g.decision === "PASS" ? "gate-pass" : g.decision === "BLOCKED" ? "gate-blocked" : "gate-fail";
                  const fStr = g.findings
                    ? `${g.findings.critical}/${g.findings.high}/${g.findings.medium}/${g.findings.low}`
                    : "—";
                  return `<tr><td>${esc(g.name)}</td><td class="${cls}">${esc(g.decision)}</td><td>${esc(fStr)}</td></tr>`;
                })
                .join("")}
            </tbody>
          </table>`
        : `<div style="font-size:11px; color:var(--text-dim); margin-top:4px;">No deterministic gate output recorded yet.</div>`;

      const cr = ad.cold_review || {};
      const crStatusLabel = cr.verdict || (cr.status ? cr.status.toUpperCase() : "PENDING");
      const crFindingsStr = cr.findings != null ? ` • ${cr.findings} finding${cr.findings === 1 ? "" : "s"}` : "";
      const crSummaryHtml = cr.summary
        ? `<div style="margin-top:4px; font-size:11px; color:var(--text-muted);">${esc(cr.summary)}</div>`
        : "";

      const app = ad.approval || {};
      const delTxt = app.delegated_decisions
        ? `${app.delegated_decisions} delegated product decision${app.delegated_decisions === 1 ? "" : "s"} logged`
        : "No delegated product decisions";
      const handoffHtml = app.handoff_note
        ? `<div style="margin-top:4px; font-size:11px; color:var(--text-muted);">${esc(app.handoff_note)}</div>`
        : "";

      sections += `
        <div class="insp-section">
          <h3>Architect Verification Breakdown</h3>
          <div style="display:flex; flex-direction:column; gap:4px; margin-bottom:10px;">${stepsRows}</div>
          <div class="kv-k" style="margin-top:6px;">Deterministic Quality Gates (RA + SP)</div>
          ${gatesTable}
          <div class="kv-grid" style="margin-top:10px;">
            <div class="kv-item"><div class="kv-k">Cold Independent Review</div><div class="kv-v">${esc(crStatusLabel)}${cr.passes ? ` (Pass ${cr.passes})` : ""}${esc(crFindingsStr)}</div></div>
            <div class="kv-item"><div class="kv-k">Delegated Decisions</div><div class="kv-v">${esc(delTxt)}</div></div>
          </div>
          ${crSummaryHtml}
          ${handoffHtml}
          ${renderColdReviewControls(n)}
        </div>
      `;
    } else if (n.stage_details) {
      const sd = n.stage_details;
      const stepsRows = (sd.substeps || [])
        .map(
          (s) => `
          <div class="substep-row" style="padding:5px 8px; font-size:11.5px;">
            <span class="substep-left">
              <span class="substep-dot ${esc(s.status)}"></span>
              <span>${esc(s.label)}</span>
            </span>
            <span class="substep-detail" style="max-width:none; font-size:11px;">${esc(s.detail)}</span>
          </div>`
        )
        .join("");

      const gatesList = sd.gates || [];
      const gatesHtml = gatesList.length
        ? `
          <div class="kv-k" style="margin-top:8px;">Deterministic Quality Gates</div>
          <table class="gate-mini-table">
            <thead><tr><th>Gate</th><th>Decision</th><th>Findings (C/H/M/L)</th></tr></thead>
            <tbody>
              ${gatesList
                .map((g) => {
                  const cls = g.decision === "PASS" ? "gate-pass" : g.decision === "BLOCKED" ? "gate-blocked" : "gate-fail";
                  const fStr = g.findings
                    ? `${g.findings.critical}/${g.findings.high}/${g.findings.medium}/${g.findings.low}`
                    : "—";
                  return `<tr><td>${esc(g.name)}</td><td class="${cls}">${esc(g.decision)}</td><td>${esc(fStr)}</td></tr>`;
                })
                .join("")}
            </tbody>
          </table>`
        : "";

      const metricsHtml =
        sd.metrics && sd.metrics.length
          ? `
            <div class="kv-grid" style="margin-top:8px;">
              ${sd.metrics
                .map((m) => `<div class="kv-item"><div class="kv-k">${esc(m.label)}</div><div class="kv-v">${esc(m.value)}</div></div>`)
                .join("")}
            </div>`
          : "";

      sections += `
        <div class="insp-section">
          <h3>${esc(sd.title || "Stage Gates & Verification")}</h3>
          <div style="display:flex; flex-direction:column; gap:4px;">${stepsRows}</div>
          ${gatesHtml}
          ${metricsHtml}
          ${n.cold_review_stage ? renderColdReviewControls(n) : ""}
        </div>
      `;
    }

    if (n.id === "PRODUCT-MANAGER" || n.id === "PR-SPEC") {
      sections += `
        <div class="insp-section">
          <h3>Product Manager Consultation</h3>
          <button id="btn-insp-open-pm" class="btn-primary" style="width:100%;" type="button">💬 Open Product Manager Chat</button>
        </div>
      `;
    }

    if (n.role_key) {
      const activePr = (state.githubPrs || []).find((p) => p.version === (d.project && d.project.version)) || null;
      sections += `
        <div class="insp-section">
          <h3>Stage Model &amp; Controls</h3>
          ${buildRolePickerHtml(activePr, { key: n.role_key, label: n.owner })}
          ${renderStageActionsHtml(n, "insp-stage-actions")}
        </div>
      `;
    }

    if (live) {
      const procSummary =
        live.harness_count != null || live.desc_count != null
          ? `${live.harness_count ?? 0} harness / ${live.desc_count ?? 0} desc`
          : "--";
      const winRescues = `${live.win_scope_workers ?? 0} ext • ${live.bridge_rescues ?? 0} rescue${(live.bridge_rescues ?? 0) === 1 ? "" : "s"}`;
      const patAlerts =
        live.pattern_alerts && live.pattern_alerts.length
          ? `<div style="margin-top:6px; color:var(--failed); font-size:11px;">Alerts: ${esc(live.pattern_alerts.join(", "))}</div>`
          : "";
      sections += `
        <div class="insp-section">
          <h3>Live Watchdog Telemetry</h3>
          <div class="kv-grid">
            <div class="kv-item"><div class="kv-k">Elapsed</div><div class="kv-v">${fmtDuration(live.elapsed_sec)} / ${fmtDuration(act?.max_wall_sec)}</div></div>
            <div class="kv-item"><div class="kv-k">Idle / FS Idle</div><div class="kv-v">${live.idle_sec ?? 0}s / ${live.fs_idle_sec ?? 0}s</div></div>
            <div class="kv-item"><div class="kv-k">Profile</div><div class="kv-v">${esc(live.profile || act?.profile || "--")}</div></div>
            <div class="kv-item"><div class="kv-k">PID / Log</div><div class="kv-v">${live.pid ?? "--"} • ${fmtBytes(live.log_bytes)}</div></div>
            <div class="kv-item"><div class="kv-k">Process Tree</div><div class="kv-v">${esc(procSummary)}</div></div>
            <div class="kv-item"><div class="kv-k">Workers / Rescues</div><div class="kv-v">${esc(winRescues)}</div></div>
          </div>
          ${patAlerts}
        </div>
      `;
    }

    if ((n.owns && n.owns.length) || (n.shared_edits && n.shared_edits.length)) {
      const ownsChips = (n.owns || []).map((p) => `<span class="chip chip-owns" title="Owns">${esc(p)}</span>`).join("");
      const sharedChips = (n.shared_edits || [])
        .map((p) => `<span class="chip chip-shared" title="Shared edits">shared: ${esc(p)}</span>`)
        .join("");
      sections += `
        <div class="insp-section">
          <h3>File Boundaries (Owns / Shared) <span>${(n.owns || []).length + (n.shared_edits || []).length}</span></h3>
          <div class="chip-row">${ownsChips}${sharedChips}</div>
        </div>
      `;
    }

    if (git.exists && git.changes && git.changes.length) {
      const rows = git.changes
        .map((c) => {
          const code = c.status;
          const cls = code.includes("D") ? "git-D" : code.includes("A") || code.includes("?") ? "git-A" : "git-M";
          return `<div class="file-row"><span class="git-code ${cls}">${esc(code)}</span><span>${esc(c.path)}</span></div>`;
        })
        .join("");
      sections += `
        <div class="insp-section">
          <h3>Working Tree Changes <span>${git.dirty_count} files</span></h3>
          <div class="file-list">${rows}</div>
        </div>
      `;
    }

    if (git.exists && git.commits && git.commits.length) {
      const rows = git.commits
        .slice(0, 4)
        .map((c) => `<div class="file-row"><span class="commit-tag">${esc(c.sha)}</span><span>${esc(c.subject)}</span></div>`)
        .join("");
      sections += `
        <div class="insp-section">
          <h3>Recent Worktree Commits <span>${git.ahead_count || 0} ahead</span></h3>
          <div class="file-list">${rows}</div>
        </div>
      `;
    }

    const hasRuns = Boolean(n.runs && n.runs.length);
    const hasBrief = Boolean(n.brief_rel_path);
    if (hasRuns) {
      const activeRel = state.selectedLogFile || n.runs[n.runs.length - 1].rel_path;
      const runItems = n.runs
        .slice()
        .reverse()
        .map((r) => {
          const isSel = r.rel_path === activeRel ? "active" : "";
          const badge = r.exit_code === 0 ? "✓ 0" : r.exit_code == null ? "● LIVE" : `✗ ${r.exit_code}`;
          return `
            <div class="run-item ${isSel}" data-log="${esc(r.rel_path)}">
              <span>${esc(r.dispatch_utc || r.run_id)}</span>
              <span>${fmtDuration(r.duration_sec)} • ${badge}</span>
            </div>
          `;
        })
        .join("");

      sections += `
        <div class="insp-section">
          <h3>Dispatch Runs (${n.runs.length})</h3>
          <div class="run-list">${runItems}</div>
        </div>
      `;
    }

    if (hasRuns || hasBrief) {
      const showBrief = state.inspDocMode === "brief" && hasBrief;
      const activeFileLabel = showBrief
        ? n.brief_rel_path.split("/").pop()
        : (state.selectedLogFile || (hasRuns ? n.runs[n.runs.length - 1].rel_path : "")).split("/").pop();
      const boxContent = showBrief ? state.briefContent || "Loading context packet..." : state.logContent || "Loading log...";
      sections += `
        <div class="insp-section">
          <h3>
            <span class="insp-subtabs">
              ${hasRuns ? `<button class="insp-subtab ${!showBrief ? "active" : ""}" data-doc="log">Live Log Tail</button>` : ""}
              ${hasBrief ? `<button class="insp-subtab ${showBrief ? "active" : ""}" data-doc="brief">Context Packet</button>` : ""}
            </span>
            <span>${esc(activeFileLabel)}</span>
          </h3>
          <pre class="log-box" id="insp-log-box">${esc(boxContent)}</pre>
        </div>
      `;
    }

    if (n.scope) {
      sections += `
        <div class="insp-section">
          <h3>Scope Summary</h3>
          <div style="color:var(--text-muted); font-size:12px;">${esc(n.scope)}</div>
        </div>
      `;
    }

    if (n.checks && n.checks.length) {
      sections += `
        <div class="insp-section">
          <h3>Verification Checks</h3>
          <div class="chip-row">${n.checks.map((c) => `<span class="chip">${esc(c)}</span>`).join("")}</div>
        </div>
      `;
    }

    const prevInspScroll = els.inspBody.scrollTop;
    els.inspBody.innerHTML = sections;
    els.inspBody.scrollTop = prevInspScroll;
    const openPmBtn = document.getElementById("btn-insp-open-pm");
    if (openPmBtn) {
      openPmBtn.addEventListener("click", () => openAgentInHub("product-manager"));
    }
    bindModelSelectContainer(els.inspBody, d.project && d.project.version ? d.project.version : "");
    bindStageActionButtons(els.inspBody);

    els.inspBody.querySelectorAll(".run-item").forEach((el) => {
      el.addEventListener("click", () => {
        state.inspDocMode = "log";
        fetchLog(el.dataset.log);
        renderInspector(state.data);
      });
    });

    els.inspBody.querySelectorAll(".insp-subtab").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mode = btn.dataset.doc;
        state.inspDocMode = mode;
        renderInspector(state.data);
        if (mode === "brief" && n.brief_rel_path) {
          fetchBrief(n.brief_rel_path);
        } else if (mode === "log" && n.runs && n.runs.length) {
          fetchLog(state.selectedLogFile || n.runs[n.runs.length - 1].rel_path);
        }
      });
    });
  }

  function renderBottomTabs(d) {
    const tl = d.timeline || [];
    els.tabTimeline.innerHTML = tl.length
      ? `<div class="timeline-list">${tl
          .map(
            (e) => `
          <div class="timeline-item">
            <span class="tl-time">${esc(e.time)}</span>
            <span class="tl-badge tl-${esc(e.type)}">${esc(e.type)}</span>
            <span>${esc(e.message)}</span>
            ${e.model ? `<span class="model-badge" style="margin-left:auto">${esc(e.model)}</span>` : ""}
          </div>`
          )
          .join("")}</div>`
      : `<div class="empty-state">No dispatch events recorded for ${esc(d.project.version)} yet.</div>`;

    const ticks = d.ticks || [];
    const maxTick = Math.max(1000, ...ticks.map((t) => t.tick_ms));
    const sparkPoints = ticks
      .map((t, i) => {
        const x = ticks.length > 1 ? (i / (ticks.length - 1)) * 250 : 0;
        const y = 65 - (t.tick_ms / maxTick) * 58;
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");

    const alerts = d.alerts || [];
    const wdh = d.watchdog_health || {};
    const overlaps = (d.dag_plan && d.dag_plan.spec_same_group_overlaps) || [];
    const pipe = d.pipeline || {};
    const overlapHtml = overlaps.length
      ? `<div style="margin-top:6px; color:var(--failed); font-size:11px;">Spec same-group overlaps: ${overlaps
          .map((o) => `${esc(o.group)}: ${esc((o.tickets || []).join(" vs "))}`)
          .join("; ")}</div>`
      : "";

    els.tabWatchdog.innerHTML = `
      <div class="watchdog-grid">
        <div>
          <div class="hub-label" style="margin-bottom:6px">Watchdog Tick Latency (last ${ticks.length} heartbeats)</div>
          <svg width="260" height="72" style="background:var(--bg); border:1px solid var(--border); border-radius:6px; padding:4px;">
            <polyline fill="none" stroke="#22d3ee" stroke-width="2" points="${sparkPoints}" />
          </svg>
          <div style="font-size:11px; color:var(--text-dim); margin-top:4px;">
            Latest: ${ticks.length ? `${ticks[ticks.length - 1].tick_ms} ms (seq #${ticks[ticks.length - 1].seq})` : "--"}
            ${wdh.version ? ` • v${esc(wdh.version)}` : ""} • ${esc(wdh.reason || "offline")}
          </div>
          <div style="font-size:11px; color:var(--text-dim); margin-top:3px;">
            Runtime dir: ${esc(d.project.orch_dir || "--")}${pipe.mirror_dir ? ` • Mirror: ${esc(pipe.mirror_dir)}` : ""}
          </div>
          ${overlapHtml}
        </div>
        <div>
          <div class="hub-label" style="margin-bottom:6px">Recent Watchdog Alerts (${alerts.length})</div>
          <div class="alert-list">
            ${alerts.length ? alerts.slice(0, 8).map((a) => `<div>${esc(a)}</div>`).join("") : `<span style="color:var(--completed)">No alerts logged.</span>`}
          </div>
        </div>
      </div>
    `;

    const procs = d.processes || [];
    els.tabProcesses.innerHTML = procs.length
      ? `
        <table class="proc-table">
          <thead><tr><th>PID</th><th>Kind</th><th>CPU%</th><th>MEM%</th><th>Uptime</th><th>Command</th></tr></thead>
          <tbody>
            ${procs
              .map(
                (p) => `
              <tr>
                <td>${p.pid}</td>
                <td><span class="chip">${esc(p.kind)}</span></td>
                <td>${p.cpu.toFixed(1)}%</td>
                <td>${p.mem.toFixed(1)}%</td>
                <td>${esc(p.etime)}</td>
                <td>${esc(p.cmd)}</td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>`
      : `<div class="empty-state">No agent processes detected.</div>`;
  }

  function updateClock() {
    if (!state.lastUpdatedAt) return;
    const sec = Math.floor((Date.now() - state.lastUpdatedAt) / 1000);
    els.updatedLabel.textContent = sec <= 1 ? "Updated just now" : `Updated ${sec}s ago`;
  }

  els.projectSelect.addEventListener("change", () => {
    state.projectId = els.projectSelect.value;
    state.version = null;
    state.selectedId = null;
    state.selectedLogFile = null;
    state.selectedBriefFile = null;
    state.selectedPrNumber = null;
    state.pmChatData = null;
    state.pmChatModel = null;
    state.hubChatData = null;
    state.prFeedback = "";
    fetchState();
    fetchModels();
    fetchGithubPrs(true);
    fetchUsage(false);
    if (state.pmChatOpen) fetchPmChat();
    if (state.activePage === "agents") {
      fetchHubProfiles().then(() => fetchHubChat());
    }
  });

  if (els.btnCloneProject) {
    els.btnCloneProject.addEventListener("click", async () => {
      const slug = state.data && state.data.project && state.data.project.github_slug;
      if (!slug) return;
      els.btnCloneProject.disabled = true;
      els.btnCloneProject.textContent = "Cloning...";
      try {
        const res = await fetch("/api/project/clone", {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-CSRF-Token": CSRF_TOKEN },
          body: JSON.stringify({ project: state.projectId }),
        });
        const data = await res.json();
        if (!res.ok) {
          state.prFeedback = data.error || `Clone failed (HTTP ${res.status})`;
          state.prFeedbackType = "err";
        } else {
          state.prFeedback = `Cloned ${slug} to ${data.path}`;
          state.prFeedbackType = "ok";
          await fetchState();
          await fetchModels();
          await fetchGithubPrs(true);
        }
      } catch (err) {
        state.prFeedback = `Clone error: ${err.message}`;
        state.prFeedbackType = "err";
      } finally {
        els.btnCloneProject.disabled = false;
        els.btnCloneProject.textContent = "Clone Locally";
      }
    });
  }

  els.versionSelect.addEventListener("change", () => {
    state.version = els.versionSelect.value;
    state.selectedId = null;
    state.selectedLogFile = null;
    state.selectedBriefFile = null;
    fetchState();
  });

  if (els.btnCheckPrs) {
    els.btnCheckPrs.addEventListener("click", () => fetchGithubPrs(true));
  }

  els.btnRefresh.addEventListener("click", () => {
    fetchState();
    fetchGithubPrs(false);
    fetchUsage(true);
  });

  els.autoRefresh.addEventListener("change", () => {
    state.autoRefresh = els.autoRefresh.checked;
  });

  if (els.autoStartPrs) {
    els.autoStartPrs.addEventListener("change", async () => {
      const wantEnabled = els.autoStartPrs.checked;
      els.autoStartPrs.disabled = true;
      try {
        const res = await fetch("/api/automation", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": CSRF_TOKEN,
          },
          body: JSON.stringify({ enabled: wantEnabled }),
        });
        const snap = await res.json();
        if (!res.ok) {
          els.autoStartPrs.checked = !wantEnabled;
          state.prFeedback = snap.error || "Failed to toggle Auto-Start";
          state.prFeedbackType = "err";
        } else {
          if (els.autoStartWrap) els.autoStartWrap.classList.toggle("armed", Boolean(snap.enabled));
          if (els.autoStartLabel) els.autoStartLabel.textContent = snap.enabled ? "Auto-Start: ON" : "Auto-Start PRs";
          state.prFeedback = snap.enabled
            ? "Auto-Start armed: new open vX.Y.Z-spec PRs on GitHub will launch Software Architect -> Orchestrator automatically."
            : "Auto-Start disabled.";
          state.prFeedbackType = snap.enabled ? "ok" : "";
        }
        renderPrLaunchBar();
      } catch (err) {
        els.autoStartPrs.checked = !wantEnabled;
        state.prFeedback = `Error toggling Auto-Start: ${err.message}`;
        state.prFeedbackType = "err";
        renderPrLaunchBar();
      } finally {
        els.autoStartPrs.disabled = false;
      }
    });
  }

  els.btnCloseInspector.addEventListener("click", () => {
    els.inspector.classList.add("collapsed");
    state.selectedId = null;
    if (state.data) renderDAG(state.data);
  });

  els.btnToggleBottom.addEventListener("click", () => {
    state.bottomCollapsed = !state.bottomCollapsed;
    els.tabsBody.classList.toggle("collapsed", state.bottomCollapsed);
    els.btnToggleBottom.textContent = state.bottomCollapsed ? "▴" : "▾";
  });

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      document.getElementById(`tab-${btn.dataset.tab}`).classList.add("active");
      if (state.bottomCollapsed) {
        state.bottomCollapsed = false;
        els.tabsBody.classList.remove("collapsed");
        els.btnToggleBottom.textContent = "▾";
      }
    });
  });

  if (els.btnMobileHubToggle && els.hubStrip) {
    els.btnMobileHubToggle.addEventListener("click", () => {
      els.hubStrip.classList.toggle("mobile-open");
      if (state.data && els.mobileHubSummary) {
        const isOpen = els.hubStrip.classList.contains("mobile-open");
        const wdSt = (state.data.watchdog && state.data.watchdog.state) || "IDLE";
        els.mobileHubSummary.textContent = `${wdSt} · ${isOpen ? "Hide ▴" : "Details ▾"}`;
      }
    });
  }

  if (els.btnLightboxClose) {
    els.btnLightboxClose.addEventListener("click", () => closeLightbox());
  }
  if (els.imgLightbox) {
    els.imgLightbox.addEventListener("click", (ev) => {
      if (ev.target === els.imgLightbox) closeLightbox();
    });
  }
  window.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") closeLightbox();
  });

  if (els.btnPmClose) {
    els.btnPmClose.addEventListener("click", () => setPmChatOpen(false));
  }
  if (els.btnPmSend) {
    els.btnPmSend.addEventListener("click", () => sendPmMessage());
  }
  if (els.pmChatInput) {
    els.pmChatInput.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" && !ev.shiftKey && window.innerWidth > 768) {
        ev.preventDefault();
        sendPmMessage();
      }
    });
  }
  if (els.btnPmStop) {
    els.btnPmStop.addEventListener("click", async () => {
      await fetch("/api/pm-chat/stop", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": CSRF_TOKEN },
        body: JSON.stringify({ project: state.projectId }),
      });
      fetchPmChat();
    });
  }
  if (els.btnPmReset) {
    els.btnPmReset.addEventListener("click", async () => {
      await fetch("/api/pm-chat/reset", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": CSRF_TOKEN },
        body: JSON.stringify({ project: state.projectId }),
      });
      fetchPmChat();
    });
  }
  if (els.pmSelProvider && els.pmSelModel && els.pmSelThinking) {
    [els.pmSelProvider, els.pmSelModel, els.pmSelThinking].forEach((el) => {
      el.addEventListener("change", () => {
        const prov = els.pmSelProvider.value;
        let mod = els.pmSelModel.value;
        const think = els.pmSelThinking.value;
        if (el === els.pmSelProvider) {
          const provModels = (state.modelCatalog && state.modelCatalog.providers && state.modelCatalog.providers[prov]) || [];
          if (provModels.length && !provModels.includes(mod)) mod = provModels[0];
        }
        state.pmChatModel = { provider: prov, model: mod, thinking: think };
        syncPmModelSelectors();
      });
    });
  }

  if (els.pageSwitch) {
    els.pageSwitch.querySelectorAll(".page-switch-btn").forEach((btn) => {
      btn.addEventListener("click", () => setActivePage(btn.dataset.page));
    });
  }
  if (els.btnHubRefreshProfiles) {
    els.btnHubRefreshProfiles.addEventListener("click", () => {
      fetchHubProfiles();
      fetchHubCommands(true);
    });
  }
  if (els.agentHubMobileSelect) {
    els.agentHubMobileSelect.addEventListener("change", () => {
      state.hubSelectedAgent = els.agentHubMobileSelect.value;
      state.hubChatData = null;
      renderHubProfiles();
      fetchHubChat();
      fetchHubCommands();
    });
  }
  if (els.btnHubSend) {
    els.btnHubSend.addEventListener("click", () => sendHubMessage());
  }
  if (els.hubChatInput) {
    els.hubChatInput.addEventListener("input", () => updateHubSlashMenu());
    els.hubChatInput.addEventListener("keydown", (ev) => {
      if (state.hubSlashOpen && state.hubSlashMatches.length) {
        if (ev.key === "ArrowDown") {
          ev.preventDefault();
          state.hubSlashIdx = (state.hubSlashIdx + 1) % state.hubSlashMatches.length;
          updateHubSlashMenu();
          return;
        }
        if (ev.key === "ArrowUp") {
          ev.preventDefault();
          state.hubSlashIdx = (state.hubSlashIdx - 1 + state.hubSlashMatches.length) % state.hubSlashMatches.length;
          updateHubSlashMenu();
          return;
        }
        if (ev.key === "Tab" || (ev.key === "Enter" && !ev.shiftKey)) {
          ev.preventDefault();
          applyHubSlashSelection(state.hubSlashMatches[state.hubSlashIdx]);
          return;
        }
        if (ev.key === "Escape") {
          ev.preventDefault();
          hideHubSlashMenu();
          return;
        }
      }
      if (ev.key === "Enter" && !ev.shiftKey && window.innerWidth > 768) {
        ev.preventDefault();
        sendHubMessage();
      }
    });
  }
  if (els.btnHubAttach && els.hubFileInput) {
    els.btnHubAttach.addEventListener("click", () => {
      els.hubFileInput.value = "";
      els.hubFileInput.click();
    });
    els.hubFileInput.addEventListener("change", () => {
      if (els.hubFileInput.files && els.hubFileInput.files.length) {
        uploadHubFiles(els.hubFileInput.files);
      }
    });
  }
  if (els.hubComposer) {
    const prevent = (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
    };
    ["dragenter", "dragover"].forEach((evt) => {
      els.hubComposer.addEventListener(evt, (ev) => {
        prevent(ev);
        els.hubComposer.classList.add("drag-over");
      });
    });
    ["dragleave", "drop"].forEach((evt) => {
      els.hubComposer.addEventListener(evt, (ev) => {
        prevent(ev);
        els.hubComposer.classList.remove("drag-over");
      });
    });
    els.hubComposer.addEventListener("drop", (ev) => {
      if (ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files.length) {
        uploadHubFiles(ev.dataTransfer.files);
      }
    });
  }
  if (els.hubChatInput) {
    els.hubChatInput.addEventListener("paste", (ev) => {
      const items = ev.clipboardData && ev.clipboardData.files;
      if (items && items.length) {
        uploadHubFiles(items);
      }
    });
  }
  if (els.btnHubStop) {
    els.btnHubStop.addEventListener("click", async () => {
      await fetch("/api/agent-chat/stop", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": CSRF_TOKEN },
        body: JSON.stringify({ project: state.projectId, agent: state.hubSelectedAgent }),
      });
      fetchHubChat();
      fetchHubProfiles();
    });
  }
  if (els.btnHubReset) {
    els.btnHubReset.addEventListener("click", async () => {
      await fetch("/api/agent-chat/reset", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": CSRF_TOKEN },
        body: JSON.stringify({ project: state.projectId, agent: state.hubSelectedAgent }),
      });
      fetchHubChat();
      fetchHubProfiles();
    });
  }
  if (els.hubSelProvider && els.hubSelModel && els.hubSelThinking) {
    [els.hubSelProvider, els.hubSelModel, els.hubSelThinking].forEach((el) => {
      el.addEventListener("change", () => {
        const aid = state.hubSelectedAgent || "product-manager";
        const prov = els.hubSelProvider.value;
        let mod = els.hubSelModel.value;
        const think = els.hubSelThinking.value;
        if (el === els.hubSelProvider) {
          const provModels = (state.modelCatalog && state.modelCatalog.providers && state.modelCatalog.providers[prov]) || [];
          if (provModels.length && !provModels.includes(mod)) mod = provModels[0];
        }
        state.hubAgentModels[aid] = { provider: prov, model: mod, thinking: think };
        syncHubModelSelectors();
      });
    });
  }

  if (els.mobileNav && els.appShell) {
    els.appShell.dataset.mobileView = "pipeline";
    els.appShell.dataset.page = "pipeline";
    els.mobileNav.querySelectorAll(".mobile-nav-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const view = btn.dataset.view;
        els.appShell.dataset.mobileView = view;
        els.mobileNav.querySelectorAll(".mobile-nav-btn").forEach((b) => b.classList.toggle("active", b === btn));
        if (view === "agents") {
          setActivePage("agents");
        } else {
          setActivePage("pipeline");
          setPmChatOpen(false);
          if (view !== "pipeline") {
            document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === view));
            document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${view}`));
            els.tabsBody.classList.remove("collapsed");
            els.inspector.classList.add("collapsed");
          }
        }
        window.scrollTo({ top: 0, behavior: "smooth" });
      });
    });
  }

  if (els.pipelineViewSwitch) {
    els.pipelineViewSwitch.querySelectorAll(".view-mode-btn").forEach((btn) => {
      btn.addEventListener("click", () => setPipelineViewMode(btn.dataset.mode));
    });
  }
  document.querySelectorAll(".deleg-rail-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.delegRailTab = btn.dataset.rail;
      document.querySelectorAll(".deleg-rail-tab").forEach((b) => b.classList.toggle("active", b === btn));
      if (state.data) renderDelegationView(state.data);
    });
  });
  if (els.btnOffice3dReset) {
    els.btnOffice3dReset.addEventListener("click", () => {
      if (state.office3d) state.office3d.resetCamera();
    });
  }
  if (els.btnOffice3dExpand) {
    els.btnOffice3dExpand.addEventListener("click", () => {
      state.glassHudHidden = !state.glassHudHidden;
      els.btnOffice3dExpand.textContent = state.glassHudHidden ? "◫ Show HUD" : "◫ Hide HUD";
      if (state.data) renderDelegationView(state.data);
    });
  }
  if (els.glassHudTabs) {
    els.glassHudTabs.querySelectorAll(".glass-hud-tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.glassHudTab = btn.dataset.hudTab;
        state.glassHudCollapsed = false;
        if (state.data) renderDelegationView(state.data);
      });
    });
  }
  if (els.glassHudModelPill) {
    els.glassHudModelPill.addEventListener("click", () => {
      state.glassHudTab = state.glassHudTab === "models" ? "active" : "models";
      state.glassHudCollapsed = false;
      if (state.data) renderDelegationView(state.data);
    });
  }
  if (els.btnGlassHudCollapse) {
    els.btnGlassHudCollapse.addEventListener("click", () => {
      state.glassHudCollapsed = !state.glassHudCollapsed;
      if (state.data) renderDelegationView(state.data);
    });
  }

  window.addEventListener("office3d-ready", () => {
    if (state.pipelineViewMode === "delegation") {
      ensureOffice3D();
      if (state.data) renderDelegationView(state.data);
    }
  });

  window.addEventListener("resize", () => {
    if (state.data) drawEdges(state.data);
    if (state.office3d) state.office3d.resize();
  });

  if (window.innerWidth > 768 && state.pipelineViewMode === "delegation") {
    state.bottomCollapsed = true;
    if (els.tabsBody) els.tabsBody.classList.add("collapsed");
    if (els.btnToggleBottom) els.btnToggleBottom.textContent = "▴";
  }

  if (window.innerWidth <= 768 && els.inspector) {
    els.inspector.classList.add("collapsed");
  }

  fetchState().then(() => {
    fetchModels();
    fetchGithubPrs(true);
    fetchUsage(true);
  });
  setInterval(() => {
    updateClock();
    if (state.autoRefresh) fetchState();
  }, 3000);
  setInterval(() => {
    if (state.autoRefresh) fetchGithubPrs(false);
  }, 30000);
  setInterval(() => {
    if (state.autoRefresh) fetchUsage(false);
  }, 15000);
  setInterval(updateClock, 1000);
})();
