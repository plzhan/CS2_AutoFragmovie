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
    orderedSelectedIds: [],
    victimPovMap: {},
    victimPovCustomIds: new Set(),
    fullHudMap: {},
    fullHudCustomIds: new Set(),
    bgmStartMode: "auto", // "auto" | "from_zero" | "manual"
    bgmStartSec: 0.0,
    bgmOverview: null,
    hudCorner: "bottom_right", // "bottom_right" | "top_right" | "off"
    rankMode: "auto", // "auto" | "manual" | "off"
    rankPlatform: "pw", // "pw" | "5e" | "official"
    rankPrefix: "",
    rankTier: "C+",
    hudCorners: [],
    rankPrefixes: [],
    rankPlatformTiers: {},
    userTouchedRankPlatform: false,
    tracks: [],
    previewPlaying: false,
    previewTrackId: "",
    busy: false,
    latestLogSeq: 0,
    dragSrcHid: "",
  };

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  function fmtTimeMMSS(sec, withTenths = false) {
    const s = Math.max(0, Number(sec) || 0);
    const mm = Math.floor(s / 60);
    const rem = s - mm * 60;
    if (withTenths) {
      const whole = Math.floor(rem);
      const tenth = Math.min(9, Math.floor((rem - whole + 1e-4) * 10));
      return `${String(mm).padStart(2, "0")}:${String(whole).padStart(2, "0")}.${tenth}`;
    }
    return `${String(mm).padStart(2, "0")}:${String(Math.floor(rem)).padStart(2, "0")}`;
  }

  function escapeHtml(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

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

  // ------------------------------------------------------------------
  // Ordered Selection Helpers
  // ------------------------------------------------------------------
  function addSelectedId(hid) {
    if (!hid) return;
    state.selectedIds.add(hid);
    if (!state.orderedSelectedIds.includes(hid)) {
      state.orderedSelectedIds.push(hid);
    }
  }

  function removeSelectedId(hid) {
    state.selectedIds.delete(hid);
    state.orderedSelectedIds = state.orderedSelectedIds.filter((x) => x !== hid);
  }

  function clearSelectedIds() {
    state.selectedIds.clear();
    state.orderedSelectedIds = [];
  }

  function setOrderedSelection(ids) {
    const uniq = Array.from(new Set((ids || []).filter(Boolean)));
    state.orderedSelectedIds = uniq;
    state.selectedIds = new Set(uniq);
  }

  function getValidOrderedHighlights() {
    if (!state.analysis || !state.analysis.highlights) return [];
    const hlMap = Object.fromEntries(state.analysis.highlights.map((h) => [h.highlight_id, h]));
    // Sync any stray items in selectedIds not yet in orderedSelectedIds
    for (const hid of state.selectedIds) {
      if (!state.orderedSelectedIds.includes(hid)) state.orderedSelectedIds.push(hid);
    }
    state.orderedSelectedIds = state.orderedSelectedIds.filter((hid) => state.selectedIds.has(hid) && Boolean(hlMap[hid]));

    const out = [];
    for (const hid of state.orderedSelectedIds) {
      const h = hlMap[hid];
      if (!h) continue;
      if (state.playerFilter !== "ALL" && h.player_steamid !== state.playerFilter) continue;
      out.push(h);
    }
    return out;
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
    const interMode = $("#selInterNodeMode").value || prof.inter_node_mode || "flash_cut";
    return {
      style_id: state.activeStyleId,
      intro_mode: $("#selIntroMode").value || prof.intro_mode || "orbit_120",
      inter_node_mode: interMode,
      enable_mvp_showcase: $("#chkMvpShowcase").checked,
      enable_duel_3p: $("#chkDuel3p").checked,
      max_duel_3p_per_round: Math.max(1, prof.max_duel_3p_per_round || 1),
      enable_global_overview: $("#chkGlobalOverview").checked,
      enable_enemy_pov: $("#chkEnemyPovDefault").checked,
      enable_full_hud: Boolean($("#chkFullHudDefault")?.checked),
      enable_inter_bridge: interMode === "bridge_3d",
      enable_outro_pullback: $("#chkOutroPullback").checked,
      color_grade_id: $("#selColorGrade").value || prof.color_grade_id || "classic_vivid",
      slowmo_factor: parseFloat($("#rngSlowmo").value || "0.48"),
    };
  }

  function isModifiedFromTemplate(dcfg) {
    const prof = state.styleMap[state.activeStyleId];
    if (!prof) return false;
    const profInter = prof.inter_node_mode || (prof.enable_inter_bridge ? "bridge_3d" : "flash_cut");
    return (
      dcfg.intro_mode !== prof.intro_mode ||
      dcfg.inter_node_mode !== profInter ||
      dcfg.enable_mvp_showcase !== prof.enable_mvp_showcase ||
      dcfg.enable_duel_3p !== prof.enable_duel_3p ||
      dcfg.enable_global_overview !== prof.enable_global_overview ||
      dcfg.enable_enemy_pov !== prof.enable_enemy_pov ||
      dcfg.enable_outro_pullback !== prof.enable_outro_pullback ||
      dcfg.color_grade_id !== prof.color_grade_id ||
      Math.abs(dcfg.slowmo_factor - prof.default_slowmo) > 0.02
    );
  }

  function estimateNodeDurationSec(hl, idx, totalNodes, dcfg) {
    const rawSpan = Math.max(0, Number(hl.combat_span_sec || 0));
    // Intra-round long rotations (>3.6s) are smoothly compressed by our 2.2x~8.5x Time-Warp Fast-Forward Bridge!
    let dur = rawSpan <= 3.6
      ? rawSpan
      : (3.2 + Math.min(2.4, 0.75 + 0.28 * Math.sqrt(Math.max(0, rawSpan - 2.2))));
    dur += hl.is_preaim_or_entry && hl.kill_count <= 2 ? 2.85 : 2.35;
    if (dcfg.slowmo_factor < 0.95) {
      dur += 0.36 * (1.0 / Math.max(0.35, dcfg.slowmo_factor) - 1.0);
    }
    if (state.victimPovMap[hl.highlight_id]) {
      dur += 1.45;
    }
    if (idx === 0) {
      if (dcfg.enable_mvp_showcase || dcfg.intro_mode === "mvp_low_angle") dur += 3.15;
      if (dcfg.intro_mode !== "instant_pov" && dcfg.intro_mode !== "mvp_low_angle") dur += 2.05;
    } else if (dcfg.inter_node_mode === "bridge_3d") {
      dur += 3.1;
    } else {
      dur -= 0.14;
    }
    if (idx === totalNodes - 1 && dcfg.enable_outro_pullback) {
      dur += 2.45;
    }
    return Math.max(2.2, dur);
  }

  function populateRankTierOptions(platformKey, desiredTier = "") {
    const plat = state.rankPlatformTiers[platformKey] ? platformKey : "pw";
    state.rankPlatform = plat;
    const tiers = state.rankPlatformTiers[plat] || [
      { code: "none", label: "暂不标记段位", color: "silver" },
      { code: "C", label: "C", color: "cyan" },
      { code: "C+", label: "C+", color: "cyan" },
      { code: "B+", label: "B+", color: "purple" },
      { code: "A+", label: "A+", color: "red" },
      { code: "S", label: "S", color: "gold" },
    ];
    const optsHtml = tiers
      .map((t) => `<option value="${escapeHtml(t.code)}">${escapeHtml(t.label)}</option>`)
      .join("");
    if ($("#selRankTier")) $("#selRankTier").innerHTML = optsHtml;
    if ($("#selSbRankTier")) $("#selSbRankTier").innerHTML = optsHtml;

    const codes = new Set(tiers.map((t) => t.code));
    let chosen = desiredTier && codes.has(desiredTier) ? desiredTier : "";
    if (!chosen) {
      const defByPlat = plat === "official" ? "小老鹰 LE" : "C+";
      chosen = codes.has(defByPlat) ? defByPlat : (tiers[1]?.code || tiers[0]?.code || "C+");
    }
    state.rankTier = chosen;
    if ($("#selRankPlatform")) $("#selRankPlatform").value = plat;
    if ($("#selSbRankPlatform")) $("#selSbRankPlatform").value = plat;
    if ($("#selRankTier")) $("#selRankTier").value = chosen;
    if ($("#selSbRankTier")) $("#selSbRankTier").value = chosen;
  }

  function resolveClientPreviewRank() {
    const validOrd = getValidOrderedHighlights();
    let sampleHl = validOrd[0] || null;
    let lockedP = null;
    if (state.analysis) {
      if (state.playerFilter !== "ALL") {
        lockedP = state.analysis.players.find((p) => p.steamid === state.playerFilter) || null;
      }
      if (!sampleHl && state.analysis.highlights?.length) {
        sampleHl =
          state.analysis.highlights.find((h) => h.highlight_id === state.analysis.top_highlight_id) ||
          state.analysis.highlights[0];
      }
    }

    const roundStr = sampleHl ? String(sampleHl.round_num).padStart(2, "0") : "13";
    const isPistol = Boolean(sampleHl ? sampleHl.is_pistol_round : true);
    const playerName = sampleHl?.player_name || lockedP?.primary_name || "plzhan";
    const autoRank = (sampleHl?.player_auto_rank || lockedP?.detected_rank_text || "").trim();
    const autoColor = (sampleHl?.player_auto_rank_tier || lockedP?.detected_rank_tier || "").trim();

    if (state.hudCorner === "off") {
      return { cornerOff: true, roundStr, isPistol, playerName, rankText: "", rankColor: "", isAutoDetected: false };
    }
    if (state.rankMode === "off") {
      return { cornerOff: false, roundStr, isPistol, playerName, rankText: "", rankColor: "", isAutoDetected: false };
    }
    if (state.rankMode === "auto" && autoRank) {
      return {
        cornerOff: false,
        roundStr,
        isPistol,
        playerName,
        rankText: autoRank,
        rankColor: autoColor || "cyan",
        isAutoDetected: true,
      };
    }

    const tierCode = (state.rankTier || "").trim();
    if (!tierCode || tierCode.toLowerCase() === "none") {
      return { cornerOff: false, roundStr, isPistol, playerName, rankText: "", rankColor: "", isAutoDetected: false };
    }
    const tiers = state.rankPlatformTiers[state.rankPlatform] || [];
    const tierObj = tiers.find((t) => t.code === tierCode);
    let col = tierObj?.color || "cyan";
    const pref = (state.rankPrefix || "").trim();
    if (pref === "魔王" && ["cyan", "purple", "red"].includes(col)) {
      col = "gold";
    }
    const fullText = pref ? `${pref} ${tierCode}` : tierCode;
    return {
      cornerOff: false,
      roundStr,
      isPistol,
      playerName,
      rankText: fullText,
      rankColor: col,
      isAutoDetected: false,
    };
  }

  function refreshHudCornerMiniPreviews() {
    if ($("#selHudCorner")) $("#selHudCorner").value = state.hudCorner;
    if ($("#selSbHudCorner")) $("#selSbHudCorner").value = state.hudCorner;
    if ($("#selRankMode")) $("#selRankMode").value = state.rankMode;
    if ($("#selSbRankMode")) $("#selSbRankMode").value = state.rankMode;
    if ($("#selRankPlatform")) $("#selRankPlatform").value = state.rankPlatform;
    if ($("#selSbRankPlatform")) $("#selSbRankPlatform").value = state.rankPlatform;
    if ($("#selRankPrefix")) $("#selRankPrefix").value = state.rankPrefix;
    if ($("#selSbRankPrefix")) $("#selSbRankPrefix").value = state.rankPrefix;
    if ($("#selRankTier")) $("#selRankTier").value = state.rankTier;
    if ($("#selSbRankTier")) $("#selSbRankTier").value = state.rankTier;

    const disableDropdowns = state.hudCorner === "off" || state.rankMode === "off";
    const tabBox = $("#tabRankSelectorBox");
    const sbWrap = $("#sbRankSelectsWrap");
    if (tabBox) tabBox.style.opacity = disableDropdowns ? "0.48" : "1";
    if (sbWrap) sbWrap.style.opacity = disableDropdowns ? "0.42" : "1";
    ["#selRankPlatform", "#selRankPrefix", "#selRankTier", "#selSbRankPlatform", "#selSbRankPrefix", "#selSbRankTier"].forEach((s) => {
      const el = $(s);
      if (el) el.disabled = disableDropdowns;
    });

    const info = resolveClientPreviewRank();
    let html = "";
    if (info.cornerOff) {
      html = `<div class="hud-mini-info"><span class="muted-xs">🚫 纯净画面模式 (无角标叠加)</span></div>`;
    } else {
      const crestSym = info.rankColor === "gold" ? "★" : (info.rankColor === "red" || info.rankColor === "purple" ? "❖" : "◈");
      const crestHtml = info.rankText
        ? `<div class="hud-mini-crest tier-${escapeHtml(info.rankColor || "cyan")}"><span>${crestSym} ${escapeHtml(info.rankText)}</span></div>`
        : "";
      const pistolHtml = info.isPistol ? `<span style="color:#cbd5e1;font-weight:700"> · 手枪局</span>` : "";
      const pShort = info.playerName.length > 13 ? `${info.playerName.slice(0, 12)}…` : info.playerName;
      html = `${crestHtml}<div class="hud-mini-info"><span><b style="color:#ffb800">ROUND ${escapeHtml(info.roundStr)}</b>${pistolHtml} &nbsp;|&nbsp; <b style="color:#38bdf8">${escapeHtml(pShort)}</b></span></div>`;
    }

    if ($("#tabHudMiniPreview")) $("#tabHudMiniPreview").innerHTML = html;
    if ($("#sbHudMiniPreview")) $("#sbHudMiniPreview").innerHTML = html;

    const hintEl = $("#lblAutoRankHint");
    if (hintEl) {
      const posLabel = state.hudCorner === "top_right" ? "右上角" : state.hudCorner === "off" ? "已隐藏" : "右下角";
      if (info.isAutoDetected) {
        hintEl.textContent = `✨ 已从录像自动识别段位 (${posLabel}):`;
        hintEl.style.color = "#34d399";
      } else if (state.analysis && !state.analysis.has_auto_ranks && state.rankMode === "auto") {
        hintEl.textContent = `${state.analysis.platform || "完美/5E"}天梯采用所选段位 (${posLabel}):`;
        hintEl.style.color = "#94a3b8";
      } else {
        hintEl.textContent = `角标实机预览 (${posLabel}):`;
        hintEl.style.color = "#94a3b8";
      }
    }
  }

  function estimateTotalMasterDurationSec() {
    const ordered = getValidOrderedHighlights();
    if (!ordered.length) return 35.0;
    const dcfg = getCurrentDirectorConfig();
    let total = 0.0;
    ordered.forEach((hl, idx) => {
      total += estimateNodeDurationSec(hl, idx, ordered.length, dcfg);
    });
    return Math.max(4.0, total);
  }

  // Instant <0.05ms Client-Side Live Camera Recipe Preview
  function computeLiveCameraPreview(hl, dcfg, victimPovOn, fullHudOn = false) {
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

    if (Number(hl.combat_span_sec || 0) >= 4.2 && hl.kill_count >= 2) {
      parts.push("⏩同局转点倍速连贯");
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

    if (fullHudOn) {
      parts.push("🎮血量·枪械·雷达HUD");
    }

    if (dcfg.inter_node_mode === "bridge_3d") {
      parts.push("🌐跨段3D移步");
    } else if (dcfg.inter_node_mode === "whip_cut") {
      parts.push("💨节点甩切");
    } else {
      parts.push("⚡节点闪切");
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

    // Keep storyboard modal inter-node buttons in sync
    $$("#sbInterModeGroup .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.imode === dcfg.inter_node_mode);
    });
  }

  function selectStyleTemplate(styleId, applyPreset = true) {
    if (!state.styleMap[styleId]) styleId = "classic_tactical";
    state.activeStyleId = styleId;
    const prof = state.styleMap[styleId];

    if (applyPreset && prof) {
      $("#selIntroMode").value = prof.intro_mode;
      $("#selInterNodeMode").value = prof.inter_node_mode || (prof.enable_inter_bridge ? "bridge_3d" : "flash_cut");
      $("#chkMvpShowcase").checked = prof.enable_mvp_showcase;
      $("#chkDuel3p").checked = prof.enable_duel_3p;
      $("#chkGlobalOverview").checked = prof.enable_global_overview;
      $("#chkEnemyPovDefault").checked = prof.enable_enemy_pov;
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

  function syncUnpinnedFullHudDefaults() {
    if (!state.analysis) return;
    const globalHud = Boolean($("#chkFullHudDefault")?.checked);
    for (const hl of state.analysis.highlights) {
      if (!state.fullHudCustomIds.has(hl.highlight_id)) {
        state.fullHudMap[hl.highlight_id] = globalHud;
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

  function refreshCardOrderPills() {
    const validOrdered = getValidOrderedHighlights();
    const rankMap = {};
    validOrdered.forEach((h, idx) => {
      rankMap[h.highlight_id] = idx + 1;
    });
    $$(".hl-card").forEach((card) => {
      const hid = card.dataset.hid;
      const pill = card.querySelector(".hl-order-pill");
      if (!pill) return;
      const r = rankMap[hid];
      if (r) {
        pill.textContent = `#${r}`;
        pill.classList.remove("unselected");
      } else {
        pill.textContent = "—";
        pill.classList.add("unselected");
      }
    });
  }

  function renderHighlightCards() {
    const viewport = $("#cardsViewport");
    viewport.innerHTML = "";
    updateTierCountsForScope();

    if (!state.analysis) {
      const empty = document.createElement("div");
      empty.className = "empty-placeholder";
      empty.id = "emptyPlaceholder";
      empty.innerHTML = `
        <div class="empty-emblem">⌖</div>
        <div class="empty-heading">COUNTER-STRIKE 2 TACTICAL NODE ANALYZER v2.2.1</div>
        <p class="empty-desc">
          点击上方 <b>「📂 选择文件」</b> 或 <b>「⚡ 载入最新对局」</b><br />
          自动解析整场 <b>1K ~ 5K 全档位节点</b>、<b>「🎯 预瞄搜点突破」</b> 与 <b>官匹内置段位（完美/5E支持固定格式段位角标）</b><br />
          支持 <b>同回合内倍速快进一镜连贯</b>、<b>跨回合极速闪切 + 右下角极简回合/段位角标</b> 与 <b>全片连贯配乐选段</b>
        </p>
      `;
      viewport.appendChild(empty);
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

    const validOrdered = getValidOrderedHighlights();
    const rankMap = {};
    validOrdered.forEach((h, idx) => {
      rankMap[h.highlight_id] = idx + 1;
    });

    const dcfg = getCurrentDirectorConfig();
    const frag = document.createDocumentFragment();

    for (const hl of list) {
      const isSel = state.selectedIds.has(hl.highlight_id);
      const seqRank = rankMap[hl.highlight_id];
      const epovOn = Boolean(state.victimPovMap[hl.highlight_id]);
      const fhudOn = Boolean(state.fullHudMap[hl.highlight_id]);
      const tv = tierVisual(hl);
      const recipe = computeLiveCameraPreview(hl, dcfg, epovOn, fhudOn);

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
        <div class="hl-select-cell">
          <input type="checkbox" class="hl-check-box" ${isSel ? "checked" : ""} aria-label="勾选高光节点" />
          <span class="hl-order-pill${seqRank ? "" : " unselected"}" title="成片播放顺位">${seqRank ? `#${seqRank}` : "—"}</span>
        </div>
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
        <div class="hl-toggles-group">
          <label class="full-hud-toggle${fhudOn ? " on" : ""}" title="统一开关该节点的游戏内实战HUD：血量/护甲、枪械弹药道具、左上小地图雷达与回合时间（0额外性能开销）">
            <input type="checkbox" class="fhud-chk" ${fhudOn ? "checked" : ""} />
            <span class="fhud-lbl">${fhudOn ? "🎮 血量·枪械·地图" : "🎮 原生HUD"}</span>
          </label>
          <label class="victim-pov-toggle${epovOn ? " on" : ""}" title="独立控制该节点是否强制穿插受害者第一视角">
            <input type="checkbox" class="epov-chk" ${epovOn ? "checked" : ""} />
            <span class="epov-lbl">${epovOn ? "👁 必带受害者" : "👁 受害者"}</span>
          </label>
        </div>
      `;

      const mainChk = card.querySelector(".hl-check-box");
      const togglesBox = card.querySelector(".hl-toggles-group");
      const fhudWrap = card.querySelector(".full-hud-toggle");
      const fhudChk = card.querySelector(".fhud-chk");
      const fhudLbl = card.querySelector(".fhud-lbl");
      const epovWrap = card.querySelector(".victim-pov-toggle");
      const epovChk = card.querySelector(".epov-chk");
      const epovLbl = card.querySelector(".epov-lbl");
      const recipeSpan = card.querySelector(".hl-cam-recipe");

      const applyMainSelect = (checked) => {
        if (checked) addSelectedId(hl.highlight_id);
        else removeSelectedId(hl.highlight_id);
        mainChk.checked = checked;
        card.classList.toggle("selected", checked);
        refreshCardOrderPills();
        updateSelectionSummaryUI();
      };

      card.addEventListener("click", (ev) => {
        if (togglesBox.contains(ev.target)) return;
        if (ev.target === mainChk) {
          applyMainSelect(mainChk.checked);
        } else {
          applyMainSelect(!mainChk.checked);
        }
      });

      togglesBox.addEventListener("click", (ev) => {
        ev.stopPropagation();
      });

      fhudChk.addEventListener("change", () => {
        const on = fhudChk.checked;
        state.fullHudMap[hl.highlight_id] = on;
        state.fullHudCustomIds.add(hl.highlight_id);
        fhudWrap.classList.toggle("on", on);
        fhudLbl.textContent = on ? "🎮 血量·枪械·地图" : "🎮 原生HUD";
        recipeSpan.textContent = `运镜: [${computeLiveCameraPreview(hl, getCurrentDirectorConfig(), Boolean(state.victimPovMap[hl.highlight_id]), on)}]`;
        updateSelectionSummaryUI();
      });

      epovChk.addEventListener("change", () => {
        const on = epovChk.checked;
        state.victimPovMap[hl.highlight_id] = on;
        state.victimPovCustomIds.add(hl.highlight_id);
        epovWrap.classList.toggle("on", on);
        epovLbl.textContent = on ? "👁 必带受害者" : "👁 受害者";
        recipeSpan.textContent = `运镜: [${computeLiveCameraPreview(hl, getCurrentDirectorConfig(), on, Boolean(state.fullHudMap[hl.highlight_id]))}]`;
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
        const fhud = Boolean(state.fullHudMap[hid]);
        el.textContent = `运镜: [${computeLiveCameraPreview(hl, dcfg, on, fhud)}]`;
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

    const validSelected = getValidOrderedHighlights();
    const cnt = validSelected.length;
    const epovCnt = validSelected.filter((h) => state.victimPovMap[h.highlight_id]).length;
    const hudCnt = validSelected.filter((h) => state.fullHudMap[h.highlight_id]).length;
    const hudPart = hudCnt > 0 ? ` · ${hudCnt}段HUD` : "";
    $("#lblSelectedCounter").textContent = cnt > 0 ? `已选 ${cnt} 段 (${epovCnt}受害者${hudPart})` : "已选 0 段";

    const sub = $("#lblLaunchTarget");
    if (!state.analysis) {
      sub.textContent = "请先导入并勾选高光节点";
    } else if (cnt === 0) {
      sub.textContent = lockedPlayerObj ? `请勾选 ${lockedPlayerObj.primary_name} 的高光卡片` : "请在左侧勾选至少 1 段节点";
    } else {
      const names = Array.from(new Set(validSelected.map((h) => h.player_name)));
      const who = names.length === 1 ? `主角: ${names[0]}` : `多玩家 (${names.length}人)`;
      const firstTag = `开篇:R${String(validSelected[0].round_num).padStart(2, "0")}`;
      sub.textContent = `${who} · 共 ${cnt} 段 (${firstTag} · 点击排片确认)`;
    }
    refreshHudCornerMiniPreviews();
  }

  function applyAnalysisData(analysis) {
    state.analysis = analysis;
    clearSelectedIds();
    state.victimPovMap = {};
    state.victimPovCustomIds.clear();
    state.fullHudMap = {};
    state.fullHudCustomIds.clear();
    state.playerFilter = "ALL";
    state.roundFilter = "ALL";
    state.searchQuery = "";
    $("#inpNodeSearch").value = "";

    if (!analysis) return;

    const ver = analysis.demo_patch_version ? `v${analysis.demo_patch_version}` : "未知版本";
    const warn = analysis.version_warning ? " ⚠旧版协议" : "";
    const rankTag = analysis.has_auto_ranks ? " · ✨已识别段位" : "";
    const sumEl = $("#lblMatchSummary");
    sumEl.textContent = `[${analysis.platform} · ${ver}${warn}${rankTag}] ${analysis.map_display} · ${analysis.total_rounds}局 · ${analysis.counts["3k_plus"]}多杀 / ${analysis.counts.preaim_12k}突破`;
    sumEl.style.color = analysis.version_warning ? "#ef4444" : "#ffb800";

    // Auto-match rank dropdown platform to detected Demo platform unless manually overridden
    if (!state.userTouchedRankPlatform) {
      const platStr = String(analysis.platform || "");
      if (analysis.has_auto_ranks || platStr.includes("官")) {
        populateRankTierOptions("official", state.rankTier);
      } else if (platStr.includes("5E")) {
        populateRankTierOptions("5e", state.rankTier);
      } else if (platStr.includes("完美")) {
        populateRankTierOptions("pw", state.rankTier);
      }
    }

    const globalEpov = $("#chkEnemyPovDefault").checked;
    const globalFullHud = Boolean($("#chkFullHudDefault")?.checked);
    const initIds = [];
    for (const h of analysis.highlights) {
      if (h.kill_count >= 5 || h.highlight_id === analysis.top_highlight_id) {
        initIds.push(h.highlight_id);
      }
      state.victimPovMap[h.highlight_id] = Boolean(globalEpov && h.enemy_pov_avail > 0);
      state.fullHudMap[h.highlight_id] = globalFullHud;
    }
    setOrderedSelection(initIds);

    // Populate Player Filter
    const selP = $("#selPlayerFilter");
    selP.innerHTML = `<option value="ALL">全部玩家 (全场 ${analysis.highlights.length} 节点)</option>`;
    for (const p of analysis.players) {
      const opt = document.createElement("option");
      opt.value = p.steamid;
      const pRank = p.detected_rank_text ? ` [${p.detected_rank_text}]` : "";
      opt.textContent = `${p.display_name}${pRank}  [${p.multikill_total}多杀 · ${p.preaim_entry_count}突破 | ${p.kills}K/${p.deaths}D ${Math.round(p.hs_percent)}%HS]`;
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

  function getActiveBgmMode() {
    const activeBgmBtn = $("#bgmModeGroup .seg-btn.active");
    return activeBgmBtn?.dataset.bgm || "builtin";
  }

  function setActiveBgmMode(mode) {
    const m = mode === "custom" ? "custom" : "builtin";
    $$("#bgmModeGroup .seg-btn").forEach((b) => b.classList.toggle("active", b.dataset.bgm === m));
    $$("#sbBgmModeGroup .seg-btn").forEach((b) => b.classList.toggle("active", b.dataset.sbbgm === m));
    $("#sbBuiltinBgmPane").classList.toggle("hidden", m === "custom");
    $("#sbCustomBgmPane").classList.toggle("hidden", m !== "custom");
  }

  function getEffectiveBgmStartSec() {
    if (state.bgmStartMode === "from_zero") return 0.0;
    if (state.bgmStartMode === "manual") return Math.max(0.0, Number(state.bgmStartSec) || 0.0);
    if (state.bgmOverview && state.bgmOverview.available) {
      return Math.max(0.0, Number(state.bgmOverview.auto_drop_sec) || 0.0);
    }
    return 0.0;
  }

  function syncBgmStartControlsUI() {
    const mode = state.bgmStartMode;
    const sec = Math.max(0, Number(state.bgmStartSec) || 0);
    const songDur = state.bgmOverview?.available ? Math.max(5, Number(state.bgmOverview.duration_sec) || 180) : 240;

    $$("#tabBgmStartModeGroup .seg-btn").forEach((b) => b.classList.toggle("active", b.dataset.bstart === mode));
    $$("#sbStartCueModeGroup .seg-btn").forEach((b) => b.classList.toggle("active", b.dataset.scue === mode));

    $("#tabBgmManualRow").classList.toggle("hidden", mode !== "manual");
    $("#rngTabBgmStartSec").max = String(Math.max(1, Math.floor(songDur - 2)));
    $("#rngTabBgmStartSec").value = String(Math.min(songDur, sec));
    $("#lblTabBgmStartSec").textContent = fmtTimeMMSS(sec);

    if (mode === "from_zero") {
      $("#lblTabBgmCueSummary").textContent = "⏮ 从 00:00 完整起播";
    } else if (mode === "manual") {
      $("#lblTabBgmCueSummary").textContent = `✂️ 从 ${fmtTimeMMSS(sec)} 连贯起播`;
    } else {
      const autoTxt = state.bgmOverview?.available ? ` (${fmtTimeMMSS(state.bgmOverview.auto_drop_sec)})` : "";
      $("#lblTabBgmCueSummary").textContent = `🎯 智能副歌起播${autoTxt}`;
    }

    // Update Storyboard Waveform & Slider
    const maxStart = Math.max(0, songDur - 2);
    const effStart = Math.min(maxStart, getEffectiveBgmStartSec());
    const estDur = estimateTotalMasterDurationSec();
    const effEnd = Math.min(songDur, effStart + estDur);

    $("#rngSbStartSec").max = String(maxStart.toFixed(1));
    $("#rngSbStartSec").value = String(effStart.toFixed(1));
    $("#lblSbExactSec").textContent = fmtTimeMMSS(effStart, true);
    $("#lblSbWindowReadout").textContent = `起播 ${fmtTimeMMSS(effStart)} ➔ 结束 ${fmtTimeMMSS(effEnd)} (连贯约 ${Math.round(estDur)}s)`;

    // Highlight active cue chip
    $$(".sb-cue-chip").forEach((chip) => {
      const csec = parseFloat(chip.dataset.csec || "0");
      const ckind = chip.dataset.ckind || "";
      const match =
        (mode === "from_zero" && ckind === "zero") ||
        (mode === "auto" && ckind === "auto") ||
        (mode === "manual" && Math.abs(csec - effStart) <= 0.8);
      chip.classList.toggle("active", match);
    });

    // Update Waveform Window & Active Bars
    const winEl = $("#sbWaveformWindow");
    const winTag = $("#lblSbWfWinTag");
    if (winEl && songDur > 0.5) {
      const leftPct = Math.max(0, Math.min(96, (effStart / songDur) * 100));
      const widthPct = Math.max(3, Math.min(100 - leftPct, (estDur / songDur) * 100));
      winEl.style.left = `${leftPct.toFixed(2)}%`;
      winEl.style.width = `${widthPct.toFixed(2)}%`;
      winTag.textContent = `▶ 起播 ${fmtTimeMMSS(effStart)}`;

      const bars = $$("#sbWaveformBars .sb-wf-bar");
      const nBars = bars.length;
      if (nBars > 0) {
        const i0 = Math.floor((effStart / songDur) * nBars);
        const i1 = Math.ceil((effEnd / songDur) * nBars);
        bars.forEach((bar, idx) => {
          bar.classList.toggle("in-window", idx >= i0 && idx <= i1);
        });
      }
    }
  }

  async function refreshBgmAnalysis() {
    const bgmPath = $("#inpBgmPath").value.trim();
    const estDur = estimateTotalMasterDurationSec();

    if (!bgmPath) {
      state.bgmOverview = null;
      $("#lblSbTrackName").textContent = "尚未选择本地或已下载的 BGM 文件";
      $("#lblSbTrackMeta").textContent = "可点击右上角「📂 选择本地音乐」或前往「🎵 配乐与搜歌」下载";
      renderDefaultWaveformPlaceholder();
      syncBgmStartControlsUI();
      return;
    }

    try {
      const res = await apiPost("/api/music/analyze_bgm", {
        local_path: bgmPath,
        est_video_dur: estDur,
      });
      if (!res.available) {
        state.bgmOverview = null;
        $("#lblSbTrackName").textContent = bgmPath.split(/[\\/]/).pop() || "未找到音频文件";
        $("#lblSbTrackMeta").textContent = res.reason || "";
        renderDefaultWaveformPlaceholder();
        syncBgmStartControlsUI();
        return;
      }

      state.bgmOverview = res;
      $("#lblSbTrackName").textContent = `🎵 ${res.name}`;
      $("#lblSbTrackMeta").textContent = `总长 ${fmtTimeMMSS(res.duration_sec)} · 节奏 ~${Math.round(res.bpm)} BPM`;

      // Render 112 energy bars
      const barsWrap = $("#sbWaveformBars");
      barsWrap.innerHTML = "";
      const wf = res.waveform || [];
      const frag = document.createDocumentFragment();
      for (let i = 0; i < wf.length; i++) {
        const b = document.createElement("div");
        b.className = "sb-wf-bar";
        const hPct = Math.max(10, Math.min(100, Math.round(wf[i] * 100)));
        b.style.height = `${hPct}%`;
        frag.appendChild(b);
      }
      barsWrap.appendChild(frag);

      // Render Smart Cue Chips
      const chipsRow = $("#sbCueChipsRow");
      chipsRow.innerHTML = "";
      for (const cue of res.cues || []) {
        const btn = document.createElement("button");
        btn.className = "sb-cue-chip";
        btn.dataset.csec = String(cue.sec);
        btn.dataset.ckind = cue.kind;
        btn.textContent = `${cue.label} [${fmtTimeMMSS(cue.sec)}]`;
        btn.addEventListener("click", () => {
          if (cue.kind === "zero") {
            state.bgmStartMode = "from_zero";
            state.bgmStartSec = 0.0;
          } else if (cue.kind === "auto") {
            state.bgmStartMode = "auto";
            state.bgmStartSec = cue.sec;
          } else {
            state.bgmStartMode = "manual";
            state.bgmStartSec = cue.sec;
          }
          syncBgmStartControlsUI();
        });
        chipsRow.appendChild(btn);
      }

      if (state.bgmStartMode === "auto") {
        state.bgmStartSec = Number(res.auto_drop_sec) || 0.0;
      }
      syncBgmStartControlsUI();
    } catch (err) {
      state.bgmOverview = null;
      renderDefaultWaveformPlaceholder();
      syncBgmStartControlsUI();
    }
  }

  function renderDefaultWaveformPlaceholder() {
    const barsWrap = $("#sbWaveformBars");
    if (!barsWrap) return;
    barsWrap.innerHTML = "";
    const frag = document.createDocumentFragment();
    for (let i = 0; i < 112; i++) {
      const b = document.createElement("div");
      b.className = "sb-wf-bar";
      const h = 22 + Math.round(35 * Math.abs(Math.sin(i * 0.19)));
      b.style.height = `${h}%`;
      frag.appendChild(b);
    }
    barsWrap.appendChild(frag);
    $("#sbCueChipsRow").innerHTML = "";
  }

  function collectSettingsPayload() {
    const dcfg = getCurrentDirectorConfig();
    const activeFpsBtn = $("#fpsModeGroup .seg-btn.active");
    return {
      cs2_root: $("#inpCs2Root").value.trim(),
      output_dir: $("#inpOutputDir").value.trim(),
      export_mode: $("#selExportMode").value,
      resolution_mode: $("#selResMode").value,
      capture_fps: parseInt(activeFpsBtn?.dataset.fps || "60", 10),
      style_id: dcfg.style_id,
      intro_mode: dcfg.intro_mode,
      inter_node_mode: dcfg.inter_node_mode,
      enable_mvp_showcase: dcfg.enable_mvp_showcase,
      enable_duel_3p: dcfg.enable_duel_3p,
      enable_global_overview: dcfg.enable_global_overview,
      enable_enemy_pov: dcfg.enable_enemy_pov,
      enable_full_hud: dcfg.enable_full_hud,
      enable_3d_cam: dcfg.enable_inter_bridge,
      enable_inter_bridge: dcfg.enable_inter_bridge,
      enable_outro_pullback: dcfg.enable_outro_pullback,
      color_grade_id: dcfg.color_grade_id,
      slowmo_factor: dcfg.slowmo_factor,
      bgm_mode: getActiveBgmMode(),
      custom_bgm_path: $("#inpBgmPath").value.trim(),
      bgm_volume: parseFloat($("#rngBgmVol").value || "0.80"),
      bgm_start_mode: state.bgmStartMode,
      bgm_start_sec: Number(getEffectiveBgmStartSec().toFixed(2)),
      hud_corner: state.hudCorner,
      rank_badge_mode: state.rankMode,
      rank_platform: state.rankPlatform,
      rank_prefix: state.rankPrefix,
      rank_tier: state.rankTier,
    };
  }

  // ------------------------------------------------------------------
  // Pre-Render Director Storyboard, Node Sequencer & BGM Start-Cue Modal
  // ------------------------------------------------------------------
  function renderStoryboardTimeline() {
    const listBox = $("#sbTimelineList");
    listBox.innerHTML = "";

    const ordered = getValidOrderedHighlights();
    const n = ordered.length;
    const dcfg = getCurrentDirectorConfig();
    const estTotal = estimateTotalMasterDurationSec();

    $("#lblSbCountPill").textContent = `共 ${n} 段节点`;
    $("#lblSbEstDurPill").textContent = `预计全片 ~${fmtTimeMMSS(estTotal)}`;

    const cutText =
      dcfg.inter_node_mode === "bridge_3d"
        ? "🌐 跨回合 3D 走廊移步换境 + 角标切局提示（配乐连贯不断）"
        : dcfg.inter_node_mode === "whip_cut"
        ? "💨 跨回合 0.14s 动模急甩快切 + 角标切局提示（配乐连贯不断）"
        : "⚡ 跨回合 0.14s 高能闪切 + 角标切局提示（配乐连贯不断）";

    const frag = document.createDocumentFragment();

    ordered.forEach((hl, idx) => {
      const isOpening = idx === 0;
      const isFinale = idx === n - 1;
      const tv = tierVisual(hl);
      const epovOn = Boolean(state.victimPovMap[hl.highlight_id]);
      const fhudOn = Boolean(state.fullHudMap[hl.highlight_id]);
      const estClipSec = estimateNodeDurationSec(hl, idx, n, dcfg);
      const pistolTxt = hl.is_pistol_round ? "(手枪局)" : "";

      let roleCls = "mid";
      let roleTxt = "⚡ 连贯推进";
      if (isOpening && n === 1) {
        roleCls = "opening";
        roleTxt = "🎬 独篇高光 (完整开场 + 拉升收尾)";
      } else if (isOpening) {
        roleCls = "opening";
        roleTxt = "🎬 开篇首段 (完整开场运镜 + 音乐起播)";
      } else if (isFinale) {
        roleCls = "finale";
        roleTxt = "🌅 终章压轴 (高空拉升凝视 + 同步淡出)";
      }

      const row = document.createElement("div");
      row.className = `sb-node-row${isOpening ? " is-opening" : ""}${isFinale ? " is-finale" : ""}`;
      row.draggable = n > 1;
      row.dataset.hid = hl.highlight_id;

      row.innerHTML = `
        <div class="sb-drag-grip" title="按住上下拖拽排序">☰</div>
        <div class="sb-rank-num">#${String(idx + 1).padStart(2, "0")}</div>
        <span class="sb-role-tag ${roleCls}">${roleTxt}</span>
        <div class="sb-node-info">
          <div class="sb-node-main">
            <span style="color:${tv.color};font-weight:900">${tv.text}</span>
            <span>第 ${String(hl.round_num).padStart(2, "0")} 回合${pistolTxt}</span>
            <span class="hl-meta-sep">|</span>
            <span class="cyan-text">${escapeHtml(hl.player_name)} [${hl.team_side}]</span>
            <span class="hl-meta-sep">|</span>
            <span>${escapeHtml(hl.weapons.join("/"))} · 爆头 ${escapeHtml(hl.hs_rate_str)}</span>
            <span class="hl-meta-sep">|</span>
            <span class="gold-text">~${estClipSec.toFixed(1)}s</span>
          </div>
          <div class="sb-node-sub">
            战术标签: ${escapeHtml(hl.badge_title)} &nbsp;·&nbsp; 战区路线: ${escapeHtml(hl.route)} &nbsp;·&nbsp; 战力分: ${Math.round(hl.score)}
          </div>
        </div>
        <div class="sb-node-actions">
          <label class="full-hud-toggle${fhudOn ? " on" : ""}" style="height:24px;padding:0 7px;font-size:10.5px" title="统一开关该节点的游戏内血量/枪械/雷达地图HUD（0额外录制耗时）">
            <input type="checkbox" class="sb-fhud-chk" ${fhudOn ? "checked" : ""} />
            <span>${fhudOn ? "🎮 血量·枪械" : "🎮 原生HUD"}</span>
          </label>
          <label class="victim-pov-toggle${epovOn ? " on" : ""}" style="height:24px;padding:0 7px;font-size:10.5px" title="该节点是否必带受害者第一视角">
            <input type="checkbox" class="sb-epov-chk" ${epovOn ? "checked" : ""} />
            <span>${epovOn ? "👁 必带受害者" : "👁 受害者"}</span>
          </label>
          <button class="btn btn-xs btn-amber-ghost act-top" title="将该节点设为 #01 视频开篇首段" ${idx === 0 ? "disabled" : ""}>★ 开篇</button>
          <button class="btn btn-xs btn-slate act-up" title="上移一位" ${idx === 0 ? "disabled" : ""}>⬆</button>
          <button class="btn btn-xs btn-slate act-down" title="下移一位" ${idx === n - 1 ? "disabled" : ""}>⬇</button>
          <button class="btn btn-xs btn-slate act-bot" title="将该节点设为最后终章压轴段" ${idx === n - 1 ? "disabled" : ""}>🏁 压轴</button>
          <button class="btn btn-xs btn-ghost act-rm" title="从本次成片列表中移除该节点" ${n <= 1 ? "disabled" : ""}>✕</button>
        </div>
      `;

      // Drag-and-drop handlers
      row.addEventListener("dragstart", (ev) => {
        state.dragSrcHid = hl.highlight_id;
        ev.dataTransfer.effectAllowed = "move";
        try {
          ev.dataTransfer.setData("text/plain", hl.highlight_id);
        } catch (_) {}
      });
      row.addEventListener("dragover", (ev) => {
        ev.preventDefault();
        ev.dataTransfer.dropEffect = "move";
        row.classList.add("drag-over");
      });
      row.addEventListener("dragleave", () => {
        row.classList.remove("drag-over");
      });
      row.addEventListener("drop", (ev) => {
        ev.preventDefault();
        row.classList.remove("drag-over");
        const srcHid = state.dragSrcHid;
        const dstHid = hl.highlight_id;
        if (!srcHid || srcHid === dstHid) return;
        const curIds = ordered.map((x) => x.highlight_id);
        const fromIdx = curIds.indexOf(srcHid);
        const toIdx = curIds.indexOf(dstHid);
        if (fromIdx < 0 || toIdx < 0) return;
        curIds.splice(fromIdx, 1);
        curIds.splice(toIdx, 0, srcHid);
        applyReorderedScopeIds(curIds);
      });
      row.addEventListener("dragend", () => {
        state.dragSrcHid = "";
        $$(".sb-node-row.drag-over").forEach((el) => el.classList.remove("drag-over"));
      });

      // Native Combat HUD inline toggle
      const sbFhudChk = row.querySelector(".sb-fhud-chk");
      sbFhudChk.addEventListener("change", () => {
        state.fullHudMap[hl.highlight_id] = sbFhudChk.checked;
        state.fullHudCustomIds.add(hl.highlight_id);
        renderHighlightCards();
        renderStoryboardTimeline();
      });

      // Victim POV inline toggle
      const sbEpovChk = row.querySelector(".sb-epov-chk");
      sbEpovChk.addEventListener("change", () => {
        state.victimPovMap[hl.highlight_id] = sbEpovChk.checked;
        state.victimPovCustomIds.add(hl.highlight_id);
        renderHighlightCards();
        renderStoryboardTimeline();
        syncBgmStartControlsUI();
      });

      // Reorder buttons
      row.querySelector(".act-top").addEventListener("click", () => {
        const curIds = ordered.map((x) => x.highlight_id).filter((id) => id !== hl.highlight_id);
        curIds.unshift(hl.highlight_id);
        applyReorderedScopeIds(curIds);
      });
      row.querySelector(".act-bot").addEventListener("click", () => {
        const curIds = ordered.map((x) => x.highlight_id).filter((id) => id !== hl.highlight_id);
        curIds.push(hl.highlight_id);
        applyReorderedScopeIds(curIds);
      });
      row.querySelector(".act-up").addEventListener("click", () => {
        if (idx <= 0) return;
        const curIds = ordered.map((x) => x.highlight_id);
        [curIds[idx - 1], curIds[idx]] = [curIds[idx], curIds[idx - 1]];
        applyReorderedScopeIds(curIds);
      });
      row.querySelector(".act-down").addEventListener("click", () => {
        if (idx >= n - 1) return;
        const curIds = ordered.map((x) => x.highlight_id);
        [curIds[idx], curIds[idx + 1]] = [curIds[idx + 1], curIds[idx]];
        applyReorderedScopeIds(curIds);
      });
      row.querySelector(".act-rm").addEventListener("click", () => {
        if (n <= 1) return;
        removeSelectedId(hl.highlight_id);
        renderHighlightCards();
        renderStoryboardTimeline();
        syncBgmStartControlsUI();
      });

      frag.appendChild(row);

      if (idx < n - 1) {
        const nextHl = ordered[idx + 1];
        const sameRound = nextHl && nextHl.round_num === hl.round_num;
        const conn = document.createElement("div");
        conn.className = "sb-cut-connector";
        conn.textContent = sameRound
          ? "⏩ 同回合内连贯推进（长间隔自动倍速快进过渡 · 配乐不断）"
          : cutText;
        frag.appendChild(conn);
      }
    });

    listBox.appendChild(frag);
  }

  function applyReorderedScopeIds(newScopedIds) {
    setOrderedSelection(newScopedIds);
    renderHighlightCards();
    renderStoryboardTimeline();
    syncBgmStartControlsUI();
  }

  async function openStoryboardModal() {
    if (!state.analysis) {
      showToast("请先导入并解析一场 CS2 比赛录像", "err");
      return;
    }
    const ordered = getValidOrderedHighlights();
    if (!ordered.length) {
      showToast("请先在左侧勾选至少 1 个高光节点", "err");
      return;
    }

    // Sync current settings into modal quick controls
    const dcfg = getCurrentDirectorConfig();
    $$("#sbInterModeGroup .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.imode === dcfg.inter_node_mode);
    });
    $("#selSbExportMode").value = $("#selExportMode").value || "merge";
    setActiveBgmMode(getActiveBgmMode());
    refreshHudCornerMiniPreviews();

    renderStoryboardTimeline();
    $("#modalStoryboard").classList.remove("hidden");
    await refreshBgmAnalysis();
  }

  async function stopAnyActivePreview() {
    if (state.previewPlaying) {
      try {
        await apiPost("/api/music/preview", {});
      } catch (_) {}
      state.previewPlaying = false;
      state.previewTrackId = "";
      updateAuditionButtonsUI();
    }
  }

  function updateAuditionButtonsUI() {
    const isLocalPlaying = state.previewPlaying && state.previewTrackId === "__local__";
    $("#btnPreviewLocalBgm").textContent = isLocalPlaying ? "⏹" : "▶";
    const sbBtn = $("#btnSbAuditionCue");
    if (sbBtn) {
      sbBtn.textContent = isLocalPlaying ? "⏹ 停止试听" : "▶ 从此起点试听";
      sbBtn.classList.toggle("btn-orange-soft", isLocalPlaying);
      sbBtn.classList.toggle("btn-cyan", !isLocalPlaying);
    }
  }

  async function executeConfirmedRenderLaunch() {
    if (!state.analysis) return;
    if (state.analysis.version_warning) {
      if (!window.confirm(`${state.analysis.version_warning}\n\n确定仍要强行尝试启动 CS2 录制吗？`)) {
        return;
      }
    }

    const ordered = getValidOrderedHighlights();
    if (!ordered.length) {
      showToast("未选择有效的高光节点", "err");
      return;
    }

    await stopAnyActivePreview();
    const settings = collectSettingsPayload();

    try {
      await apiPost("/api/render/start", {
        settings,
        selected_ids: ordered.map((h) => h.highlight_id),
        victim_pov_map: state.victimPovMap,
        full_hud_map: state.fullHudMap,
        locked_player_steamid: state.playerFilter,
      });
      $("#modalStoryboard").classList.add("hidden");
      state.busy = true;
      $("#btnStartRender").disabled = true;
      $("#btnStopRender").disabled = false;
      showToast(`已按排片顺序启动全自动录制（共 ${ordered.length} 段节点）`, "ok");
    } catch (err) {
      showToast(err.message, "err");
    }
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
      ? "👋 欢迎使用 CS2 高光自动剪辑器 v2.2.1！请先确认 Demo 存放路径"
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
        const allowed = new Set(
          state.analysis.highlights
            .filter((h) => h.player_steamid === state.playerFilter)
            .map((h) => h.highlight_id)
        );
        const kept = state.orderedSelectedIds.filter((hid) => allowed.has(hid));
        if (kept.length === 0) {
          const pHls = state.analysis.highlights.filter((h) => h.player_steamid === state.playerFilter);
          if (pHls.length > 0) {
            const best = pHls.reduce((a, b) => (a.score >= b.score ? a : b));
            kept.push(best.highlight_id);
          }
        }
        setOrderedSelection(kept);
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
            pool.forEach((h) => removeSelectedId(h.highlight_id));
          } else {
            clearSelectedIds();
          }
        } else if (mode === "all") {
          pool.forEach((h) => addSelectedId(h.highlight_id));
        } else if (mode === "3k_plus") {
          setOrderedSelection(pool.filter((h) => h.kill_count >= 3).map((h) => h.highlight_id));
        } else if (mode === "preaim") {
          setOrderedSelection(pool.filter((h) => h.is_preaim_or_entry).map((h) => h.highlight_id));
        } else if (mode === "5k") {
          setOrderedSelection(pool.filter((h) => h.kill_count >= 5).map((h) => h.highlight_id));
        } else if (mode === "top1" && pool.length) {
          const best = pool.reduce((a, b) => (a.score >= b.score ? a : b));
          setOrderedSelection([best.highlight_id]);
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

    // Batch Native Combat HUD On/Off
    const batchSetFullHud = (onVal) => {
      if (!state.analysis) return;
      const pool = getFilteredHighlights();
      const targets = state.selectedIds.size > 0
        ? pool.filter((h) => state.selectedIds.has(h.highlight_id))
        : pool;
      for (const h of targets) {
        state.fullHudMap[h.highlight_id] = onVal;
        state.fullHudCustomIds.add(h.highlight_id);
      }
      renderHighlightCards();
    };
    $("#btnBatchHudOn")?.addEventListener("click", () => batchSetFullHud(true));
    $("#btnBatchHudOff")?.addEventListener("click", () => batchSetFullHud(false));

    // Modular Camera Controls
    const onModularTweaked = () => {
      refreshStyleBlueprintUI();
      refreshVisibleCardRecipes();
    };
    ["#selIntroMode", "#selInterNodeMode", "#chkMvpShowcase", "#chkDuel3p", "#chkGlobalOverview", "#chkOutroPullback", "#selColorGrade"].forEach(
      (sel) => $(sel).addEventListener("change", onModularTweaked)
    );
    $("#chkEnemyPovDefault").addEventListener("change", () => {
      syncUnpinnedVictimPovDefaults();
      refreshStyleBlueprintUI();
    });
    $("#chkFullHudDefault")?.addEventListener("change", () => {
      syncUnpinnedFullHudDefaults();
      refreshStyleBlueprintUI();
    });
    $("#rngSlowmo").addEventListener("input", (ev) => {
      updateSlowmoLabel(ev.target.value);
      onModularTweaked();
    });

    $("#btnResetStyle").addEventListener("click", () => {
      state.victimPovCustomIds.clear();
      selectStyleTemplate(state.activeStyleId, true);
      showToast("已恢复当前风格模板的默认镜头与闪切参数", "ok");
    });

    $("#btnSearchStyleBgm").addEventListener("click", () => {
      const prof = state.styleMap[state.activeStyleId];
      if (!prof) return;
      $$(".studio-tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === "tabMusic"));
      $$(".tab-pane").forEach((p) => p.classList.toggle("active", p.id === "tabMusic"));
      $("#inpMusicQuery").value = prof.recommended_bgm_query || "phonk";
      doMusicSearch();
    });

    // Segmented Radios (BGM Mode, Tab BGM Start Mode & FPS)
    $$("#bgmModeGroup .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        setActiveBgmMode(btn.dataset.bgm);
        if (btn.dataset.bgm === "custom") refreshBgmAnalysis();
      });
    });
    $$("#sbBgmModeGroup .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        setActiveBgmMode(btn.dataset.sbbgm);
        if (btn.dataset.sbbgm === "custom") refreshBgmAnalysis();
      });
    });

    $$("#tabBgmStartModeGroup .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.bgmStartMode = btn.dataset.bstart || "auto";
        if (state.bgmStartMode === "from_zero") state.bgmStartSec = 0.0;
        else if (state.bgmStartMode === "auto" && state.bgmOverview?.available) {
          state.bgmStartSec = Number(state.bgmOverview.auto_drop_sec) || 0.0;
        }
        syncBgmStartControlsUI();
      });
    });

    $("#rngTabBgmStartSec").addEventListener("input", (ev) => {
      state.bgmStartMode = "manual";
      state.bgmStartSec = parseFloat(ev.target.value || "0");
      syncBgmStartControlsUI();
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

    const pickAndLoadLocalBgm = async () => {
      const res = await apiPost("/api/dialog/pick_bgm", {});
      if (res.path) {
        $("#inpBgmPath").value = res.path;
        setActiveBgmMode("custom");
        state.bgmStartMode = "auto";
        await refreshBgmAnalysis();
      }
    };

    $("#btnPickLocalBgm").addEventListener("click", pickAndLoadLocalBgm);
    $("#btnSbPickBgm").addEventListener("click", pickAndLoadLocalBgm);

    $("#inpBgmPath").addEventListener("change", () => {
      if ($("#inpBgmPath").value.trim()) {
        setActiveBgmMode("custom");
        refreshBgmAnalysis();
      }
    });

    const triggerLocalCueAudition = async () => {
      try {
        const bgmPath = $("#inpBgmPath").value.trim();
        const seekSec = getEffectiveBgmStartSec();
        const res = await apiPost("/api/music/preview", {
          local_path: bgmPath,
          start_sec: seekSec,
        });
        state.previewPlaying = res.playing;
        state.previewTrackId = res.track_id;
        updateAuditionButtonsUI();
        renderTracksList();
      } catch (err) {
        showToast(err.message, "err");
      }
    };

    $("#btnPreviewLocalBgm").addEventListener("click", triggerLocalCueAudition);
    $("#btnSbAuditionCue").addEventListener("click", triggerLocalCueAudition);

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

    // Storyboard Sequencer & Music Start-Cue Modal Events
    $("#btnOpenStoryboardPreview").addEventListener("click", openStoryboardModal);
    $("#btnStartRender").addEventListener("click", openStoryboardModal);

    const closeStoryboardModal = async () => {
      await stopAnyActivePreview();
      $("#modalStoryboard").classList.add("hidden");
    };
    $("#btnCloseStoryboard").addEventListener("click", closeStoryboardModal);
    $("#btnCancelStoryboard").addEventListener("click", closeStoryboardModal);

    $("#btnSaveOrderOnly").addEventListener("click", async () => {
      try {
        await stopAnyActivePreview();
        const res = await apiPost("/api/settings/save", {
          settings: collectSettingsPayload(),
          log_saved: false,
        });
        state.settings = res.settings;
        $("#modalStoryboard").classList.add("hidden");
        showToast("已保存当前节点先后顺序与全片配乐起播点", "ok");
      } catch (err) {
        showToast(err.message, "err");
      }
    });

    $("#btnConfirmStoryboardLaunch").addEventListener("click", executeConfirmedRenderLaunch);

    // Quick Transition Mode & Export Mode inside Storyboard Modal
    $$("#sbInterModeGroup .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const imode = btn.dataset.imode || "flash_cut";
        $("#selInterNodeMode").value = imode;
        refreshStyleBlueprintUI();
        refreshVisibleCardRecipes();
        renderStoryboardTimeline();
        syncBgmStartControlsUI();
      });
    });

    $("#selSbExportMode").addEventListener("change", (ev) => {
      $("#selExportMode").value = ev.target.value;
    });
    $("#selExportMode").addEventListener("change", (ev) => {
      $("#selSbExportMode").value = ev.target.value;
    });

    // Corner HUD & Fixed-Format Rank Badge Two-Way Sync (Tab 3 <-> Storyboard Modal)
    const onCornerChanged = (val) => {
      state.hudCorner = val || "bottom_right";
      refreshHudCornerMiniPreviews();
    };
    $("#selHudCorner")?.addEventListener("change", (ev) => onCornerChanged(ev.target.value));
    $("#selSbHudCorner")?.addEventListener("change", (ev) => onCornerChanged(ev.target.value));

    const onRankModeChanged = (val) => {
      state.rankMode = val || "auto";
      refreshHudCornerMiniPreviews();
    };
    $("#selRankMode")?.addEventListener("change", (ev) => onRankModeChanged(ev.target.value));
    $("#selSbRankMode")?.addEventListener("change", (ev) => onRankModeChanged(ev.target.value));

    const onRankPlatChanged = (val) => {
      state.userTouchedRankPlatform = true;
      populateRankTierOptions(val || "pw", state.rankTier);
      refreshHudCornerMiniPreviews();
    };
    $("#selRankPlatform")?.addEventListener("change", (ev) => onRankPlatChanged(ev.target.value));
    $("#selSbRankPlatform")?.addEventListener("change", (ev) => onRankPlatChanged(ev.target.value));

    const onRankPrefixChanged = (val) => {
      state.rankPrefix = val || "";
      refreshHudCornerMiniPreviews();
    };
    $("#selRankPrefix")?.addEventListener("change", (ev) => onRankPrefixChanged(ev.target.value));
    $("#selSbRankPrefix")?.addEventListener("change", (ev) => onRankPrefixChanged(ev.target.value));

    const onRankTierChanged = (val) => {
      state.rankTier = val || "C+";
      refreshHudCornerMiniPreviews();
    };
    $("#selRankTier")?.addEventListener("change", (ev) => onRankTierChanged(ev.target.value));
    $("#selSbRankTier")?.addEventListener("change", (ev) => onRankTierChanged(ev.target.value));

    // Quick Sort Presets inside Storyboard Modal
    $$("[data-sbsort]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const ordered = getValidOrderedHighlights();
        if (ordered.length < 2) return;
        const mode = btn.dataset.sbsort;
        let next = [...ordered];
        if (mode === "chrono") {
          next.sort((a, b) => a.round_num - b.round_num || a.first_kill_tick - b.first_kill_tick);
        } else if (mode === "crescendo") {
          // Build-up pacing: pre-aim / 1K-2K -> 3K-4K -> highest-scoring climax finale!
          next.sort((a, b) => a.kill_count - b.kill_count || a.score - b.score || a.round_num - b.round_num);
        } else if (mode === "best_first") {
          // Best score opens at #01, remainder ordered chronologically
          const best = next.reduce((a, b) => (a.score >= b.score ? a : b));
          const rest = next
            .filter((h) => h.highlight_id !== best.highlight_id)
            .sort((a, b) => a.round_num - b.round_num || a.first_kill_tick - b.first_kill_tick);
          next = [best, ...rest];
        } else if (mode === "reverse") {
          next.reverse();
        }
        applyReorderedScopeIds(next.map((h) => h.highlight_id));
      });
    });

    // Storyboard Music Start-Point Mode & Interactive Waveform Dragging
    $$("#sbStartCueModeGroup .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const scue = btn.dataset.scue || "auto";
        state.bgmStartMode = scue;
        if (scue === "from_zero") {
          state.bgmStartSec = 0.0;
        } else if (scue === "auto" && state.bgmOverview?.available) {
          state.bgmStartSec = Number(state.bgmOverview.auto_drop_sec) || 0.0;
        }
        syncBgmStartControlsUI();
      });
    });

    $("#rngSbStartSec").addEventListener("input", (ev) => {
      state.bgmStartMode = "manual";
      state.bgmStartSec = parseFloat(ev.target.value || "0");
      syncBgmStartControlsUI();
    });

    const wfStage = $("#sbWaveformStage");
    let wfDragging = false;
    const seekWaveformFromClientX = (clientX) => {
      if (!state.bgmOverview?.available) return;
      const rect = wfStage.getBoundingClientRect();
      if (rect.width <= 4) return;
      const songDur = Math.max(2.0, Number(state.bgmOverview.duration_sec) || 180.0);
      const frac = Math.max(0.0, Math.min(1.0, (clientX - rect.left) / rect.width));
      const chosenSec = Math.min(Math.max(0.0, songDur - 2.0), frac * songDur);
      state.bgmStartMode = "manual";
      state.bgmStartSec = Number(chosenSec.toFixed(1));
      syncBgmStartControlsUI();
    };

    wfStage.addEventListener("pointerdown", (ev) => {
      if (!state.bgmOverview?.available) return;
      wfDragging = true;
      wfStage.setPointerCapture(ev.pointerId);
      seekWaveformFromClientX(ev.clientX);
    });
    wfStage.addEventListener("pointermove", (ev) => {
      if (!wfDragging) return;
      seekWaveformFromClientX(ev.clientX);
    });
    const endWfDrag = (ev) => {
      if (!wfDragging) return;
      wfDragging = false;
      try {
        wfStage.releasePointerCapture(ev.pointerId);
      } catch (_) {}
    };
    wfStage.addEventListener("pointerup", endWfDrag);
    wfStage.addEventListener("pointercancel", endWfDrag);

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
          updateAuditionButtonsUI();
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
          setActiveBgmMode("custom");
          state.bgmStartMode = "auto";
          updateDiskUI(res.disk);
          await refreshBgmAnalysis();
          showToast("已下载至本地素材库并解析完副歌高潮起播点！", "ok");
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
      updateAuditionButtonsUI();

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
    renderDefaultWaveformPlaceholder();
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
      $("#selIntroMode").innerHTML = (boot.intro_modes || [])
        .map((m) => `<option value="${m.code}">${escapeHtml(m.label)}</option>`)
        .join("");

      $("#selInterNodeMode").innerHTML = (boot.inter_node_modes || [
        { code: "flash_cut", label: "⚡ 高能闪切衔接 (默认推荐 · 跨回合干脆分明)" },
        { code: "whip_cut", label: "💨 动模甩镜快切 (无闪白横向急甩衔接)" },
        { code: "bridge_3d", label: "🌐 3D 空间移步换境 (跨场景走廊穿梭入眼)" },
      ])
        .map((m) => `<option value="${m.code}">${escapeHtml(m.label)}</option>`)
        .join("");

      state.hudCorners = boot.hud_corners || [
        { code: "bottom_right", label: "右下角极简回合+段位角标 (推荐 · 避开右上原生击杀栏)" },
        { code: "top_right", label: "右上角极简回合+段位角标" },
        { code: "off", label: "纯净无角标画面 (关闭一切文字叠加)" },
      ];
      const cornerOptsHtml = state.hudCorners
        .map((c) => `<option value="${escapeHtml(c.code)}">${escapeHtml(c.label)}</option>`)
        .join("");
      const sbCornerShortMap = {
        bottom_right: "右下角角标 (推荐)",
        top_right: "右上角角标",
        off: "纯净无角标",
      };
      const sbCornerOptsHtml = state.hudCorners
        .map((c) => `<option value="${escapeHtml(c.code)}">${escapeHtml(sbCornerShortMap[c.code] || c.label)}</option>`)
        .join("");
      if ($("#selHudCorner")) $("#selHudCorner").innerHTML = cornerOptsHtml;
      if ($("#selSbHudCorner")) $("#selSbHudCorner").innerHTML = sbCornerOptsHtml;

      state.rankPrefixes = boot.rank_prefixes || [
        { code: "", label: "无前缀 (标准段位)" },
        { code: "精英", label: "精英 (如: 精英 C+)" },
        { code: "巅峰", label: "巅峰 (如: 巅峰 A+)" },
        { code: "大师", label: "大师 (如: 大师 B+)" },
        { code: "魔王", label: "魔王 (如: 魔王 S)" },
      ];
      const prefixOptsHtml = state.rankPrefixes
        .map((p) => `<option value="${escapeHtml(p.code)}">${escapeHtml(p.label)}</option>`)
        .join("");
      const sbPrefixOptsHtml = state.rankPrefixes
        .map((p) => `<option value="${escapeHtml(p.code)}">${escapeHtml(p.code ? `前缀: ${p.code}` : "无前缀")}</option>`)
        .join("");
      if ($("#selRankPrefix")) $("#selRankPrefix").innerHTML = prefixOptsHtml;
      if ($("#selSbRankPrefix")) $("#selSbRankPrefix").innerHTML = sbPrefixOptsHtml;

      state.rankPlatformTiers = boot.rank_platform_tiers || {};

      $("#selColorGrade").innerHTML = (boot.color_grades || [])
        .map((g) => `<option value="${g.code}">${escapeHtml(g.label)}</option>`)
        .join("");

      $("#selResMode").innerHTML = (boot.resolution_options || [])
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
      const savedInterMode =
        cfg.inter_node_mode ||
        (cfg.enable_inter_bridge === true ? "bridge_3d" : (prof.inter_node_mode || "flash_cut"));
      $("#selInterNodeMode").value = savedInterMode;

      $("#chkMvpShowcase").checked = Boolean(cfg.enable_mvp_showcase ?? prof.enable_mvp_showcase);
      $("#chkDuel3p").checked = Boolean(cfg.enable_duel_3p ?? prof.enable_duel_3p);
      $("#chkGlobalOverview").checked = Boolean(cfg.enable_global_overview ?? prof.enable_global_overview);
      $("#chkEnemyPovDefault").checked = Boolean(cfg.enable_enemy_pov ?? prof.enable_enemy_pov);
      if ($("#chkFullHudDefault")) $("#chkFullHudDefault").checked = Boolean(cfg.enable_full_hud ?? false);
      $("#chkOutroPullback").checked = Boolean(cfg.enable_outro_pullback ?? prof.enable_outro_pullback);
      $("#selColorGrade").value = cfg.color_grade_id || prof.color_grade_id;

      const slVal = parseFloat(cfg.slowmo_factor ?? prof.default_slowmo ?? 0.48);
      $("#rngSlowmo").value = String(slVal);
      updateSlowmoLabel(slVal);

      const expMode = cfg.export_mode || "both";
      $("#selExportMode").value = expMode;
      $("#selSbExportMode").value = expMode;

      $("#selResMode").value = cfg.resolution_mode || "game_stretched_1080p";
      $$("#fpsModeGroup .seg-btn").forEach((b) =>
        b.classList.toggle("active", parseInt(b.dataset.fps, 10) === (parseInt(cfg.capture_fps, 10) >= 100 ? 120 : 60))
      );

      setActiveBgmMode(cfg.bgm_mode === "custom" ? "custom" : "builtin");
      $("#inpBgmPath").value = cfg.custom_bgm_path || "";
      state.bgmStartMode = cfg.bgm_start_mode || "auto";
      state.bgmStartSec = parseFloat(cfg.bgm_start_sec ?? 0.0);

      const vol = parseFloat(cfg.bgm_volume ?? 0.8);
      $("#rngBgmVol").value = String(vol);
      $("#lblBgmVolVal").textContent = `${Math.round(vol * 100)}%`;
      $("#inpCs2Root").value = cfg.cs2_root || "";
      $("#inpOutputDir").value = cfg.output_dir || "";

      state.hudCorner = ["bottom_right", "top_right", "off"].includes(cfg.hud_corner) ? cfg.hud_corner : "bottom_right";
      state.rankMode = ["auto", "manual", "off"].includes(cfg.rank_badge_mode) ? cfg.rank_badge_mode : "auto";
      state.rankPrefix = typeof cfg.rank_prefix === "string" ? cfg.rank_prefix : "";
      populateRankTierOptions(cfg.rank_platform || "pw", cfg.rank_tier || "C+");
      refreshHudCornerMiniPreviews();

      selectStyleTemplate(state.activeStyleId, false);
      syncBgmStartControlsUI();
      if (cfg.custom_bgm_path) {
        refreshBgmAnalysis();
      }

      if (boot.status?.logs) appendLogLines(boot.status.logs);
      if (boot.analysis) applyAnalysisData(boot.analysis);

      const urlPrev = new URLSearchParams(window.location.search).get("preview");
      if (urlPrev === "storyboard") {
        await openStoryboardModal();
      } else if (urlPrev === "export") {
        document.querySelector('.studio-tab[data-tab="tabExport"]')?.click();
      } else if (!cfg.paths_confirmed) {
        openPathWizard(true);
      }
    } catch (err) {
      showToast(`初始化失败: ${err.message}`, "err");
    }

    const urlPrev = new URLSearchParams(window.location.search).get("preview");
    if (!urlPrev) {
      pollStatusLoop();
    }
  }

  document.addEventListener("DOMContentLoaded", initStudio);
})();
