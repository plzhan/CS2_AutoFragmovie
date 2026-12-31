"use strict";

(() => {
  const TOKEN = (document.querySelector('meta[name="studio-token"]')?.content || "").trim();

  const state = {
    settings: {},
    styles: [],
    styleMap: {},
    activeStyleId: "classic_tactical",
    analysis: null,
    tierFilter: "featured",
    playerFilter: "ALL",
    roundFilter: "ALL",
    searchQuery: "",
    selectedIds: new Set(),
    victimPovMap: {},
    victimPovCustomIds: new Set(),
    tracks: [],
    previewPlaying: false,
    previewTrackId: "",
    busy: false,
    latestLogSeq: 0,
  };

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  async function apiGet(path) {
    const res = await fetch(path, {
      headers: { "X-Studio-Token": TOKEN },
      cache: "no-store",
    });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      throw new Error(data.error || `请求失败 (${res.status})`);
    }
    return data;
  }

  async function apiPost(path, body = {}) {
    const res = await fetch(path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Studio-Token": TOKEN,
      },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      throw new Error(data.error || `操作失败 (${res.status})`);
    }
    return data;
  }

  function showToast(msg, kind = "info") {
    const stack = $("#toastStack");
    const el = document.createElement("div");
    el.className = `toast-item ${kind}`;
    el.textContent = msg;
    stack.appendChild(el);
    setTimeout(() => el.remove(), 3800);
  }

  function appendLogLines(items) {
    if (!items || !items.length) return;
    const box = $("#terminalLog");
    const frag = document.createDocumentFragment();
    for (const item of items) {
      state.latestLogSeq = Math.max(state.latestLogSeq, item.seq || 0);
      const div = document.createElement("div");
      const txt = String(item.text || "");
      let cls = "log-line";
      if (txt.includes("[失败]") || txt.includes("[错误]") || txt.includes("底层错误")) cls += " log-err";
      else if (txt.includes("✅") || txt.includes("解析完成")) cls += " log-ok";
      else if (txt.includes("[HLAE]")) cls += " log-hlae";
      else if (txt.includes("🏆") || txt.includes("⚡")) cls += " log-gold";
      div.className = cls;
      div.textContent = `[${item.ts || "--:--:--"}] ${txt}`;
      frag.appendChild(div);
    }
    box.appendChild(frag);
    box.scrollTop = box.scrollHeight;
  }

  function updateDiskUI(disk) {
    if (!disk) return;
    $("#lblQuotaText").textContent = `工作区 (${disk.drive_label}): ${disk.used_gb.toFixed(2)} / ${disk.budget_gb.toFixed(2)} GB (磁盘余 ${disk.free_gb.toFixed(1)} GB)`;
    const pct = Math.max(2, Math.min(100, disk.ratio * 100));
    const fill = $("#barQuotaFill");
    fill.style.width = `${pct.toFixed(1)}%`;
    fill.style.backgroundColor = disk.ratio < 0.7 ? "#10b981" : disk.ratio < 0.9 ? "#ffb800" : "#ef4444";
  }

  function getCurrentDirectorConfig() {
    const prof = state.styleMap[state.activeStyleId] || state.styles[0] || {};
    return {
      style_id: state.activeStyleId,
      intro_mode: $("#selIntroMode").value || prof.intro_mode || "orbit_120",
      enable_mvp_showcase: $("#chkMvpShowcase").checked,
      enable_duel_3p: $("#chkDuel3p").checked,
      max_duel_3p_per_round: Math.max(1, prof.max_duel_3p_per_round || 1),
      enable_global_overview: $("#chkGlobalOverview").checked,
      enable_enemy_pov: $("#chkEnemyPovDefault").checked,
      enable_inter_bridge: $("#chkInterBridge").checked,
      enable_outro_pullback: $("#chkOutroPullback").checked,
      color_grade_id: $("#selColorGrade").value || prof.color_grade_id || "classic_vivid",
      slowmo_factor: parseFloat($("#rngSlowmo").value || "0.48"),
    };
  }

  function isModifiedFromTemplate(dcfg) {
    const prof = state.styleMap[state.activeStyleId];
    if (!prof) return false;
    return (
      dcfg.intro_mode !== prof.intro_mode ||
      dcfg.enable_mvp_showcase !== prof.enable_mvp_showcase ||
      dcfg.enable_duel_3p !== prof.enable_duel_3p ||
      dcfg.enable_global_overview !== prof.enable_global_overview ||
      dcfg.enable_enemy_pov !== prof.enable_enemy_pov ||
      dcfg.enable_inter_bridge !== prof.enable_inter_bridge ||
      dcfg.enable_outro_pullback !== prof.enable_outro_pullback ||
      dcfg.color_grade_id !== prof.color_grade_id ||
      Math.abs(dcfg.slowmo_factor - prof.default_slowmo) > 0.02
    );
  }

  // Instant <0.05ms Client-Side Live Camera Recipe Preview
  function computeLiveCameraPreview(hl, dcfg, victimPovOn) {
    const parts = [];
    if (hl.is_match_mvp && (dcfg.enable_mvp_showcase || dcfg.intro_mode === "mvp_low_angle")) {
      parts.push("🏆全场最佳仰拍慢镜+铭牌");
    } else if (dcfg.intro_mode === "mvp_low_angle") {
      parts.push("🏆英雄低机位仰拍");
    } else if (dcfg.intro_mode === "global_drop") {
      parts.push(hl.is_open_sky ? "🦅全局高空俯冲入眼" : "🦅室内广角战术俯冲");
    } else if (dcfg.intro_mode === "ots_track") {
      parts.push("🎥越肩潜行推进");
    } else if (dcfg.intro_mode === "instant_pov") {
      parts.push("⚡零前奏瞬切主视角");
    } else {
      parts.push("🎯120°高低弧入眼");
    }

    if (hl.is_preaim_or_entry && hl.kill_count <= 2) {
      parts.push("⌖预瞄搜点长前摇");
    }

    if (dcfg.enable_duel_3p && hl.duel_3p_avail > 0) {
      const cnt = Math.min(hl.duel_3p_avail, Math.max(1, dcfg.max_duel_3p_per_round));
      parts.push(`⚔️对枪3P同框×${cnt}`);
    }

    if (dcfg.enable_global_overview && dcfg.intro_mode !== "global_drop") {
      parts.push("🦅全局战场态势");
    }

    if (victimPovOn) {
      const cnt = Math.max(1, hl.kill_count >= 2 ? hl.enemy_pov_avail : 1);
      parts.push(`👁必带受害者POV×${cnt}`);
    }

    if (dcfg.enable_outro_pullback) {
      parts.push("🌅高空拉升收尾");
    }
    return parts.join(" + ");
  }

  function refreshStyleBlueprintUI() {
    const prof = state.styleMap[state.activeStyleId];
    if (!prof) return;
    const dcfg = getCurrentDirectorConfig();
    const modified = isModifiedFromTemplate(dcfg);

    $$(".style-btn").forEach((btn) => {
      const sid = btn.dataset.sid;
      const sp = state.styleMap[sid];
      btn.style.setProperty("--st-color", sp?.accent_hex || "#00c2ff");
      btn.classList.toggle("active", sid === state.activeStyleId);
    });

    const box = $("#styleBlueprintBox");
    box.style.borderColor = prof.accent_hex;
    $("#lblBpTitle").textContent = prof.title_cn;
    $("#lblBpTitle").style.color = prof.accent_hex;
    $("#lblBpBadge").textContent = modified ? "✨ 已自定义微调" : prof.badge;
    $("#lblBpBadge").style.color = modified ? "#ffb800" : prof.accent_hex;
    $("#lblBpDesc").textContent = prof.tagline;
    $("#lblBpRecipe").textContent = `镜头流水线: ${prof.recipe_chain}`;

    const hdr = $("#lblHeaderStyle");
    hdr.textContent = `当前模板: ${prof.short_btn_label}${modified ? " (自定义)" : ""}`;
    hdr.style.color = prof.accent_hex;
    hdr.style.borderColor = prof.accent_hex;
  }

  function selectStyleTemplate(styleId, applyPreset = true) {
    if (!state.styleMap[styleId]) styleId = "classic_tactical";
    state.activeStyleId = styleId;
    const prof = state.styleMap[styleId];

    if (applyPreset && prof) {
      $("#selIntroMode").value = prof.intro_mode;
      $("#chkMvpShowcase").checked = prof.enable_mvp_showcase;
      $("#chkDuel3p").checked = prof.enable_duel_3p;
      $("#chkGlobalOverview").checked = prof.enable_global_overview;
      $("#chkEnemyPovDefault").checked = prof.enable_enemy_pov;
      $("#chkInterBridge").checked = prof.enable_inter_bridge;
      $("#chkOutroPullback").checked = prof.enable_outro_pullback;
      $("#selColorGrade").value = prof.color_grade_id;
      $("#rngSlowmo").value = String(prof.default_slowmo);
      updateSlowmoLabel(prof.default_slowmo);
      syncUnpinnedVictimPovDefaults();
    }
    refreshStyleBlueprintUI();
    refreshVisibleCardRecipes();
    updateSelectionSummaryUI();
  }

  function syncUnpinnedVictimPovDefaults() {
    if (!state.analysis) return;
    const globalOn = $("#chkEnemyPovDefault").checked;
    for (const hl of state.analysis.highlights) {
      if (!state.victimPovCustomIds.has(hl.highlight_id)) {
        state.victimPovMap[hl.highlight_id] = Boolean(globalOn && hl.enemy_pov_avail > 0);
      }
    }
    renderHighlightCards();
  }

  function updateSlowmoLabel(val) {
    const v = parseFloat(val);
    $("#lblSlowmoVal").textContent = v >= 0.96 ? "1.00x (原速无慢放)" : `${v.toFixed(2)}x 子弹时间`;
  }

  function getFilteredHighlights() {
    if (!state.analysis || !state.analysis.highlights) return [];
    const q = state.searchQuery.trim().toLowerCase();
    return state.analysis.highlights.filter((h) => {
      if (state.playerFilter !== "ALL" && h.player_steamid !== state.playerFilter) return false;
      if (state.roundFilter !== "ALL" && String(h.round_num) !== state.roundFilter) return false;

      if (state.tierFilter === "featured" && !h.is_tactical_featured) return false;
      if (state.tierFilter === "preaim_entry" && !h.is_preaim_or_entry) return false;
      if (state.tierFilter === "3k_plus" && h.kill_count < 3) return false;
      if (state.tierFilter === "1k_2k" && h.kill_count > 2) return false;

      if (q) {
        const hay = `${h.player_name} ${h.route} ${h.badge_title} ${h.weapons.join(" ")} r${h.round_num}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function updateTierCountsForScope() {
    if (!state.analysis) return;
    const scoped = state.analysis.highlights.filter((h) => {
      if (state.playerFilter !== "ALL" && h.player_steamid !== state.playerFilter) return false;
      if (state.roundFilter !== "ALL" && String(h.round_num) !== state.roundFilter) return false;
      return true;
    });
    $("#cntAll").textContent = scoped.length;
    $("#cntFeatured").textContent = scoped.filter((h) => h.is_tactical_featured).length;
    $("#cntPreaim").textContent = scoped.filter((h) => h.is_preaim_or_entry).length;
    $("#cnt3k").textContent = scoped.filter((h) => h.kill_count >= 3).length;
    $("#cnt12k").textContent = scoped.filter((h) => h.kill_count <= 2).length;
  }

  function tierVisual(hl) {
    if (hl.kill_count >= 5) return { text: "★ 五杀 ACE", color: "#ffb800" };
    if (hl.kill_count === 4) return { text: "◆ 四杀 4K", color: "#a855f7" };
    if (hl.kill_count === 3) return { text: "● 三杀 3K", color: "#00c2ff" };
    if (hl.kill_count === 2) {
      return hl.is_preaim_or_entry
        ? { text: "🎯 突破 2K", color: "#f97316" }
        : { text: "▲ 双杀 2K", color: "#10b981" };
    }
    return hl.is_preaim_or_entry
      ? { text: "🎯 预瞄 1K", color: "#f97316" }
      : { text: "◈ 单杀 1K", color: "#38bdf8" };
  }

  function renderHighlightCards() {
    const viewport = $("#cardsViewport");
    viewport.innerHTML = "";
    updateTierCountsForScope();

    if (!state.analysis) {
      const empty = $("#emptyPlaceholder");
      if (empty) viewport.appendChild(empty);
      updateSelectionSummaryUI();
      return;
    }

    const list = getFilteredHighlights();
    if (!list.length) {
      const div = document.createElement("div");
      div.className = "empty-placeholder";
      div.innerHTML = `<div class="empty-emblem">⌖</div><div class="empty-heading">当前筛选条件下暂无节点</div><p class="empty-desc">可点击上方「📋 1K~5K 全量」或切换玩家/回合查看其他击杀节点。</p>`;
      viewport.appendChild(div);
      updateSelectionSummaryUI();
      return;
    }

    const dcfg = getCurrentDirectorConfig();
    const frag = document.createDocumentFragment();

    for (const hl of list) {
      const isSel = state.selectedIds.has(hl.highlight_id);
      const epovOn = Boolean(state.victimPovMap[hl.highlight_id]);
      const tv = tierVisual(hl);
      const recipe = computeLiveCameraPreview(hl, dcfg, epovOn);

      const card = document.createElement("div");
      card.className = `hl-card${isSel ? " selected" : ""}`;
      card.dataset.hid = hl.highlight_id;
      card.style.setProperty("--card-accent", tv.color);

      const mvpHtml = hl.is_match_mvp ? `<span class="hl-mvp-tag">🏆全场最佳候选</span>` : "";
      const tacHtml = hl.tactical_tags?.length
        ? `<span class="hl-tac-pill">${hl.tactical_tags.slice(0, 2).join(" · ")}</span>`
        : "";
      const pistolTxt = hl.is_pistol_round ? "(手枪局)" : "";

      card.innerHTML = `
        <input type="checkbox" class="hl-check-box" ${isSel ? "checked" : ""} aria-label="勾选高光节点" />
        <div class="hl-tier-badge">${tv.text}</div>
        <div class="hl-body">
          <div class="hl-line1">
            <span class="hl-round-tag">第 ${String(hl.round_num).padStart(2, "0")} 回合${pistolTxt}</span>
            ${mvpHtml}
            ${tacHtml}
            <span class="hl-meta-sep">|</span>
            <span class="hl-player-tag">${escapeHtml(hl.player_name)} [${hl.team_side}]</span>
            <span class="hl-meta-sep">|</span>
            <span>${escapeHtml(hl.weapons.join("/"))}</span>
            <span class="hl-meta-sep">|</span>
            <span>爆头 ${escapeHtml(hl.hs_rate_str)}</span>
          </div>
          <div class="hl-line2">
            标签: ${escapeHtml(hl.badge_title)} &nbsp;|&nbsp; 路线: ${escapeHtml(hl.route)} &nbsp;|&nbsp;
            <span class="hl-cam-recipe" data-recipe-for="${hl.highlight_id}">运镜: [${escapeHtml(recipe)}]</span> &nbsp;|&nbsp;
            评分: ${Math.round(hl.score)}
          </div>
        </div>
        <label class="victim-pov-toggle${epovOn ? " on" : ""}" title="独立控制该节点是否强制穿插受害者第一视角">
          <input type="checkbox" class="epov-chk" ${epovOn ? "checked" : ""} />
          <span class="epov-lbl">${epovOn ? "👁 必带受害者视角" : "👁 受害者视角"}</span>
        </label>
      `;

      const mainChk = card.querySelector(".hl-check-box");
      const epovWrap = card.querySelector(".victim-pov-toggle");
      const epovChk = card.querySelector(".epov-chk");
      const epovLbl = card.querySelector(".epov-lbl");
      const recipeSpan = card.querySelector(".hl-cam-recipe");

      const applyMainSelect = (checked) => {
        if (checked) state.selectedIds.add(hl.highlight_id);
        else state.selectedIds.delete(hl.highlight_id);
        mainChk.checked = checked;
        card.classList.toggle("selected", checked);
        updateSelectionSummaryUI();
      };

      card.addEventListener("click", (ev) => {
        if (epovWrap.contains(ev.target)) return;
        if (ev.target === mainChk) {
          applyMainSelect(mainChk.checked);
        } else {
          applyMainSelect(!mainChk.checked);
        }
      });

      epovWrap.addEventListener("click", (ev) => {
        ev.stopPropagation();
      });

      epovChk.addEventListener("change", () => {
        const on = epovChk.checked;
        state.victimPovMap[hl.highlight_id] = on;
        state.victimPovCustomIds.add(hl.highlight_id);
        epovWrap.classList.toggle("on", on);
        epovLbl.textContent = on ? "👁 必带受害者视角" : "👁 受害者视角";
        recipeSpan.textContent = `运镜: [${computeLiveCameraPreview(hl, getCurrentDirectorConfig(), on)}]`;
        updateSelectionSummaryUI();
      });

      frag.appendChild(card);
    }

    viewport.appendChild(frag);
    updateSelectionSummaryUI();
  }

  function refreshVisibleCardRecipes() {
    if (!state.analysis) return;
    const hlMap = Object.fromEntries(state.analysis.highlights.map((h) => [h.highlight_id, h]));
    const dcfg = getCurrentDirectorConfig();
    $$("[data-recipe-for]").forEach((el) => {
      const hid = el.dataset.recipeFor;
      const hl = hlMap[hid];
      if (hl) {
        const on = Boolean(state.victimPovMap[hid]);
        el.textContent = `运镜: [${computeLiveCameraPreview(hl, dcfg, on)}]`;
      }
    });
  }

  function updateSelectionSummaryUI() {
    const badgeLock = $("#badgeLockedPlayer");
    let lockedPlayerObj = null;
    if (state.analysis && state.playerFilter !== "ALL") {
      lockedPlayerObj = state.analysis.players.find((p) => p.steamid === state.playerFilter) || null;
    }

    if (lockedPlayerObj) {
      badgeLock.textContent = `🔒 已锁定主角: ${lockedPlayerObj.primary_name}`;
      badgeLock.classList.remove("hidden");
    } else {
      badgeLock.classList.add("hidden");
    }

    const validSelectedIds = [];
    if (state.analysis) {
      for (const h of state.analysis.highlights) {
        if (!state.selectedIds.has(h.highlight_id)) continue;
        if (state.playerFilter !== "ALL" && h.player_steamid !== state.playerFilter) continue;
        validSelectedIds.push(h);
      }
    }

    const cnt = validSelectedIds.length;
    const epovCnt = validSelectedIds.filter((h) => state.victimPovMap[h.highlight_id]).length;
    $("#lblSelectedCounter").textContent = cnt > 0 ? `已选 ${cnt} 段 (含 ${epovCnt} 段受害者POV)` : "已选 0 段";

    const sub = $("#lblLaunchTarget");
    if (!state.analysis) {
      sub.textContent = "请先导入并勾选高光节点";
    } else if (cnt === 0) {
      sub.textContent = lockedPlayerObj ? `请勾选 ${lockedPlayerObj.primary_name} 的高光卡片` : "请在左侧勾选至少 1 段节点";
    } else {
      const names = Array.from(new Set(validSelectedIds.map((h) => h.player_name)));
      const who = names.length === 1 ? `主角: ${names[0]}` : `多玩家 (${names.length}人)`;
      sub.textContent = `${who} · 共 ${cnt} 段 (${epovCnt}段含受害者POV)`;
    }
  }

  function applyAnalysisData(analysis) {
    state.analysis = analysis;
    state.selectedIds.clear();
    state.victimPovMap = {};
    state.victimPovCustomIds.clear();
    state.playerFilter = "ALL";
    state.roundFilter = "ALL";
    state.searchQuery = "";
    $("#inpNodeSearch").value = "";

    if (!analysis) return;

    const ver = analysis.demo_patch_version ? `v${analysis.demo_patch_version}` : "未知版本";
    const warn = analysis.version_warning ? " ⚠旧版协议" : "";
    const sumEl = $("#lblMatchSummary");
    sumEl.textContent = `[${analysis.platform} · ${ver}${warn}] ${analysis.map_display} · ${analysis.total_rounds}局 · ${analysis.counts["3k_plus"]}多杀 / ${analysis.counts.preaim_12k}突破`;
    sumEl.style.color = analysis.version_warning ? "#ef4444" : "#ffb800";

    const globalEpov = $("#chkEnemyPovDefault").checked;
    for (const h of analysis.highlights) {
      if (h.kill_count >= 5 || h.highlight_id === analysis.top_highlight_id) {
        state.selectedIds.add(h.highlight_id);
      }
      state.victimPovMap[h.highlight_id] = Boolean(globalEpov && h.enemy_pov_avail > 0);
    }

    // Populate Player Filter
    const selP = $("#selPlayerFilter");
    selP.innerHTML = `<option value="ALL">全部玩家 (全场 ${analysis.highlights.length} 节点)</option>`;
    for (const p of analysis.players) {
      const opt = document.createElement("option");
      opt.value = p.steamid;
      opt.textContent = `${p.display_name}  [${p.multikill_total}多杀 · ${p.preaim_entry_count}突破 | ${p.kills}K/${p.deaths}D ${Math.round(p.hs_percent)}%HS]`;
      selP.appendChild(opt);
    }

    // Populate Round Filter
    const selR = $("#selRoundFilter");
    selR.innerHTML = `<option value="ALL">全局 (整场所有回合)</option>`;
    const rounds = Array.from(new Set(analysis.highlights.map((h) => h.round_num))).sort((a, b) => a - b);
    for (const rn of rounds) {
      const rHls = analysis.highlights.filter((h) => h.round_num === rn);
      const r3k = rHls.filter((h) => h.kill_count >= 3).length;
      const rPre = rHls.filter((h) => h.kill_count <= 2 && h.is_preaim_or_entry).length;
      const tags = `${r3k ? ` · ${r3k}多杀` : ""}${rPre ? ` · ${rPre}突破` : ""}`;
      const opt = document.createElement("option");
      opt.value = String(rn);
      opt.textContent = `第 ${String(rn).padStart(2, "0")} 回合 (${rHls.length}节点${tags})`;
      selR.appendChild(opt);
    }

    renderHighlightCards();
    if (analysis.version_warning) {
      showToast(analysis.version_warning, "err");
    }
  }

  function escapeHtml(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function collectSettingsPayload() {
    const dcfg = getCurrentDirectorConfig();
    const activeBgmBtn = $("#bgmModeGroup .seg-btn.active");
    const activeFpsBtn = $("#fpsModeGroup .seg-btn.active");
    return {
      cs2_root: $("#inpCs2Root").value.trim(),
      output_dir: $("#inpOutputDir").value.trim(),
      export_mode: $("#selExportMode").value,
      resolution_mode: $("#selResMode").value,
      capture_fps: parseInt(activeFpsBtn?.dataset.fps || "60", 10),
      style_id: dcfg.style_id,
      intro_mode: dcfg.intro_mode,
      enable_mvp_showcase: dcfg.enable_mvp_showcase,
      enable_duel_3p: dcfg.enable_duel_3p,
      enable_global_overview: dcfg.enable_global_overview,
      enable_enemy_pov: dcfg.enable_enemy_pov,
      enable_3d_cam: dcfg.enable_inter_bridge,
      enable_inter_bridge: dcfg.enable_inter_bridge,
      enable_outro_pullback: dcfg.enable_outro_pullback,
      color_grade_id: dcfg.color_grade_id,
      slowmo_factor: dcfg.slowmo_factor,
      bgm_mode: activeBgmBtn?.dataset.bgm || "builtin",
      custom_bgm_path: $("#inpBgmPath").value.trim(),
      bgm_volume: parseFloat($("#rngBgmVol").value || "0.80"),
    };
  }

  // ------------------------------------------------------------------
  // Path Setup Modal Wizard
  // ------------------------------------------------------------------
  const WIZ_KEYS = ["custom_demo_dir", "official_demo_dir", "five_e_demo_dir", "pw_demo_dir", "cs2_root"];

  function renderWizardStatuses(statuses) {
    if (!statuses) return;
    for (const k of WIZ_KEYS) {
      const st = statuses[k];
      const el = $(`#wst_${k}`);
      if (el && st) {
        el.textContent = st.text;
        el.className = `wiz-status ${st.level}`;
      }
    }
  }

  async function openPathWizard(firstRun = false) {
    $("#lblWizardTitle").textContent = firstRun
      ? "👋 欢迎使用 CS2 高光自动剪辑器 v2.1！请先确认 Demo 存放路径"
      : "⚙ 配置各平台 Demo 录像目录与 CS2 游戏根目录";
    for (const k of WIZ_KEYS) {
      const val = k === "cs2_root" ? ($("#inpCs2Root").value.trim() || state.settings[k] || "") : (state.settings[k] || "");
      $(`#winp_${k}`).value = val;
    }
    $("#modalPathWizard").classList.remove("hidden");
    await refreshWizardStatusesLive();
  }

  async function refreshWizardStatusesLive() {
    const paths = {};
    for (const k of WIZ_KEYS) paths[k] = $(`#winp_${k}`).value.trim();
    try {
      const res = await apiPost("/api/paths/check", { paths });
      renderWizardStatuses(res.path_statuses);
    } catch (_) {}
  }

  // ------------------------------------------------------------------
  // Event Bindings
  // ------------------------------------------------------------------
  function bindEvents() {
    // Tabs
    $$(".studio-tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        $$(".studio-tab").forEach((t) => t.classList.toggle("active", t === tab));
        $$(".tab-pane").forEach((p) => p.classList.toggle("active", p.id === tab.dataset.tab));
      });
    });

    // Tier Chips
    $$(".tier-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        $$(".tier-chip").forEach((c) => c.classList.toggle("active", c === chip));
        state.tierFilter = chip.dataset.tier;
        renderHighlightCards();
      });
    });

    // Player Filter — STRICT PLAYER-ID LOCK!
    $("#selPlayerFilter").addEventListener("change", (ev) => {
      state.playerFilter = ev.target.value;
      if (state.playerFilter !== "ALL" && state.analysis) {
        // Prune ANY checked highlights belonging to other players so cross-player bleed is impossible!
        const allowed = new Set(
          state.analysis.highlights
            .filter((h) => h.player_steamid === state.playerFilter)
            .map((h) => h.highlight_id)
        );
        for (const hid of Array.from(state.selectedIds)) {
          if (!allowed.has(hid)) state.selectedIds.delete(hid);
        }
        // Auto-select this player's highest-scoring highlight if none selected yet
        if (state.selectedIds.size === 0) {
          const pHls = state.analysis.highlights.filter((h) => h.player_steamid === state.playerFilter);
          if (pHls.length > 0) {
            const best = pHls.reduce((a, b) => (a.score >= b.score ? a : b));
            state.selectedIds.add(best.highlight_id);
          }
        }
      }
      renderHighlightCards();
    });

    $("#selRoundFilter").addEventListener("change", (ev) => {
      state.roundFilter = ev.target.value;
      renderHighlightCards();
    });

    $("#inpNodeSearch").addEventListener("input", (ev) => {
      state.searchQuery = ev.target.value;
      renderHighlightCards();
    });

    // Quick Select Buttons (strictly scoped to currently visible filtered list!)
    $$("[data-qsel]").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (!state.analysis) return;
        const mode = btn.dataset.qsel;
        const pool = getFilteredHighlights();
        if (mode === "none") {
          if (state.playerFilter !== "ALL") {
            pool.forEach((h) => state.selectedIds.delete(h.highlight_id));
          } else {
            state.selectedIds.clear();
          }
        } else if (mode === "all") {
          pool.forEach((h) => state.selectedIds.add(h.highlight_id));
        } else if (mode === "3k_plus") {
          state.selectedIds = new Set(pool.filter((h) => h.kill_count >= 3).map((h) => h.highlight_id));
        } else if (mode === "preaim") {
          state.selectedIds = new Set(pool.filter((h) => h.is_preaim_or_entry).map((h) => h.highlight_id));
        } else if (mode === "5k") {
          state.selectedIds = new Set(pool.filter((h) => h.kill_count >= 5).map((h) => h.highlight_id));
        } else if (mode === "top1" && pool.length) {
          const best = pool.reduce((a, b) => (a.score >= b.score ? a : b));
          state.selectedIds = new Set([best.highlight_id]);
        }
        renderHighlightCards();
      });
    });

    // Batch Victim POV On/Off
    const batchSetEpov = (onVal) => {
      if (!state.analysis) return;
      const pool = getFilteredHighlights();
      const targets = state.selectedIds.size > 0
        ? pool.filter((h) => state.selectedIds.has(h.highlight_id))
        : pool;
      for (const h of targets) {
        state.victimPovMap[h.highlight_id] = onVal;
        state.victimPovCustomIds.add(h.highlight_id);
      }
      renderHighlightCards();
    };
    $("#btnBatchEpovOn").addEventListener("click", () => batchSetEpov(true));
    $("#btnBatchEpovOff").addEventListener("click", () => batchSetEpov(false));

    // Modular Camera Controls
    const onModularTweaked = () => {
      refreshStyleBlueprintUI();
      refreshVisibleCardRecipes();
    };
    ["#selIntroMode", "#chkMvpShowcase", "#chkDuel3p", "#chkGlobalOverview", "#chkInterBridge", "#chkOutroPullback", "#selColorGrade"].forEach(
      (sel) => $(sel).addEventListener("change", onModularTweaked)
    );
    $("#chkEnemyPovDefault").addEventListener("change", () => {
      syncUnpinnedVictimPovDefaults();
      refreshStyleBlueprintUI();
    });
    $("#rngSlowmo").addEventListener("input", (ev) => {
      updateSlowmoLabel(ev.target.value);
      onModularTweaked();
    });

    $("#btnResetStyle").addEventListener("click", () => {
      state.victimPovCustomIds.clear();
      selectStyleTemplate(state.activeStyleId, true);
      showToast("已恢复当前风格模板的默认镜头参数", "ok");
    });

    $("#btnSearchStyleBgm").addEventListener("click", () => {
      const prof = state.styleMap[state.activeStyleId];
      if (!prof) return;
      $$(".studio-tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === "tabMusic"));
      $$(".tab-pane").forEach((p) => p.classList.toggle("active", p.id === "tabMusic"));
      $("#inpMusicQuery").value = prof.recommended_bgm_query || "phonk";
      doMusicSearch();
    });

    // Segmented Radios (BGM & FPS)
    $$("#bgmModeGroup .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        $$("#bgmModeGroup .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
      });
    });
    $$("#fpsModeGroup .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        $$("#fpsModeGroup .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
      });
    });

    $("#rngBgmVol").addEventListener("input", (ev) => {
      $("#lblBgmVolVal").textContent = `${Math.round(parseFloat(ev.target.value) * 100)}%`;
    });

    // Demo File Picking & Parsing
    const parseDemoPath = async (p) => {
      if (!p) return;
      $("#inpDemoPath").value = p;
      try {
        $("#btnStartRender").disabled = true;
        const res = await apiPost("/api/demo/parse", { path: p });
        applyAnalysisData(res.analysis);
        updateDiskUI(res.disk);
        showToast(`解析完成：共检出 ${res.analysis.highlights.length} 个战术节点`, "ok");
      } catch (err) {
        showToast(err.message, "err");
      } finally {
        $("#btnStartRender").disabled = state.busy;
      }
    };

    $("#inpDemoPath").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" && $("#inpDemoPath").value.trim()) {
        parseDemoPath($("#inpDemoPath").value.trim());
      }
    });

    $("#btnPickDemoFile").addEventListener("click", async () => {
      try {
        const res = await apiPost("/api/dialog/pick_demo", { platform_key: "" });
        if (res.path) await parseDemoPath(res.path);
      } catch (err) {
        showToast(err.message, "err");
      }
    });

    $$("[data-plat]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const res = await apiPost("/api/dialog/pick_demo", { platform_key: btn.dataset.plat });
          if (res.needs_setup) {
            showToast("请先在路径向导中指定该平台的 Demo 文件夹", "info");
            openPathWizard(false);
          } else if (res.path) {
            await parseDemoPath(res.path);
          }
        } catch (err) {
          showToast(err.message, "err");
        }
      });
    });

    $("#btnLoadLatestDemo").addEventListener("click", async () => {
      try {
        const res = await apiPost("/api/demo/latest", {});
        if (res.needs_setup) {
          showToast("请先配置你的 Demo 存放目录", "info");
          openPathWizard(false);
        } else if (res.path) {
          await parseDemoPath(res.path);
        }
      } catch (err) {
        showToast(err.message, "err");
      }
    });

    // Cache Clean
    $("#btnCleanCache").addEventListener("click", async () => {
      try {
        const res = await apiPost("/api/cache/clean", {});
        updateDiskUI(res.disk);
        showToast("已清空临时解压与录制缓存", "ok");
      } catch (err) {
        showToast(err.message, "err");
      }
    });

    // Music Search, Preview & Download
    async function doMusicSearch() {
      const q = $("#inpMusicQuery").value.trim() || "phonk";
      const btn = $("#btnSearchMusic");
      btn.disabled = true;
      btn.textContent = "搜索中...";
      try {
        const res = await apiPost("/api/music/search", { query: q });
        state.tracks = res.tracks || [];
        renderTracksList();
      } catch (err) {
        showToast(err.message, "err");
      } finally {
        btn.disabled = false;
        btn.textContent = "🔍 联网搜歌";
      }
    }

    $("#btnSearchMusic").addEventListener("click", doMusicSearch);
    $("#inpMusicQuery").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") doMusicSearch();
    });
    $$("[data-mtag]").forEach((btn) => {
      btn.addEventListener("click", () => {
        $("#inpMusicQuery").value = btn.dataset.mtag;
        doMusicSearch();
      });
    });

    $("#btnPickLocalBgm").addEventListener("click", async () => {
      const res = await apiPost("/api/dialog/pick_bgm", {});
      if (res.path) {
        $("#inpBgmPath").value = res.path;
        $$("#bgmModeGroup .seg-btn").forEach((b) => b.classList.toggle("active", b.dataset.bgm === "custom"));
      }
    });

    $("#btnPreviewLocalBgm").addEventListener("click", async () => {
      try {
        const res = await apiPost("/api/music/preview", { local_path: $("#inpBgmPath").value.trim() });
        state.previewPlaying = res.playing;
        state.previewTrackId = res.track_id;
        $("#btnPreviewLocalBgm").textContent = res.playing && res.track_id === "__local__" ? "⏹" : "▶";
        renderTracksList();
      } catch (err) {
        showToast(err.message, "err");
      }
    });

    $("#btnOpenMusicDir").addEventListener("click", () => apiPost("/api/folder/open", { kind: "music" }));
    $("#btnOpenOutputDir").addEventListener("click", () =>
      apiPost("/api/folder/open", { kind: "output", path: $("#inpOutputDir").value.trim() })
    );

    $("#btnPickCs2Root").addEventListener("click", async () => {
      const res = await apiPost("/api/dialog/pick_dir", {
        title: "选择 Counter-Strike Global Offensive 根目录",
        current_dir: $("#inpCs2Root").value.trim(),
      });
      if (res.path) $("#inpCs2Root").value = res.path;
    });

    $("#btnPickOutputDir").addEventListener("click", async () => {
      const res = await apiPost("/api/dialog/pick_dir", {
        title: "选择高光成品 MP4 输出目录",
        current_dir: $("#inpOutputDir").value.trim(),
      });
      if (res.path) $("#inpOutputDir").value = res.path;
    });

    // Path Wizard Modal Events
    $("#btnOpenPathWizard").addEventListener("click", () => openPathWizard(false));
    $("#btnOpenPathWizard2").addEventListener("click", () => openPathWizard(false));
    $("#btnCloseWizard").addEventListener("click", () => $("#modalPathWizard").classList.add("hidden"));
    $("#btnCancelWizard").addEventListener("click", () => $("#modalPathWizard").classList.add("hidden"));

    WIZ_KEYS.forEach((k) => {
      $(`#winp_${k}`).addEventListener("input", () => refreshWizardStatusesLive());
    });

    $$("[data-wpick]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const k = btn.dataset.wpick;
        const inp = $(`#winp_${k}`);
        const res = await apiPost("/api/dialog/pick_dir", {
          title: "选择对应文件夹",
          current_dir: inp.value.trim(),
        });
        if (res.path) {
          inp.value = res.path;
          await refreshWizardStatusesLive();
        }
      });
    });

    $("#btnScanDefaultPaths").addEventListener("click", async () => {
      try {
        const res = await apiPost("/api/paths/scan", { cs2_root: $("#winp_cs2_root").value.trim() });
        const sug = res.suggested || {};
        let filled = 0;
        for (const [k, val] of Object.entries(sug)) {
          const inp = $(`#winp_${k}`);
          if (inp && val && !inp.value.trim()) {
            inp.value = val;
            filled++;
          }
        }
        await refreshWizardStatusesLive();
        showToast(`扫描完成，已自动填入 ${filled} 项本机检测到的默认路径`, "ok");
      } catch (err) {
        showToast(err.message, "err");
      }
    });

    $("#btnSaveWizard").addEventListener("click", async () => {
      const patch = { paths_confirmed: true };
      for (const k of WIZ_KEYS) patch[k] = $(`#winp_${k}`).value.trim();
      try {
        const res = await apiPost("/api/settings/save", { settings: patch, log_saved: true });
        state.settings = res.settings;
        if (patch.cs2_root) $("#inpCs2Root").value = patch.cs2_root;
        if (res.client_patch?.patch_str) {
          $("#lblClientPatch").textContent = `CS2 v${res.client_patch.patch_str} · 官匹 / 5E / 完美`;
        }
        $("#modalPathWizard").classList.add("hidden");
        showToast("路径配置已保存", "ok");
      } catch (err) {
        showToast(err.message, "err");
      }
    });

    // Done Modal
    $("#btnCloseDoneModal").addEventListener("click", () => $("#modalDone").classList.add("hidden"));
    $("#btnDismissDone").addEventListener("click", () => $("#modalDone").classList.add("hidden"));
    $("#btnOpenDoneFolder").addEventListener("click", () => {
      apiPost("/api/folder/open", { kind: "output", path: $("#inpOutputDir").value.trim() });
      $("#modalDone").classList.add("hidden");
    });

    // Start & Stop Production
    $("#btnStartRender").addEventListener("click", async () => {
      if (!state.analysis) {
        showToast("请先导入并解析一场 CS2 比赛录像", "err");
        return;
      }
      if (state.analysis.version_warning) {
        if (!window.confirm(`${state.analysis.version_warning}\n\n确定仍要强行尝试启动 CS2 录制吗？`)) {
          return;
        }
      }

      const settings = collectSettingsPayload();
      const validIds = Array.from(state.selectedIds).filter((hid) => {
        if (state.playerFilter === "ALL") return true;
        const h = state.analysis.highlights.find((x) => x.highlight_id === hid);
        return h && h.player_steamid === state.playerFilter;
      });

      if (!validIds.length) {
        showToast("请在左侧勾选至少 1 个高光节点后再开始剪辑", "err");
        return;
      }

      try {
        await apiPost("/api/render/start", {
          settings,
          selected_ids: validIds,
          victim_pov_map: state.victimPovMap,
          locked_player_steamid: state.playerFilter,
        });
        state.busy = true;
        $("#btnStartRender").disabled = true;
        $("#btnStopRender").disabled = false;
      } catch (err) {
        showToast(err.message, "err");
      }
    });

    $("#btnStopRender").addEventListener("click", async () => {
      try {
        $("#btnStopRender").disabled = true;
        await apiPost("/api/render/stop", {});
      } catch (err) {
        showToast(err.message, "err");
      }
    });

    // Clean shutdown beacon when closing app window
    window.addEventListener("beforeunload", (ev) => {
      if (state.busy) {
        ev.preventDefault();
        ev.returnValue = "当前正在执行高光录制与剪辑任务，确定要退出吗？";
      } else {
        apiPost("/api/settings/save", { settings: collectSettingsPayload() }).catch(() => {});
      }
    });

    window.addEventListener("pagehide", () => {
      if (!state.busy && navigator.sendBeacon) {
        navigator.sendBeacon(`/api/shutdown?token=${encodeURIComponent(TOKEN)}`, "{}");
      }
    });
  }

  function renderTracksList() {
    const box = $("#tracksListBox");
    box.innerHTML = "";
    if (!state.tracks.length) {
      box.innerHTML = `<div class="tracks-empty">未找到匹配的免版权曲目，请尝试英文关键词如 phonk / dark trap / rock</div>`;
      return;
    }

    const frag = document.createDocumentFragment();
    state.tracks.forEach((tr, idx) => {
      const isPlaying = state.previewPlaying && state.previewTrackId === tr.track_id;
      const row = document.createElement("div");
      row.className = "track-item";
      const durStr = tr.duration_sec > 0
        ? `${Math.floor(tr.duration_sec / 60)}:${String(Math.round(tr.duration_sec % 60)).padStart(2, "0")}`
        : "音频流";
      row.innerHTML = `
        <div class="track-meta">
          <div class="track-title">${String(idx + 1).padStart(2, "0")}. ${escapeHtml(tr.title)} — ${escapeHtml(tr.artist)}</div>
          <div class="track-sub">${escapeHtml(tr.source_badge)} · ${escapeHtml(tr.genre || "BGM")} · ${durStr}</div>
        </div>
        <div class="track-btns">
          <button class="btn btn-xs ${isPlaying ? "btn-orange-soft" : "btn-slate"} act-prev">${isPlaying ? "⏹ 停止" : "▶ 试听"}</button>
          <button class="btn btn-xs btn-teal act-dl">⬇ 设为BGM</button>
        </div>
      `;

      row.querySelector(".act-prev").addEventListener("click", async () => {
        try {
          const res = await apiPost("/api/music/preview", { track_id: tr.track_id });
          state.previewPlaying = res.playing;
          state.previewTrackId = res.track_id;
          renderTracksList();
        } catch (err) {
          showToast(err.message, "err");
        }
      });

      const dlBtn = row.querySelector(".act-dl");
      dlBtn.addEventListener("click", async () => {
        dlBtn.disabled = true;
        dlBtn.textContent = "下载中...";
        try {
          const res = await apiPost("/api/music/download", { track_id: tr.track_id });
          $("#inpBgmPath").value = res.saved_path;
          $$("#bgmModeGroup .seg-btn").forEach((b) => b.classList.toggle("active", b.dataset.bgm === "custom"));
          updateDiskUI(res.disk);
          showToast("已下载至本地素材库并设为当前 BGM！", "ok");
        } catch (err) {
          showToast(err.message, "err");
        } finally {
          dlBtn.disabled = false;
          dlBtn.textContent = "⬇ 设为BGM";
        }
      });

      frag.appendChild(row);
    });
    box.appendChild(frag);
  }

  // ------------------------------------------------------------------
  // Live Polling & Heartbeat Loop
  // ------------------------------------------------------------------
  async function pollStatusLoop() {
    try {
      const st = await apiGet(`/api/status?since=${state.latestLogSeq}`);
      state.busy = Boolean(st.busy);
      state.previewPlaying = Boolean(st.preview_playing);
      state.previewTrackId = st.preview_track_id || "";

      appendLogLines(st.logs);

      $("#lblStageText").textContent = st.stage_text || "";
      const pct = Math.max(0, Math.min(100, (st.progress || 0) * 100));
      $("#barTaskFill").style.width = `${pct.toFixed(1)}%`;

      if (st.busy && st.elapsed_sec >= 0) {
        const mm = String(Math.floor(st.elapsed_sec / 60)).padStart(2, "0");
        const ss = String(st.elapsed_sec % 60).padStart(2, "0");
        $("#lblStagePct").textContent = `${pct.toFixed(1)}% | 已耗时 ${mm}:${ss}`;
      } else {
        $("#lblStagePct").textContent = pct > 0 ? `${pct.toFixed(1)}%` : "0.0% | 待命";
      }

      $("#btnStartRender").disabled = st.busy;
      $("#btnStopRender").disabled = !(st.busy && st.busy_kind === "rendering");

      if (st.done_modal) {
        const filesHtml = (st.done_modal.files || [])
          .map((f) => `<div style="padding:4px 0;color:#e2e8f0">• <b>${escapeHtml(f.name)}</b> <span style="color:#94a3b8">(${f.size_mb} MB)</span></div>`)
          .join("");
        $("#doneModalBody").innerHTML = `
          <div style="font-size:12.5px;color:#cbd5e1;margin-bottom:6px">已导出 ${st.done_modal.files.length} 个高光视频至 <code>${escapeHtml(st.done_modal.output_dir)}</code>：</div>
          ${filesHtml}
        `;
        $("#modalDone").classList.remove("hidden");
        apiGet("/api/disk").then((d) => updateDiskUI(d.disk)).catch(() => {});
      }

      if (st.error_modal) {
        showToast(st.error_modal, "err");
      }
    } catch (_) {}

    setTimeout(pollStatusLoop, state.busy ? 360 : 1800);
  }

  // ------------------------------------------------------------------
  // Bootstrap Initialization
  // ------------------------------------------------------------------
  async function initStudio() {
    bindEvents();
    try {
      const boot = await apiGet("/api/bootstrap");
      state.settings = boot.settings || {};
      state.styles = boot.styles || [];
      state.styleMap = Object.fromEntries(state.styles.map((s) => [s.style_id, s]));

      if (boot.client_patch?.patch_str) {
        $("#lblClientPatch").textContent = `CS2 v${boot.client_patch.patch_str} · 1K~5K & 预瞄突破 · 官匹/5E/完美`;
      }
      updateDiskUI(boot.disk);

      // Populate Selectors
      const selIntro = $("#selIntroMode");
      selIntro.innerHTML = (boot.intro_modes || [])
        .map((m) => `<option value="${m.code}">${escapeHtml(m.label)}</option>`)
        .join("");

      const selGrade = $("#selColorGrade");
      selGrade.innerHTML = (boot.color_grades || [])
        .map((g) => `<option value="${g.code}">${escapeHtml(g.label)}</option>`)
        .join("");

      const selRes = $("#selResMode");
      selRes.innerHTML = (boot.resolution_options || [])
        .map((r) => `<option value="${r.code}">${escapeHtml(r.label)}</option>`)
        .join("");

      // Build 7 Style Buttons
      const deck = $("#styleDeckGrid");
      deck.innerHTML = "";
      for (const sp of state.styles) {
        const btn = document.createElement("button");
        btn.className = "style-btn";
        btn.dataset.sid = sp.style_id;
        btn.textContent = sp.short_btn_label;
        btn.addEventListener("click", () => selectStyleTemplate(sp.style_id, true));
        deck.appendChild(btn);
      }

      // Restore Saved Settings into Form Controls
      const cfg = state.settings;
      state.activeStyleId = state.styleMap[cfg.style_id] ? cfg.style_id : "classic_tactical";
      const prof = state.styleMap[state.activeStyleId];

      $("#selIntroMode").value = cfg.intro_mode || prof.intro_mode;
      $("#chkMvpShowcase").checked = Boolean(cfg.enable_mvp_showcase ?? prof.enable_mvp_showcase);
      $("#chkDuel3p").checked = Boolean(cfg.enable_duel_3p ?? prof.enable_duel_3p);
      $("#chkGlobalOverview").checked = Boolean(cfg.enable_global_overview ?? prof.enable_global_overview);
      $("#chkEnemyPovDefault").checked = Boolean(cfg.enable_enemy_pov ?? prof.enable_enemy_pov);
      $("#chkInterBridge").checked = Boolean(cfg.enable_inter_bridge ?? prof.enable_inter_bridge);
      $("#chkOutroPullback").checked = Boolean(cfg.enable_outro_pullback ?? prof.enable_outro_pullback);
      $("#selColorGrade").value = cfg.color_grade_id || prof.color_grade_id;

      const slVal = parseFloat(cfg.slowmo_factor ?? prof.default_slowmo ?? 0.48);
      $("#rngSlowmo").value = String(slVal);
      updateSlowmoLabel(slVal);

      $("#selExportMode").value = cfg.export_mode || "both";
      $("#selResMode").value = cfg.resolution_mode || "game_stretched_1080p";
      $$("#fpsModeGroup .seg-btn").forEach((b) =>
        b.classList.toggle("active", parseInt(b.dataset.fps, 10) === (parseInt(cfg.capture_fps, 10) >= 100 ? 120 : 60))
      );
      $$("#bgmModeGroup .seg-btn").forEach((b) =>
        b.classList.toggle("active", b.dataset.bgm === (cfg.bgm_mode === "custom" ? "custom" : "builtin"))
      );
      $("#inpBgmPath").value = cfg.custom_bgm_path || "";
      const vol = parseFloat(cfg.bgm_volume ?? 0.8);
      $("#rngBgmVol").value = String(vol);
      $("#lblBgmVolVal").textContent = `${Math.round(vol * 100)}%`;
      $("#inpCs2Root").value = cfg.cs2_root || "";
      $("#inpOutputDir").value = cfg.output_dir || "";

      selectStyleTemplate(state.activeStyleId, false);
      if (boot.status?.logs) appendLogLines(boot.status.logs);
      if (boot.analysis) applyAnalysisData(boot.analysis);

      if (!cfg.paths_confirmed) {
        openPathWizard(true);
      }
    } catch (err) {
      showToast(`初始化失败: ${err.message}`, "err");
    }

    pollStatusLoop();
  }

  document.addEventListener("DOMContentLoaded", initStudio);
})();
