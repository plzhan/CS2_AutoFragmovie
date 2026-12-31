"""
Automated HLAE + CS2 Multi-POV Batch Recorder.
- Uses in-memory Win32 process snapshot + hidden subprocess flags (ZERO flashing CMD windows!)
- Respects user's native CS2 resolution & aspect ratio from cs2_video.txt and backs up/restores user cfg files
- Locks sv_grenade_trajectory_prac_pipreview = false directly in C++ engine memory via AdvancedfxCVar every frame
- Hides CSGOHudDemoPlayback & HudPerfStatsBasics natively via mirv_panorama (zero cropping / zero black bars).
"""

import ctypes
import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from .config import (
    HLAE_DIR,
    TAKES_DIR,
    detect_cs2_video_config,
    enforce_e_drive_temp,
    hidden_subprocess_kwargs,
    is_process_running_win32,
)
from .strategy_engine import InterHighlightBridgePlan, RoundEditPlan


def is_cs2_running() -> bool:
    return is_process_running_win32("cs2.exe")


def _win32_read_hlae_ffmpeg_ini(ini_path: Path) -> Path | None:
    """
    Reads `ffmpeg.ini` via the EXACT Win32 `GetPrivateProfileStringW` API that HLAE's C++
    `AfxHookSource2.dll` invokes. Note: Windows `GetPrivateProfileStringW` forces ANSI (GBK)
    decoding on BOM-less UTF-8 `.ini` files, which mangles Chinese installation folder paths
    unless the `.ini` is written in UTF-16LE with BOM (`encoding='utf-16'`).
    """
    if not ini_path.exists():
        return None
    buf = ctypes.create_unicode_buffer(2048)
    n = ctypes.windll.kernel32.GetPrivateProfileStringW(
        "Ffmpeg",
        "Path",
        "",
        buf,
        2048,
        str(ini_path),
    )
    if n <= 0 or not buf.value.strip():
        return None
    return Path(buf.value.strip())


def ensure_hlae_ffmpeg_binding() -> Path:
    """
    Binds HLAE (`tools/hlae/ffmpeg/ffmpeg.ini`) to our bundled `imageio-ffmpeg` binary using
    UTF-16LE with BOM (`encoding='utf-16'`) and verifies via Win32 `GetPrivateProfileStringW`
    that non-ASCII / Chinese portable directories resolve with zero mojibake.
    """
    import imageio_ffmpeg

    ffmpeg_bin = Path(imageio_ffmpeg.get_ffmpeg_exe()).resolve()
    if not ffmpeg_bin.exists():
        raise FileNotFoundError(f"未找到内置 FFmpeg 编码器: {ffmpeg_bin}")

    ffmpeg_ini = HLAE_DIR / "ffmpeg" / "ffmpeg.ini"
    resolved = _win32_read_hlae_ffmpeg_ini(ffmpeg_ini)
    if resolved is not None and resolved.exists():
        try:
            if resolved.resolve() == ffmpeg_bin:
                return resolved
        except OSError:
            pass

    ffmpeg_ini.parent.mkdir(parents=True, exist_ok=True)
    # CRITICAL: Must use UTF-16LE with BOM (`utf-16`) + CRLF so Win32 GetPrivateProfileStringW
    # preserves Chinese / Unicode directory names on every Windows locale!
    ffmpeg_ini.write_text(f"[Ffmpeg]\r\nPath={ffmpeg_bin}\r\n", encoding="utf-16")

    resolved = _win32_read_hlae_ffmpeg_ini(ffmpeg_ini)
    if resolved is not None and resolved.exists():
        return resolved

    # Ultimate fallback: link/copy directly to HLAE's native wide-char relative path `ffmpeg/bin/ffmpeg.exe`
    local_ff = HLAE_DIR / "ffmpeg" / "bin" / "ffmpeg.exe"
    local_ff.parent.mkdir(parents=True, exist_ok=True)
    if not local_ff.exists():
        try:
            os.link(ffmpeg_bin, local_ff)
        except OSError:
            shutil.copy2(ffmpeg_bin, local_ff)
    try:
        ffmpeg_ini.unlink(missing_ok=True)
    except OSError:
        pass
    return local_ff


def generate_director_js(
    plans: list[RoundEditPlan],
    inter_bridges: list[InterHighlightBridgePlan] | None = None,
    capture_fps: int = 60,
    export_mode: str = "both",
    out_take_names: list[str] | None = None,
    required_take_names: set[str] | None = None,
) -> str:
    """Serialize all HlaeTakeSpecs (sorted chronologically for fast 1-pass CS2 capture regardless of edit order) into HLAE JS."""
    js_takes = []

    def _append_take(owner_sid: str, owner_name: str, t):
        js_takes.append({
            "name": t.take_name,
            "mode": t.mode,
            "ownerSteamId": owner_sid,
            "ownerName": owner_name,
            "steamId": t.steam_id,
            "playerName": t.player_name,
            "killTick": int(t.kill_tick),
            "gotoTick": int(t.goto_tick) if t.goto_tick is not None else None,
            "startTick": int(t.start_tick),
            "endTick": int(t.end_tick),
            "clearDeathmsg": bool(t.clear_deathmsg),
            "showDeathnotices": bool(getattr(t, "show_deathnotices", False)),
            "showFullHud": bool(getattr(t, "show_full_hud", False)),
            "arenaCam": t.arena_cam,
            "flythrough": t.flythrough,
            "orbitCfg": t.orbit_cfg,
            "outroCfg": t.outro_cfg,
            "mvpCfg": getattr(t, "mvp_cfg", None),
            "globalCfg": getattr(t, "global_cfg", None),
            "duelCfg": getattr(t, "duel_cfg", None),
        })

    bridges_by_to: dict[str, list[InterHighlightBridgePlan]] = {}
    for br in (inter_bridges or []):
        if required_take_names is not None and br.take.take_name not in required_take_names:
            continue
        bridges_by_to.setdefault(br.to_highlight.highlight_id, []).append(br)

    # Sort purely for CS2 demo timeline capture order so user-reordered storyboards (e.g. R13 -> R05 -> R08)
    # still glide forward chronologically in CS2 (`R05 -> R08 -> R13`) with zero backward demo reloads!
    chrono_plans = sorted(
        plans,
        key=lambda p: (
            int(p.highlight.round_num),
            int(p.highlight.kills[0]["tick"]) if p.highlight.kills else 0,
        ),
    )

    seen_take_names: set[str] = set()
    for plan in chrono_plans:
        owner_sid = plan.highlight.player_steamid
        owner_name = plan.highlight.player_name

        round_filtered = []
        for t in plan.takes:
            if required_take_names is not None and t.take_name not in required_take_names:
                continue
            round_filtered.append(t)

        # Two-Sweep Per-Round Chronological Ordering (minimizes backward demo_gototick rewinds while
        # preserving unbroken top-right killfeed accumulation across protagonist POV_c1..cN -> cam_outro!):
        #   Sweep A: pre-combat intro/bridge/MVP cameras -> protagonist POV chain -> cam_outro
        #   Sweep B: enemy POV / duel 3P / mid-global / clutch cutaways sorted strictly ascending by start_tick!
        sweep_a_intros = [br.take for br in bridges_by_to.get(plan.highlight.highlight_id, [])]
        sweep_a_hero = []
        sweep_a_outro = []
        sweep_b_cutaways = []

        for t in round_filtered:
            if t.mode in ("CAM_MVP_SHOWCASE", "CAM_TRAIL", "CAM_GLOBAL_DROP", "CAM_OTS_TRACK") or t.take_name.endswith("_global_est"):
                sweep_a_intros.append(t)
            elif t.mode == "POV" and t.steam_id == owner_sid:
                sweep_a_hero.append(t)
            elif t.mode == "CAM_OUTRO_PULLBACK":
                sweep_a_outro.append(t)
            else:
                sweep_b_cutaways.append(t)

        sweep_a_intros.sort(key=lambda x: (x.start_tick, x.end_tick))
        sweep_a_hero.sort(key=lambda x: (x.start_tick, x.end_tick))
        sweep_b_cutaways.sort(key=lambda x: (x.start_tick, x.end_tick))

        for t in (sweep_a_intros + sweep_a_hero + sweep_a_outro + sweep_b_cutaways):
            if t.take_name not in seen_take_names:
                seen_take_names.add(t.take_name)
                _append_take(owner_sid, owner_name, t)

    if out_take_names is not None:
        out_take_names.clear()
        out_take_names.extend(t["name"] for t in js_takes)

    takes_json = json.dumps(js_takes, ensure_ascii=False, indent=2)
    rec_dir_escaped = str(TAKES_DIR).replace("\\", "\\\\")

    return f""""use strict";
{{
    const ID = "auto_fragmovie_director/v2";
    const VIEW_ID = "auto_fragmovie_view/v2";

    if (globalThis[ID] !== undefined) {{
        mirv.events.clientFrameStageNotify.off(ID);
        mirv.events.cViewRenderSetupView.off(VIEW_ID);
        delete globalThis[ID];
    }}

    const RECORD_DIR = "{rec_dir_escaped}";
    const CAPTURE_FPS = {int(capture_fps)};
    const TAKES = {takes_json};

    let frameCounter = 0;
    let initialized = false;
    let takeIndex = 0;
    let phase = "BOOT";
    let seekIssuedFrame = 0;
    let cooldownFrames = 0;
    let lastSpecCmdFrame = -100;
    let specRetryStep = 0;
    let ctrlToSpecCmd = {{}};
    let lastIssuedSpecCmd = "";
    let lastIssuedForCtrl = -1;
    let specProbeCursor = 0;
    let prerollSlowedForLock = false;
    let activeCamMode = "NONE";
    let activeTake = null;
    let currentOwnerSteamId = "";

    let trail = [];
    let camState = null;

    // Direct C++ ConVar memory locks (immune to 5E/PWA demo CNETMsg_SetConVar replication!)
    let lockedZeroCvars = [];

    function log(msg) {{
        mirv.message(`[AUTO_DIRECTOR] ${{msg}}\\n`);
    }}

    function setupCvarLocks() {{
        mirv.exec("mirv_cvar_unhide_all");
        const zeroTargets = [
            "cl_demo_predict",
            "cl_spectator_predict",
            "cl_trueview_show_doa_predictions",
            "sv_grenade_trajectory_prac_pipreview",
            "sv_grenade_trajectory_prac_trailtime",
            "sv_grenade_trajectory_time_spectator",
            "cl_sim_grenade_trajectory",
            "cl_showfps",
            "cq_netgraph",
            "r_show_build_info"
        ];
        lockedZeroCvars = [];
        for (const name of zeroTargets) {{
            try {{
                const idx = AdvancedfxCVar.getIndexFromName(name);
                if (idx) {{
                    const cv = new AdvancedfxCVar(idx);
                    const t = cv.getType(); // 0 = Bool, 1..6 = Int, 7..8 = Float
                    const zeroVal = (t === 0 ? false : 0);
                    const prevVal = cv.value;
                    cv.value = zeroVal;
                    lockedZeroCvars.push({{ name: name, cv: cv, zeroVal: zeroVal }});
                    log(`Locked CVar in memory: ${{name}} (type=${{t}}, prev=${{prevVal}} -> ${{zeroVal}})`);
                }}
            }} catch (err) {{
                log(`CVar lock fallback for ${{name}}: ${{err}}`);
            }}
        }}
    }}

    // Lock cl_demo_predict=0 BEFORE playdemo signon so TrueView never zeroes out Perfect World demo POV angles!
    setupCvarLocks();

    function enforceCleanCvarsEveryFrame() {{
        for (let i = 0; i < lockedZeroCvars.length; i++) {{
            const item = lockedZeroCvars[i];
            try {{
                if (item.cv.value !== item.zeroVal) {{
                    item.cv.value = item.zeroVal;
                }}
            }} catch (_) {{}}
        }}
    }}

    function hideDemoAndPerfPanoramaPanels() {{
        mirv.exec("mirv_panorama panelStyle panelClassName=HudPerfStatsBasics opacity=0");
        mirv.exec("mirv_panorama panelStyle panelClassName=CSGOHudDemoPlayback opacity=0");
        mirv.exec("mirv_panorama panelStyle panelClassName=CSGOHudDemoController opacity=0");
        mirv.exec("mirv_panorama panelStyle panelId=HudDemoPlayback opacity=0");
        mirv.exec("mirv_panorama panelStyle panelId=HudDemoController opacity=0");
        mirv.exec("mirv_panorama panelStyle panelId=trueview_row opacity=0");
    }}

    function calcLookAngles(fx, fy, fz, tx, ty, tz) {{
        const dx = tx - fx;
        const dy = ty - fy;
        const dz = tz - fz;
        const horiz = Math.sqrt(dx * dx + dy * dy);
        if (horiz < 1e-4) return {{ pitch: 0.0, yaw: 0.0 }};
        const yaw = (Math.atan2(dy, dx) * 180.0) / Math.PI;
        const pitch = -(Math.atan2(dz, horiz) * 180.0) / Math.PI;
        return {{ pitch: pitch, yaw: yaw }};
    }}

    function lerpAngle(a, b, t) {{
        let diff = ((b - a + 540.0) % 360.0) - 180.0;
        return a + diff * t;
    }}

    function evalCatmullRom(pts, s) {{
        const n = pts.length;
        if (n === 0) return [0.0, 0.0, 0.0];
        if (n === 1) return [pts[0][0], pts[0][1], pts[0][2]];
        const clamped = Math.max(0.0, Math.min(1.0, s));
        const scaled = clamped * (n - 1);
        const idx = Math.min(n - 2, Math.floor(scaled));
        const t = scaled - idx;
        const p0 = pts[Math.max(0, idx - 1)];
        const p1 = pts[idx];
        const p2 = pts[Math.min(n - 1, idx + 1)];
        const p3 = pts[Math.min(n - 1, idx + 2)];
        const t2 = t * t;
        const t3 = t2 * t;
        const out = [0.0, 0.0, 0.0];
        for (let c = 0; c < 3; c++) {{
            out[c] = 0.5 * (
                (2.0 * p1[c]) +
                (-p0[c] + p2[c]) * t +
                (2.0 * p0[c] - 5.0 * p1[c] + 4.0 * p2[c] - p3[c]) * t2 +
                (-p0[c] + 3.0 * p1[c] - 3.0 * p2[c] + p3[c]) * t3
            );
        }}
        return out;
    }}

    function findPlayerController(steamId, fallbackName) {{
        // Strict Two-Pass Lookup:
        // Pass 1: Authoritative SteamID64 match ONLY (never let an earlier entity's fallbackName hijack the lookup!)
        const wantSid = steamId ? String(steamId).trim() : "";
        if (wantSid.length >= 10) {{
            let fallbackCtrlMatch = null;
            for (let i = 1; i <= 64; i++) {{
                const ent = mirv.getEntityFromIndex(i);
                if (null !== ent && ent.isPlayerController()) {{
                    let sid = "";
                    try {{ sid = String(ent.getSteamId()).trim(); }} catch (_) {{}}
                    if (sid === wantSid || (sid && sid.indexOf(wantSid) !== -1)) {{
                        let pname = "";
                        try {{ pname = String(ent.getSanitizedPlayerName()); }} catch (_) {{}}
                        const hasPawn = mirv.isHandleValid(ent.getPlayerPawnHandle());
                        const hit = {{ index: i, controller: ent, name: pname, steamId: sid }};
                        if (hasPawn) return hit;
                        if (!fallbackCtrlMatch) fallbackCtrlMatch = hit;
                    }}
                }}
            }}
            if (fallbackCtrlMatch) return fallbackCtrlMatch;
        }}
        // Pass 2: Exact sanitized name fallback ONLY when SteamID64 was unavailable or not found
        const wantName = fallbackName ? String(fallbackName).trim() : "";
        if (wantName.length > 0) {{
            let fallbackNameHit = null;
            for (let i = 1; i <= 64; i++) {{
                const ent = mirv.getEntityFromIndex(i);
                if (null !== ent && ent.isPlayerController()) {{
                    let pname = "";
                    try {{ pname = String(ent.getSanitizedPlayerName()).trim(); }} catch (_) {{}}
                    if (pname === wantName) {{
                        let sid = "";
                        try {{ sid = String(ent.getSteamId()).trim(); }} catch (_) {{}}
                        const hit = {{ index: i, controller: ent, name: pname, steamId: sid }};
                        if (mirv.isHandleValid(ent.getPlayerPawnHandle())) return hit;
                        if (!fallbackNameHit) fallbackNameHit = hit;
                    }}
                }}
            }}
            if (fallbackNameHit) return fallbackNameHit;
        }}
        return null;
    }}

    function hasAnyPlayers() {{
        for (let i = 1; i <= 64; i++) {{
            const ent = mirv.getEntityFromIndex(i);
            if (null !== ent && ent.isPlayerController()) {{
                let sid = "";
                try {{ sid = String(ent.getSteamId()); }} catch (_) {{}}
                if (sid && sid.length >= 15) return true;
            }}
        }}
        return false;
    }}

    function getLocalObserverState() {{
        const localCtrl = mirv.getEntityFromSplitScreenPlayer(0);
        if (null === localCtrl) return null;
        const pawnHandle = localCtrl.getPlayerPawnHandle();
        if (!mirv.isHandleValid(pawnHandle)) return null;
        const localPawn = mirv.getEntityFromIndex(mirv.getHandleEntryIndex(pawnHandle));
        if (null === localPawn) return null;
        const obsMode = localPawn.getObserverMode();
        let targetCtrlIndex = -1;
        let targetSteamId = "";
        const targetHandle = localPawn.getObserverTargetHandle();
        if (mirv.isHandleValid(targetHandle)) {{
            const targetPawn = mirv.getEntityFromIndex(mirv.getHandleEntryIndex(targetHandle));
            if (null !== targetPawn && targetPawn.isPlayerPawn()) {{
                const ctrlHandle = targetPawn.getPlayerControllerHandle();
                if (mirv.isHandleValid(ctrlHandle)) {{
                    targetCtrlIndex = mirv.getHandleEntryIndex(ctrlHandle);
                    const tCtrl = mirv.getEntityFromIndex(targetCtrlIndex);
                    if (null !== tCtrl) {{
                        try {{ targetSteamId = String(tCtrl.getSteamId()).trim(); }} catch (_) {{}}
                    }}
                }}
            }}
        }}
        return {{ obsMode: obsMode, targetCtrlIndex: targetCtrlIndex, targetSteamId: targetSteamId }};
    }}

    function ensurePovLock(take, currentTick, fastProbe) {{
        // Stop forcing victim POV 4 ticks before their death so ragdoll/deathcam doesn't jump to another player
        if (take.steamId !== take.ownerSteamId && currentTick >= take.killTick - 4) {{
            return true;
        }}
        const target = findPlayerController(take.steamId, take.playerName);
        if (!target) return false;

        const obs = getLocalObserverState();
        // Closed-Loop Learning: remember which `spec_player` command actually landed on `obs.targetCtrlIndex`!
        if (obs && obs.targetCtrlIndex > 0 && lastIssuedSpecCmd.length > 0 && lastIssuedSpecCmd !== "spec_next") {{
            ctrlToSpecCmd[obs.targetCtrlIndex] = lastIssuedSpecCmd;
            if (lastIssuedForCtrl === target.index && obs.targetCtrlIndex !== target.index && ctrlToSpecCmd[target.index] === lastIssuedSpecCmd) {{
                delete ctrlToSpecCmd[target.index];
            }}
        }}

        const isTargetMatched = Boolean(
            obs && (
                obs.targetCtrlIndex === target.index ||
                (take.steamId && obs.targetSteamId && obs.targetSteamId.indexOf(take.steamId) !== -1)
            )
        );

        if (isTargetMatched) {{
            if (obs.obsMode === 2) {{
                return true;
            }}
            if (frameCounter - lastSpecCmdFrame >= 3) {{
                const cmds = ["spec_mode 2", "spec_mode 1", "spec_mode"];
                mirv.exec(cmds[specRetryStep % cmds.length]);
                specRetryStep++;
                lastSpecCmdFrame = frameCounter;
            }}
            return false;
        }}

        const throttle = fastProbe ? 2 : 5;
        if (frameCounter - lastSpecCmdFrame < throttle) return false;

        let chosenCmd = "";
        if (ctrlToSpecCmd[target.index] !== undefined) {{
            chosenCmd = ctrlToSpecCmd[target.index];
        }} else {{
            // Build GOTV-offset-proof probe sequence: live sanitized name -> index-1 (5EGOTV slot 1 offset) -> index -> index+1 -> full 1..16 sweep -> spec_next
            const cands = [];
            const cleanLiveName = (target.name || "").replace(/["\\\\;\\r\\n]/g, "").trim();
            if (cleanLiveName.length > 0 && /^[\\x20-\\x7E]+$/.test(cleanLiveName)) {{
                cands.push(`spec_player "${{cleanLiveName}}"`);
            }}
            if (target.index > 1) cands.push(`spec_player ${{target.index - 1}}`);
            cands.push(`spec_player ${{target.index}}`);
            cands.push(`spec_player ${{target.index + 1}}`);
            for (let s = 1; s <= 16; s++) {{
                if (s !== target.index - 1 && s !== target.index && s !== target.index + 1) {{
                    cands.push(`spec_player ${{s}}`);
                }}
            }}
            cands.push("spec_next");
            chosenCmd = cands[specProbeCursor % cands.length];
            specProbeCursor++;
        }}

        lastIssuedSpecCmd = chosenCmd;
        lastIssuedForCtrl = target.index;
        lastSpecCmdFrame = frameCounter;
        mirv.exec(`${{chosenCmd}}; spec_mode 2`);
        return false;
    }}

    function ensureRoamingMode(take) {{
        if (frameCounter - lastSpecCmdFrame < 7) return;
        const obs = getLocalObserverState();
        const owner = findPlayerController(take.ownerSteamId, take.ownerName || "");
        if (!obs || (obs.obsMode === 2 && (!owner || obs.targetCtrlIndex === owner.index))) {{
            const cmds = ["spec_mode 5", "spec_mode 4", "spec_mode 3", "spec_mode"];
            mirv.exec(cmds[specRetryStep % cmds.length]);
            specRetryStep++;
            lastSpecCmdFrame = frameCounter;
        }}
    }}

    function sampleEntityEyePose(steamId, fallbackName) {{
        const target = findPlayerController(steamId, fallbackName);
        if (!target) return null;
        const pawnHandle = target.controller.getPlayerPawnHandle();
        if (!mirv.isHandleValid(pawnHandle)) return null;
        const pawn = mirv.getEntityFromIndex(mirv.getHandleEntryIndex(pawnHandle));
        if (!pawn) return null;
        try {{
            const org = pawn.getRenderEyeOrigin();
            const ang = pawn.getRenderEyeAngles();
            return {{ x: org[0], y: org[1], z: org[2], pitch: ang[0], yaw: ang[1] }};
        }} catch (_) {{
            return null;
        }}
    }}

    function updateOwnerTrail(take) {{
        const sample = sampleEntityEyePose(take.ownerSteamId, take.ownerName || "");
        if (!sample) return null;
        trail.push(sample);
        if (trail.length > 180) trail.shift();
        return sample;
    }}

    function applyDeathmsgOwner(ownerSid) {{
        if (!ownerSid || ownerSid === currentOwnerSteamId) return;
        currentOwnerSteamId = ownerSid;
        mirv.exec(`mirv_deathmsg localPlayer x${{ownerSid}}`);
        mirv.exec("mirv_deathmsg filter clear");
        mirv.exec(`mirv_deathmsg filter add attackerMatch=x${{ownerSid}} attackerIsLocal=1 lifetime=180 lastRule=1`);
        mirv.exec(`mirv_deathmsg filter add attackerMatch=!x${{ownerSid}} block=1`);
    }}

    function smoothstep5(t) {{
        const c = Math.max(0.0, Math.min(1.0, t));
        return c * c * c * (c * (c * 6.0 - 15.0) + 10.0);
    }}

    function eval120VerticalArcOrbit(px, py, pz, pyaw, ppitch, oc, u) {{
        const orbDir = (oc.orbit_dir === -1) ? -1.0 : 1.0;
        const radii = (oc.radii && oc.radii.length >= 2) ? oc.radii : [118.0, 118.0, 118.0, 118.0, 118.0];
        const arcMode = oc.arc_mode || "high_to_low";

        // Continuous overlapping 3D spiral-arc (no stiff stop-and-push corner!):
        // Azimuth sweeps 120 deg from +/-60 deg front-quarter -> +/-180 deg directly behind subject;
        // Vertical Z traces either a High-to-Low downward diving arc (+54u -> 0u) or Low-to-High rising arc (-28u -> 0u)!
        const wOrb = Math.max(0.0, Math.min(1.0, u / 0.90));
        const sOrb = smoothstep5(wOrb);

        const wPush = Math.max(0.0, Math.min(1.0, (u - 0.38) / 0.62));
        const sPush = smoothstep5(wPush);

        const rScaled = sOrb * (radii.length - 1);
        const rIdx = Math.min(radii.length - 2, Math.floor(rScaled));
        const rFrac = rScaled - rIdx;
        const baseR = radii[rIdx] * (1.0 - rFrac) + radii[rIdx + 1] * rFrac;
        const activeR = baseR * (1.0 - sPush) + 15.0 * sPush;

        const yawRad = (pyaw * Math.PI) / 180.0;
        const startOff = Math.PI / 3.0;         // 60 deg front-side hero angle
        const sweepSpan = (2.0 * Math.PI) / 3.0; // 120 deg sweep -> 180 deg behind
        const phi = yawRad + orbDir * (startOff + sweepSpan * sOrb);

        let zArc = 0.0;
        if (arcMode === "low_to_high") {{
            // Start lower (-28u waist/rifle level) -> sweep upward arc into eye level!
            zArc = -28.0 * Math.pow(1.0 - u, 1.55) + 2.0 * Math.sin(Math.PI * sPush) * (1.0 - sPush);
        }} else {{
            // Start higher (+54u elevated crane) -> sweep downward concave arc over crown into eye level!
            zArc = 54.0 * Math.pow(1.0 - u, 1.65) + 2.5 * (1.0 - sPush);
        }}

        const cx = px + activeR * Math.cos(phi);
        const cy = py + activeR * Math.sin(phi);
        const cz = pz + zArc;

        // Gaze smoothly swings from protagonist's chest/head out along protagonist's exact crosshair sightline!
        const fwdBlend = Math.pow(sOrb, 2.4) * (0.28 + 0.72 * sPush);
        const fwdDist = 320.0 * fwdBlend;
        const pitchRad = (-ppitch * Math.PI) / 180.0;
        const lookX = px + Math.cos(yawRad) * Math.cos(pitchRad) * fwdDist;
        const lookY = py + Math.sin(yawRad) * Math.cos(pitchRad) * fwdDist;
        const lookZ = (pz - 10.0 * (1.0 - fwdBlend)) + Math.sin(pitchRad) * fwdDist;

        const look = calcLookAngles(cx, cy, cz, lookX, lookY, lookZ);
        const lockW = Math.pow(sPush, 1.6);
        const rX = look.pitch * (1.0 - lockW) + ppitch * lockW;
        const rY = lerpAngle(look.yaw, pyaw, lockW);
        const rZ = -orbDir * 2.6 * Math.sin(Math.PI * sOrb) * (1.0 - sPush);
        const fov = 82.0 + 8.0 * sPush;

        return {{ x: cx, y: cy, z: cz, rX: rX, rY: rY, rZ: rZ, fov: fov }};
    }}

    function advanceSmoothProgress(state, stTick, etTick) {{
        const span = Math.max(16, etTick - stTick);
        const rawU = Math.max(0.0, Math.min(1.0, (mirv.getDemoTick() - stTick) / span));
        const duFrame = 64.0 / (Math.max(30, CAPTURE_FPS) * span);
        if (state.uCont === undefined) {{
            state.uCont = rawU;
        }} else {{
            const nextCont = state.uCont + duFrame;
            // Keep monotonic sub-tick fluidity while clamping tightly to rawU and locking to 1.0 at etTick!
            state.uCont = Math.max(state.uCont, Math.min(1.0, nextCont * 0.86 + rawU * 0.14));
            if (rawU >= 0.985) state.uCont = Math.max(state.uCont, rawU);
        }}
        const endLock = Math.pow(rawU, 5.0);
        return Math.max(0.0, Math.min(1.0, state.uCont * (1.0 - endLock) + rawU * endLock));
    }}

    mirv.events.cViewRenderSetupView.on(VIEW_ID, (e) => {{
        if (activeCamMode === "NONE" || !activeTake) return;
        if (phase !== "PREROLL" && phase !== "RECORDING") return;

        if (activeCamMode === "CAM_MVP_SHOWCASE") {{
            // Play-of-the-Match Low-Angle Upward Hero Showcase ('仰视慢镜特写 + 后侧立体信息空间'):
            // Knee-to-hip elevation (`eye_z - 31u`), front-three-quarter heroic dolly-arc, -14.2 deg yaw shift
            // placing protagonist at ~34% left foreground while opening right-rear 60% background for 3D MVP plaque!
            const cur = updateOwnerTrail(activeTake);
            if (!cur) return;
            const mc = activeTake.mvpCfg || {{}};
            const stTick = (mc.mvp_start_tick !== undefined) ? mc.mvp_start_tick : activeTake.startTick;
            const etTick = (mc.mvp_end_tick !== undefined) ? mc.mvp_end_tick : activeTake.endTick;
            const side = (mc.mvp_side === -1) ? -1.0 : 1.0;
            const r0 = mc.start_radius || 78.0;
            const r1 = mc.end_radius || 64.0;
            const a0 = mc.start_angle_deg || 35.0;
            const a1 = mc.end_angle_deg || 50.0;
            const zOff = (mc.z_offset_from_eye !== undefined) ? mc.z_offset_from_eye : -31.0;
            const lookZOff = (mc.look_z_offset_from_eye !== undefined) ? mc.look_z_offset_from_eye : -7.0;
            const frameShift = (mc.framing_yaw_shift_deg !== undefined) ? mc.framing_yaw_shift_deg : -14.2;

            if (camState === null) {{
                camState = {{
                    px: cur.x, py: cur.y, pz: cur.z,
                    pyaw: cur.yaw, ppitch: cur.pitch,
                    uCont: undefined,
                    cx: cur.x, cy: cur.y, cz: cur.z + zOff,
                    cpitch: -16.0, cyaw: cur.yaw,
                    initedCam: false
                }};
            }} else {{
                camState.px += (cur.x - camState.px) * 0.22;
                camState.py += (cur.y - camState.py) * 0.22;
                camState.pz += (cur.z - camState.pz) * 0.22;
                camState.pyaw = lerpAngle(camState.pyaw, cur.yaw, 0.16);
            }}

            const u = advanceSmoothProgress(camState, stTick, etTick);
            const s = smoothstep5(u);
            const rad = r0 + (r1 - r0) * s;
            const angDeg = a0 + (a1 - a0) * s;
            const phi = ((camState.pyaw + side * angDeg) * Math.PI) / 180.0;

            const desX = camState.px + rad * Math.cos(phi);
            const desY = camState.py + rad * Math.sin(phi);
            const desZ = camState.pz + zOff + 4.0 * s;

            const lookHero = calcLookAngles(desX, desY, desZ, camState.px, camState.py, camState.pz + lookZOff);
            const desPitch = Math.min(-10.5, lookHero.pitch - 2.5);
            const desYaw = lookHero.yaw + frameShift;
            const desFov = 73.0 - 3.5 * s;

            if (!camState.initedCam) {{
                camState.cx = desX; camState.cy = desY; camState.cz = desZ;
                camState.cpitch = desPitch; camState.cyaw = desYaw;
                camState.initedCam = true;
            }} else {{
                const alpha = 0.20;
                camState.cx += (desX - camState.cx) * alpha;
                camState.cy += (desY - camState.cy) * alpha;
                camState.cz += (desZ - camState.cz) * alpha;
                camState.cpitch += (desPitch - camState.cpitch) * alpha;
                camState.cyaw = lerpAngle(camState.cyaw, desYaw, alpha);
            }}

            return {{
                x: camState.cx, y: camState.cy, z: camState.cz,
                rX: camState.cpitch, rY: camState.cyaw, rZ: -1.4 * side, fov: desFov
            }};
        }}

        if (activeCamMode === "CAM_DUEL_3P") {{
            // Third-Person Dual-Framing Gunfight Camera: tracks BOTH live Protagonist & Opponent in real time!
            const hero = sampleEntityEyePose(activeTake.ownerSteamId, "");
            if (!hero) return;
            const enemy = sampleEntityEyePose(activeTake.steamId, activeTake.playerName);
            const dc = activeTake.duelCfg || {{}};
            const shoulderSign = (dc.shoulder_sign === -1) ? -1.0 : 1.0;
            const dBack = dc.d_back || 76.0;
            const dSide = dc.d_side || 38.0;
            const liftZ = (dc.lift_z !== undefined) ? dc.lift_z : 22.0;
            const baseFov = dc.fov || 80.0;
            const tickNow = mirv.getDemoTick();
            const killT = activeTake.killTick || tickNow;

            if (camState === null) {{
                const yawR = (hero.yaw * Math.PI) / 180.0;
                camState = {{
                    hx: hero.x, hy: hero.y, hz: hero.z, hyaw: hero.yaw,
                    ex: enemy ? enemy.x : (hero.x + 420.0 * Math.cos(yawR)),
                    ey: enemy ? enemy.y : (hero.y + 420.0 * Math.sin(yawR)),
                    ez: enemy ? enemy.z : hero.z,
                    cx: hero.x, cy: hero.y, cz: hero.z + liftZ,
                    cpitch: 0.0, cyaw: hero.yaw,
                    initedCam: false
                }};
            }} else {{
                camState.hx += (hero.x - camState.hx) * 0.34;
                camState.hy += (hero.y - camState.hy) * 0.34;
                camState.hz += (hero.z - camState.hz) * 0.34;
                camState.hyaw = lerpAngle(camState.hyaw, hero.yaw, 0.30);
                if (enemy && tickNow <= killT + 2) {{
                    camState.ex += (enemy.x - camState.ex) * 0.36;
                    camState.ey += (enemy.y - camState.ey) * 0.36;
                    camState.ez += (enemy.z - camState.ez) * 0.36;
                }}
            }}

            let dx = camState.ex - camState.hx;
            let dy = camState.ey - camState.hy;
            let distXY = Math.sqrt(dx * dx + dy * dy);
            let ux = 1.0, uy = 0.0;
            if (distXY > 25.0) {{
                ux = dx / distXY;
                uy = dy / distXY;
            }} else {{
                const hr = (camState.hyaw * Math.PI) / 180.0;
                ux = Math.cos(hr);
                uy = Math.sin(hr);
            }}
            const rx = uy;
            const ry = -ux;

            const postKillSec = Math.max(0.0, (tickNow - killT) / 64.0);
            const pushIn = Math.min(1.0, postKillSec / 0.85);
            const curBack = dBack * (1.0 - 0.12 * pushIn);
            const desX = camState.hx - ux * curBack + shoulderSign * rx * dSide;
            const desY = camState.hy - uy * curBack + shoulderSign * ry * dSide;
            const desZ = camState.hz + liftZ;

            // Track ragdoll drop subtly after killTick while keeping both hero & opponent framed
            const enemyDropZ = Math.min(30.0, postKillSec * 42.0);
            const lookX = 0.25 * camState.hx + 0.75 * camState.ex;
            const lookY = 0.25 * camState.hy + 0.75 * camState.ey;
            const lookZ = 0.28 * (camState.hz - 12.0) + 0.72 * (camState.ez - 14.0 - enemyDropZ);
            const look = calcLookAngles(desX, desY, desZ, lookX, lookY, lookZ);

            if (!camState.initedCam) {{
                camState.cx = desX; camState.cy = desY; camState.cz = desZ;
                camState.cpitch = look.pitch; camState.cyaw = look.yaw;
                camState.initedCam = true;
            }} else {{
                const alpha = 0.26;
                camState.cx += (desX - camState.cx) * alpha;
                camState.cy += (desY - camState.cy) * alpha;
                camState.cz += (desZ - camState.cz) * alpha;
                camState.cpitch += (look.pitch - camState.cpitch) * alpha;
                camState.cyaw = lerpAngle(camState.cyaw, look.yaw, alpha);
            }}

            return {{
                x: camState.cx, y: camState.cy, z: camState.cz,
                rX: camState.cpitch, rY: camState.cyaw, rZ: -1.1 * shoulderSign, fov: baseFov - 2.5 * pushIn
            }};
        }}

        if (activeCamMode === "CAM_GLOBAL_DROP" || activeCamMode === "CAM_GLOBAL_OVERVIEW") {{
            // Ceiling-Safe Spidercam Battlefield Overview & Quintic Drop-In to 1st-Person POV!
            const cur = updateOwnerTrail(activeTake);
            const gc = activeTake.globalCfg || {{}};
            const p0 = gc.start_pos || (cur ? [cur.x - 160.0, cur.y - 160.0, cur.z + 150.0] : [0, 0, 200]);
            const p1 = gc.pan_pos || p0;
            const fLook = gc.focus_look || (cur ? [cur.x, cur.y, cur.z - 14.0] : [0, 0, 0]);
            const baseFov = gc.fov || 88.0;

            if (activeCamMode === "CAM_GLOBAL_OVERVIEW") {{
                const stTick = (gc.overview_start_tick !== undefined) ? gc.overview_start_tick : activeTake.startTick;
                const etTick = (gc.overview_end_tick !== undefined) ? gc.overview_end_tick : activeTake.endTick;
                if (camState === null) {{
                    camState = {{ uCont: undefined, cx: p0[0], cy: p0[1], cz: p0[2], cpitch: 25.0, cyaw: 0.0, initedCam: false }};
                }}
                const u = advanceSmoothProgress(camState, stTick, etTick);
                const s = smoothstep5(u);
                let desX = p0[0] + (p1[0] - p0[0]) * s;
                let desY = p0[1] + (p1[1] - p0[1]) * s;
                let desZ = p0[2] + (p1[2] - p0[2]) * s;
                if (cur && gc.is_open_sky === false) {{
                    // In indoor hallways with pillars, tether ceiling-safe camera gently behind live player so subject stays in sight!
                    const yr = (cur.yaw * Math.PI) / 180.0;
                    const inX = cur.x - 88.0 * Math.cos(yr);
                    const inY = cur.y - 88.0 * Math.sin(yr);
                    const inZ = cur.z + 30.0;
                    desX = 0.42 * desX + 0.58 * inX;
                    desY = 0.42 * desY + 0.58 * inY;
                    desZ = 0.42 * desZ + 0.58 * inZ;
                }}
                const lx = cur ? (0.55 * fLook[0] + 0.45 * cur.x) : fLook[0];
                const ly = cur ? (0.55 * fLook[1] + 0.45 * cur.y) : fLook[1];
                const lz = cur ? (0.55 * fLook[2] + 0.45 * (cur.z - 12.0)) : fLook[2];
                const look = calcLookAngles(desX, desY, desZ, lx, ly, lz);
                if (!camState.initedCam) {{
                    camState.cx = desX; camState.cy = desY; camState.cz = desZ;
                    camState.cpitch = look.pitch; camState.cyaw = look.yaw;
                    camState.initedCam = true;
                }} else {{
                    camState.cx += (desX - camState.cx) * 0.22;
                    camState.cy += (desY - camState.cy) * 0.22;
                    camState.cz += (desZ - camState.cz) * 0.22;
                    camState.cpitch += (look.pitch - camState.cpitch) * 0.22;
                    camState.cyaw = lerpAngle(camState.cyaw, look.yaw, 0.22);
                }}
                return {{
                    x: camState.cx, y: camState.cy, z: camState.cz,
                    rX: camState.cpitch, rY: camState.cyaw, rZ: 1.2 * Math.sin(Math.PI * s), fov: baseFov - 3.0 * s
                }};
            }} else {{
                if (!cur) return;
                const stTick = (gc.drop_start_tick !== undefined) ? gc.drop_start_tick : activeTake.startTick;
                const etTick = (gc.drop_end_tick !== undefined) ? gc.drop_end_tick : activeTake.endTick;
                if (camState === null) {{
                    camState = {{
                        px: cur.x, py: cur.y, pz: cur.z, pyaw: cur.yaw, ppitch: cur.pitch,
                        uCont: undefined, cx: p0[0], cy: p0[1], cz: p0[2], cpitch: 25.0, cyaw: cur.yaw, initedCam: false
                    }};
                }} else {{
                    const pTight = (camState.uCont !== undefined && camState.uCont > 0.68) ? 0.68 : 0.28;
                    camState.px += (cur.x - camState.px) * pTight;
                    camState.py += (cur.y - camState.py) * pTight;
                    camState.pz += (cur.z - camState.pz) * pTight;
                    camState.pyaw = lerpAngle(camState.pyaw, cur.yaw, pTight);
                    camState.ppitch += (cur.pitch - camState.ppitch) * pTight;
                }}
                const u = advanceSmoothProgress(camState, stTick, etTick);
                const uPan = Math.min(1.0, u / 0.45);
                const sPan = smoothstep5(uPan);
                const overX = p0[0] + (p1[0] - p0[0]) * sPan;
                const overY = p0[1] + (p1[1] - p0[1]) * sPan;
                const overZ = p0[2] + (p1[2] - p0[2]) * sPan;

                const uDive = Math.max(0.0, Math.min(1.0, (u - 0.30) / 0.70));
                const sDive = smoothstep5(uDive);
                const yawR = (camState.pyaw * Math.PI) / 180.0;
                const endX = camState.px - 15.0 * Math.cos(yawR);
                const endY = camState.py - 15.0 * Math.sin(yawR);
                const endZ = camState.pz + 2.0 * (1.0 - sDive);

                const desX = overX * (1.0 - sDive) + endX * sDive;
                const desY = overY * (1.0 - sDive) + endY * sDive;
                // Parabolic swoop: holds lofty Spidercam height during survey, then dives fast & flares into eye level!
                const zCurve = Math.pow(sDive, 1.35);
                const desZ = overZ * (1.0 - zCurve) + endZ * zCurve;

                const overLook = calcLookAngles(desX, desY, desZ, 0.55 * fLook[0] + 0.45 * camState.px, 0.55 * fLook[1] + 0.45 * camState.py, 0.55 * fLook[2] + 0.45 * (camState.pz - 10.0));
                const lockW = Math.pow(sDive, 1.85);
                const desPitch = overLook.pitch * (1.0 - lockW) + camState.ppitch * lockW;
                const desYaw = lerpAngle(overLook.yaw, camState.pyaw, lockW);
                const desFov = baseFov * (1.0 - sDive) + 90.0 * sDive;

                if (!camState.initedCam) {{
                    camState.cx = desX; camState.cy = desY; camState.cz = desZ;
                    camState.cpitch = desPitch; camState.cyaw = desYaw;
                    camState.initedCam = true;
                }} else {{
                    const alpha = 0.26 + 0.70 * Math.pow(u, 2.3);
                    camState.cx += (desX - camState.cx) * alpha;
                    camState.cy += (desY - camState.cy) * alpha;
                    camState.cz += (desZ - camState.cz) * alpha;
                    camState.cpitch += (desPitch - camState.cpitch) * alpha;
                    camState.cyaw = lerpAngle(camState.cyaw, desYaw, alpha);
                }}
                return {{
                    x: camState.cx, y: camState.cy, z: camState.cz,
                    rX: camState.cpitch, rY: camState.cyaw, rZ: 2.0 * Math.sin(Math.PI * sDive) * (1.0 - sDive), fov: desFov
                }};
            }}
        }}

        if (activeCamMode === "CAM_OTS_TRACK") {{
            // Over-The-Shoulder Tactical Stealth Follow -> Zero-Lag 1st-Person Entry!
            const cur = updateOwnerTrail(activeTake);
            if (!cur) return;
            const oc = activeTake.orbitCfg || {{}};
            const stTick = (oc.ots_start_tick !== undefined) ? oc.ots_start_tick : activeTake.startTick;
            const etTick = (oc.ots_end_tick !== undefined) ? oc.ots_end_tick : activeTake.endTick;
            const shDir = (oc.shoulder_dir === -1) ? -1.0 : 1.0;

            if (camState === null) {{
                camState = {{
                    px: cur.x, py: cur.y, pz: cur.z, pyaw: cur.yaw, ppitch: cur.pitch,
                    uCont: undefined, cx: cur.x, cy: cur.y, cz: cur.z, cpitch: cur.pitch, cyaw: cur.yaw, initedCam: false
                }};
            }} else {{
                const pTight = (camState.uCont !== undefined && camState.uCont > 0.70) ? 0.66 : 0.30;
                camState.px += (cur.x - camState.px) * pTight;
                camState.py += (cur.y - camState.py) * pTight;
                camState.pz += (cur.z - camState.pz) * pTight;
                camState.pyaw = lerpAngle(camState.pyaw, cur.yaw, pTight);
                camState.ppitch += (cur.pitch - camState.ppitch) * pTight;
            }}

            const u = advanceSmoothProgress(camState, stTick, etTick);
            const sPush = smoothstep5(Math.max(0.0, Math.min(1.0, (u - 0.32) / 0.68)));
            const dBack = 54.0 * (1.0 - sPush) + 14.0 * sPush;
            const dSide = shDir * 24.0 * (1.0 - sPush);
            const dZ = 7.0 * (1.0 - sPush);

            const yawR = (camState.pyaw * Math.PI) / 180.0;
            const fx = Math.cos(yawR), fy = Math.sin(yawR);
            const rx = fy, ry = -fx;

            const desX = camState.px - fx * dBack + rx * dSide;
            const desY = camState.py - fy * dBack + ry * dSide;
            const desZ = camState.pz + dZ + 1.2 * Math.sin(u * Math.PI * 3.0) * (1.0 - sPush);

            const pitchR = (-camState.ppitch * Math.PI) / 180.0;
            const lookDist = 260.0;
            const lx = camState.px + fx * Math.cos(pitchR) * lookDist;
            const ly = camState.py + fy * Math.cos(pitchR) * lookDist;
            const lz = camState.pz + Math.sin(pitchR) * lookDist;
            const look = calcLookAngles(desX, desY, desZ, lx, ly, lz);

            const lockW = Math.pow(sPush, 1.5);
            const desPitch = look.pitch * (1.0 - lockW) + camState.ppitch * lockW;
            const desYaw = lerpAngle(look.yaw, camState.pyaw, lockW);
            const desFov = 78.0 + 12.0 * sPush;

            if (!camState.initedCam) {{
                camState.cx = desX; camState.cy = desY; camState.cz = desZ;
                camState.cpitch = desPitch; camState.cyaw = desYaw;
                camState.initedCam = true;
            }} else {{
                const alpha = 0.28 + 0.68 * Math.pow(u, 2.2);
                camState.cx += (desX - camState.cx) * alpha;
                camState.cy += (desY - camState.cy) * alpha;
                camState.cz += (desZ - camState.cz) * alpha;
                camState.cpitch += (desPitch - camState.cpitch) * alpha;
                camState.cyaw = lerpAngle(camState.cyaw, desYaw, alpha);
            }}
            return {{
                x: camState.cx, y: camState.cy, z: camState.cz,
                rX: camState.cpitch, rY: camState.cyaw, rZ: 0.9 * shDir * Math.sin(u * Math.PI * 2.0) * (1.0 - sPush), fov: desFov
            }};
        }}

        if (activeCamMode === "CAM_TRAIL") {{
            const cur = updateOwnerTrail(activeTake);
            if (!cur) return;

            const oc = activeTake.orbitCfg || {{}};
            const stTick = (oc.orbit_start_tick !== undefined) ? oc.orbit_start_tick : activeTake.startTick;
            const etTick = (oc.orbit_end_tick !== undefined) ? oc.orbit_end_tick : activeTake.endTick;

            if (camState === null) {{
                camState = {{
                    px: cur.x, py: cur.y, pz: cur.z,
                    pyaw: cur.yaw, ppitch: cur.pitch,
                    uCont: undefined,
                    cx: cur.x, cy: cur.y, cz: cur.z,
                    cpitch: cur.pitch, cyaw: cur.yaw,
                    initedCam: false
                }};
            }} else {{
                const endTight = (camState.uCont !== undefined && camState.uCont > 0.72) ? 0.65 : 0.28;
                camState.px += (cur.x - camState.px) * endTight;
                camState.py += (cur.y - camState.py) * endTight;
                camState.pz += (cur.z - camState.pz) * endTight;
                camState.pyaw = lerpAngle(camState.pyaw, cur.yaw, endTight);
                camState.ppitch += (cur.pitch - camState.ppitch) * endTight;
            }}

            const u = advanceSmoothProgress(camState, stTick, etTick);
            const pose = eval120VerticalArcOrbit(
                camState.px, camState.py, camState.pz, camState.pyaw, camState.ppitch, oc, u
            );

            if (!camState.initedCam) {{
                camState.cx = pose.x; camState.cy = pose.y; camState.cz = pose.z;
                camState.cpitch = pose.rX; camState.cyaw = pose.rY;
                camState.initedCam = true;
            }} else {{
                // Ramp smoothing alpha to ~0.95 near u=1.0 so terminal frame lands at ZERO lag on 1st-person pose!
                const alpha = 0.26 + 0.70 * Math.pow(u, 2.2);
                camState.cx += (pose.x - camState.cx) * alpha;
                camState.cy += (pose.y - camState.cy) * alpha;
                camState.cz += (pose.z - camState.cz) * alpha;
                camState.cpitch += (pose.rX - camState.cpitch) * alpha;
                camState.cyaw = lerpAngle(camState.cyaw, pose.rY, alpha);
            }}

            return {{
                x: camState.cx, y: camState.cy, z: camState.cz,
                rX: camState.cpitch, rY: camState.cyaw, rZ: pose.rZ, fov: pose.fov
            }};
        }}

        if (activeCamMode === "CAM_BRIDGE_ORBIT" && activeTake.flythrough) {{
            // Unified Single-Take: Demo is ALREADY in target round pre-time (target player alive & moving!),
            // flying along collision-free corridor spline and blending C2-continuously onto live 120-deg vertical-arc orbit!
            const cur = updateOwnerTrail(activeTake);
            const fly = activeTake.flythrough;
            const basePts = fly.waypoints || [];
            if (basePts.length < 2) return;

            const oc = activeTake.orbitCfg || {{}};
            const stTick = (oc.bridge_start_tick !== undefined) ? oc.bridge_start_tick : activeTake.startTick;
            const etTick = (oc.bridge_end_tick !== undefined) ? oc.bridge_end_tick : activeTake.endTick;
            const flyRatio = oc.fly_ratio || 0.48;

            if (camState === null) {{
                const fallbackPt = basePts[basePts.length - 1];
                camState = {{
                    px: cur ? cur.x : fallbackPt[0],
                    py: cur ? cur.y : fallbackPt[1],
                    pz: cur ? cur.z : fallbackPt[2],
                    pyaw: cur ? cur.yaw : 0.0,
                    ppitch: cur ? cur.pitch : 0.0,
                    uCont: undefined,
                    cx: basePts[0][0], cy: basePts[0][1], cz: basePts[0][2],
                    cpitch: (fly.start_angles && fly.start_angles[0]) || 0.0,
                    cyaw: (fly.start_angles && fly.start_angles[1]) || 0.0,
                    initedCam: false
                }};
            }} else if (cur) {{
                const pAlpha = (camState.uCont !== undefined && camState.uCont > 0.78) ? 0.65 : 0.30;
                camState.px += (cur.x - camState.px) * pAlpha;
                camState.py += (cur.y - camState.py) * pAlpha;
                camState.pz += (cur.z - camState.pz) * pAlpha;
                camState.pyaw = lerpAngle(camState.pyaw, cur.yaw, pAlpha);
                camState.ppitch += (cur.pitch - camState.ppitch) * pAlpha;
            }}

            const uTotal = advanceSmoothProgress(camState, stTick, etTick);

            // Live 120-deg orbit entry pose around the live moving player!
            const orbStartU = Math.max(0.18, flyRatio - 0.14);
            const flyEndU = Math.min(0.82, flyRatio + 0.08);
            const uFly = Math.max(0.0, Math.min(1.0, uTotal / flyEndU));
            const uOrb = Math.max(0.0, Math.min(1.0, (uTotal - orbStartU) / Math.max(0.15, 1.0 - orbStartU)));

            const orbEntryPose = eval120VerticalArcOrbit(
                camState.px, camState.py, camState.pz, camState.pyaw, camState.ppitch, oc, 0.0
            );
            const orbCurPose = eval120VerticalArcOrbit(
                camState.px, camState.py, camState.pz, camState.pyaw, camState.ppitch, oc, uOrb
            );

            // Dynamically bend final 2 corridor waypoints onto the live moving player's 120-deg orbit entry point!
            const pts = basePts.map(p => [p[0], p[1], p[2]]);
            const nP = pts.length;
            pts[nP - 1] = [orbEntryPose.x, orbEntryPose.y, orbEntryPose.z];
            if (nP >= 3) {{
                pts[nP - 2] = [
                    0.50 * pts[nP - 2][0] + 0.50 * (0.5 * pts[nP - 3][0] + 0.5 * orbEntryPose.x),
                    0.50 * pts[nP - 2][1] + 0.50 * (0.5 * pts[nP - 3][1] + 0.5 * orbEntryPose.y),
                    0.50 * pts[nP - 2][2] + 0.50 * (0.5 * pts[nP - 3][2] + 0.5 * orbEntryPose.z),
                ];
            }}

            const sFly = smoothstep5(uFly);
            const flyPos = evalCatmullRom(pts, sFly);
            const pBack = evalCatmullRom(pts, Math.max(0.0, sFly - 0.045));
            const pAhead = evalCatmullRom(pts, Math.min(1.0, sFly + 0.08));
            const tang = calcLookAngles(flyPos[0], flyPos[1], flyPos[2], pAhead[0], pAhead[1], pAhead[2]);

            let flyPitch = tang.pitch;
            let flyYaw = tang.yaw;
            if (fly.start_angles && fly.start_angles.length === 2) {{
                const w0 = Math.pow(1.0 - uFly, 3.0);
                flyPitch = flyPitch + (fly.start_angles[0] - flyPitch) * w0;
                flyYaw = lerpAngle(flyYaw, fly.start_angles[1], w0);
            }}

            // As corridor flight approaches target player (uFly > 0.36), smoothly lock gaze onto the LIVE moving player!
            if (uFly > 0.36) {{
                const wSubj = smoothstep5((uFly - 0.36) / 0.60);
                const lookSubj = calcLookAngles(
                    flyPos[0], flyPos[1], flyPos[2],
                    camState.px, camState.py, camState.pz - 10.0
                );
                flyPitch = flyPitch * (1.0 - wSubj) + lookSubj.pitch * wSubj;
                flyYaw = lerpAngle(flyYaw, lookSubj.yaw, wSubj);
            }}

            const prevTang = calcLookAngles(pBack[0], pBack[1], pBack[2], flyPos[0], flyPos[1], flyPos[2]);
            const yawTurn = ((tang.yaw - prevTang.yaw + 540.0) % 360.0) - 180.0;
            const flyRoll = Math.max(-8.0, Math.min(8.0, -yawTurn * 0.22)) * Math.sin(Math.PI * uFly);
            const flyFov = 84.0 + 10.0 * Math.sin(Math.PI * uFly);

            // C2-smooth quintic blend across [orbStartU .. flyEndU] from corridor flight straight onto 120-deg vertical-arc orbit!
            const blendW = smoothstep5((uTotal - orbStartU) / Math.max(0.08, flyEndU - orbStartU));
            const desX = flyPos[0] * (1.0 - blendW) + orbCurPose.x * blendW;
            const desY = flyPos[1] * (1.0 - blendW) + orbCurPose.y * blendW;
            const desZ = flyPos[2] * (1.0 - blendW) + orbCurPose.z * blendW;
            const desPitch = flyPitch * (1.0 - blendW) + orbCurPose.rX * blendW;
            const desYaw = lerpAngle(flyYaw, orbCurPose.rY, blendW);
            const desRoll = flyRoll * (1.0 - blendW) + orbCurPose.rZ * blendW;
            const desFov = flyFov * (1.0 - blendW) + orbCurPose.fov * blendW;

            if (!camState.initedCam) {{
                camState.cx = desX; camState.cy = desY; camState.cz = desZ;
                camState.cpitch = desPitch; camState.cyaw = desYaw;
                camState.initedCam = true;
            }} else {{
                const alpha = 0.30 + 0.66 * Math.pow(uTotal, 2.4);
                camState.cx += (desX - camState.cx) * alpha;
                camState.cy += (desY - camState.cy) * alpha;
                camState.cz += (desZ - camState.cz) * alpha;
                camState.cpitch += (desPitch - camState.cpitch) * alpha;
                camState.cyaw = lerpAngle(camState.cyaw, desYaw, alpha);
            }}

            return {{
                x: camState.cx, y: camState.cy, z: camState.cz,
                rX: camState.cpitch, rY: camState.cyaw, rZ: desRoll, fov: desFov
            }};
        }}

        if (activeCamMode === "CAM_OUTRO_PULLBACK") {{
            // Finale Aerial Crane Pullback: pulls camera far back & high up into open space while keeping gaze locked on target!
            const cur = updateOwnerTrail(activeTake);
            const ocfg = activeTake.outroCfg || {{}};
            const stTick = (ocfg.pull_start_tick !== undefined) ? ocfg.pull_start_tick : activeTake.startTick;
            const etTick = (ocfg.pull_end_tick !== undefined) ? ocfg.pull_end_tick : activeTake.endTick;
            const pullYaw = (ocfg.pull_yaw !== undefined) ? ocfg.pull_yaw : 0.0;
            const pullDist = ocfg.pull_dist || 235.0;
            const pullHeight = ocfg.pull_height || 152.0;

            if (camState === null) {{
                if (!cur) return;
                camState = {{
                    px: cur.x, py: cur.y, pz: cur.z,
                    pyaw: cur.yaw, ppitch: cur.pitch,
                    uCont: undefined,
                    cx: cur.x, cy: cur.y, cz: cur.z + 10.0,
                    cpitch: cur.pitch, cyaw: cur.yaw,
                    initedCam: false
                }};
            }} else if (cur) {{
                camState.px += (cur.x - camState.px) * 0.20;
                camState.py += (cur.y - camState.py) * 0.20;
                camState.pz += (cur.z - camState.pz) * 0.20;
            }}

            const u = advanceSmoothProgress(camState, stTick, etTick);
            const sDecel = 1.0 - Math.pow(1.0 - u, 2.25);

            const distR = 26.0 + (pullDist - 26.0) * sDecel;
            const liftZ = 10.0 + (pullHeight - 10.0) * Math.pow(u, 1.18);
            const startBackYaw = ((camState.pyaw + 360.0) % 360.0) - 180.0;
            const azDeg = lerpAngle(startBackYaw, pullYaw, Math.pow(sDecel, 0.85));
            const azRad = (azDeg * Math.PI) / 180.0;

            const desX = camState.px + distR * Math.cos(azRad);
            const desY = camState.py + distR * Math.sin(azRad);
            const desZ = camState.pz + liftZ;

            // Gaze stays locked squarely on the target protagonist below as camera cranes high and far away!
            const look = calcLookAngles(desX, desY, desZ, camState.px, camState.py, camState.pz - 14.0);
            const desFov = 86.0 - 6.0 * sDecel;

            if (!camState.initedCam) {{
                camState.cx = desX; camState.cy = desY; camState.cz = desZ;
                camState.cpitch = look.pitch; camState.cyaw = look.yaw;
                camState.initedCam = true;
            }} else {{
                const alpha = 0.22;
                camState.cx += (desX - camState.cx) * alpha;
                camState.cy += (desY - camState.cy) * alpha;
                camState.cz += (desZ - camState.cz) * alpha;
                camState.cpitch += (look.pitch - camState.cpitch) * alpha;
                camState.cyaw = lerpAngle(camState.cyaw, look.yaw, alpha);
            }}

            return {{
                x: camState.cx, y: camState.cy, z: camState.cz,
                rX: camState.cpitch, rY: camState.cyaw, rZ: 1.2 * sDecel, fov: desFov
            }};
        }}

        if (activeCamMode === "CAM_ARENA" && activeTake.arenaCam) {{
            const ac = activeTake.arenaCam;
            const tick = mirv.getDemoTick();
            const span = Math.max(1, activeTake.endTick - activeTake.startTick);
            const t = Math.max(0.0, Math.min(1.0, (tick - activeTake.startTick) / span));
            const s = t * t * (3.0 - 2.0 * t);
            const cx = ac.start[0] + (ac.end[0] - ac.start[0]) * s;
            const cy = ac.start[1] + (ac.end[1] - ac.start[1]) * s;
            const cz = ac.start[2] + (ac.end[2] - ac.start[2]) * s;
            const look = calcLookAngles(cx, cy, cz, ac.look[0], ac.look[1], ac.look[2]);
            return {{
                x: cx, y: cy, z: cz,
                rX: look.pitch, rY: look.yaw, rZ: 1.5, fov: ac.fov || 82.0
            }};
        }}

        if (activeCamMode === "CAM_FLYTHROUGH" && activeTake.flythrough) {{
            const fly = activeTake.flythrough;
            const pts = fly.waypoints || [];
            if (pts.length < 2) return;
            const tick = mirv.getDemoTick();
            const span = Math.max(1, activeTake.endTick - activeTake.startTick);
            const u = Math.max(0.0, Math.min(1.0, (tick - activeTake.startTick) / span));
            // Quintic ease-in-out S-curve for silky takeoff, fast corridor glide, and soft arrival
            const s = u * u * u * (u * (u * 6.0 - 15.0) + 10.0);

            const pos = evalCatmullRom(pts, s);
            const sBack = Math.max(0.0, s - 0.045);
            const sAhead = Math.min(1.0, s + 0.085);
            const pBack = evalCatmullRom(pts, sBack);
            const pAhead = (s < 0.94) ? evalCatmullRom(pts, sAhead) : evalCatmullRom(pts, 1.0);
            const lookFrom = (s < 0.94) ? pos : evalCatmullRom(pts, 0.91);
            const tang = calcLookAngles(lookFrom[0], lookFrom[1], lookFrom[2], pAhead[0], pAhead[1], pAhead[2]);

            let pitch = tang.pitch;
            let yaw = tang.yaw;

            // Smoothly blend takeoff view angle (Scene A) and arrival view angle (Scene B)
            if (fly.start_angles && fly.start_angles.length === 2) {{
                const w0 = Math.pow(1.0 - u, 3.2);
                pitch = pitch + (fly.start_angles[0] - pitch) * w0;
                yaw = lerpAngle(yaw, fly.start_angles[1], w0);
            }}
            if (fly.end_angles && fly.end_angles.length === 2) {{
                const w1 = Math.pow(u, 3.2);
                pitch = pitch + (fly.end_angles[0] - pitch) * w1;
                yaw = lerpAngle(yaw, fly.end_angles[1], w1);
            }}

            // Subtle FPV drone corner-banking roll + dynamic speed FOV breathing
            const prevTang = calcLookAngles(pBack[0], pBack[1], pBack[2], pos[0], pos[1], pos[2]);
            let yawTurn = ((tang.yaw - prevTang.yaw + 540.0) % 360.0) - 180.0;
            const bankEnvelope = Math.sin(Math.PI * u);
            const roll = Math.max(-8.5, Math.min(8.5, -yawTurn * 0.24)) * bankEnvelope;
            const fov = 82.0 + 13.0 * bankEnvelope;

            return {{
                x: pos[0], y: pos[1], z: pos[2],
                rX: pitch, rY: yaw, rZ: roll, fov: fov
            }};
        }}
    }});

    function initOnce() {{
        log(`Initializing HLAE capture pipeline (${{TAKES.length}} takes @ ${{CAPTURE_FPS}} FPS)...`);
        setupCvarLocks();
        enforceCleanCvarsEveryFrame();

        mirv.exec("sv_cheats 1");
        mirv.exec("cl_demo_predict 0");
        mirv.exec("cl_spectator_predict 0");
        mirv.exec("cl_trueview_show_doa_predictions 0");
        mirv.exec("mirv_endofmatch 0");
        mirv.exec("cl_drawhud 1");
        mirv.exec("cl_draw_only_deathnotices 1");
        mirv.exec("spec_show_xray 0");
        mirv.exec("sv_grenade_trajectory_prac_pipreview 0");
        mirv.exec("sv_grenade_trajectory_prac_trailtime 0");
        mirv.exec("sv_grenade_trajectory_time_spectator 0");
        mirv.exec("cl_sim_grenade_trajectory 0");
        mirv.exec("r_show_build_info 0");
        mirv.exec("cl_showfps 0");
        mirv.exec("cq_netgraph 0");
        mirv.exec("snd_mute_losefocus 0");
        mirv.exec("volume 0.9");
        mirv.exec("snd_voipvolume 0");
        mirv.exec("voice_modenable 0");
        mirv.exec("snd_menumusic_volume 0");
        mirv.exec("snd_roundstart_volume 0");
        mirv.exec("snd_roundaction_volume 0");
        mirv.exec("snd_roundend_volume 0");
        mirv.exec("snd_mvp_volume 0");
        mirv.exec("snd_tensecondwarning_volume 0");

        hideDemoAndPerfPanoramaPanels();

        mirv.exec(`mirv_streams record name "${{RECORD_DIR}}"`);
        mirv.exec(`mirv_streams settings add ffmpeg AutoHQ "-c:v libx264 -pix_fmt yuv420p -preset ultrafast -tune zerolatency -threads 4 -crf 14 {{QUOTE}}{{AFX_OUTPUT_FILE}}{{QUOTE}}"`);
        mirv.exec(`mirv_streams settings edit AutoHQ path "{{RECORD_PATH}}\\\\{{TAKE}}\\\\video.mp4"`);
        mirv.exec("mirv_streams record startMovieWav 1");
        mirv.exec(`mirv_streams record startMovieWavPath "{{RECORD_PATH}}\\\\{{TAKE}}\\\\audio.wav"`);
        mirv.exec("mirv_streams record campath enabled 0");
        mirv.exec("mirv_streams record cam enabled 0");
        mirv.exec(`mirv_streams record fps ${{CAPTURE_FPS}}`);
        mirv.exec("mirv_streams record screen enabled 1");
        mirv.exec("mirv_streams record screen settings AutoHQ");
    }}

    mirv.events.clientFrameStageNotify.on(ID, (e) => {{
        // Enforce grenade PiP & FPS cvar zeroing BEFORE render on every single frame!
        if (initialized && e.isBefore && e.curStage === 5) {{
            enforceCleanCvarsEveryFrame();
            return;
        }}
        if (e.isBefore || e.curStage !== 5) return;

        if (initialized) {{
            enforceCleanCvarsEveryFrame();
        }}
        frameCounter++;

        if (phase === "QUIT") {{
            cooldownFrames++;
            if (cooldownFrames === 18) {{
                log("ALL_TAKES_COMPLETE! Quitting CS2...");
                mirv.exec("quit");
            }}
            return;
        }}

        if (!mirv.isPlayingDemo()) {{
            if (frameCounter === 900) {{
                log("Issuing playdemo auto_stage failsafe...");
                mirv.exec("playdemo auto_stage");
            }}
            return;
        }}

        const tick = mirv.getDemoTick();
        if (tick < 30) return;

        if (!initialized) {{
            if (!hasAnyPlayers()) return;
            initialized = true;
            initOnce();
            phase = "SETUP_TAKE";
        }}

        if (takeIndex >= TAKES.length) {{
            phase = "QUIT";
            cooldownFrames = 0;
            return;
        }}

        const take = TAKES[takeIndex];
        activeTake = take;

        if (phase === "SETUP_TAKE") {{
            log(`PROGRESS [${{takeIndex + 1}}/${{TAKES.length}}] ${{take.name}} (mode=${{take.mode}})`);
            trail = [];
            camState = null;
            specProbeCursor = 0;
            lastIssuedSpecCmd = "";
            lastIssuedForCtrl = -1;
            prerollSlowedForLock = false;
            applyDeathmsgOwner(take.ownerSteamId);
            hideDemoAndPerfPanoramaPanels();
            enforceCleanCvarsEveryFrame();

            if (take.mode === "POV") {{
                activeCamMode = "NONE";
                if (take.showFullHud) {{
                    // Unified In-Game Player Combat HUD: HP/Armor + Weapon/Ammo/Utility + Top-Left Radar/Map + Round Timer,
                    // while hiding GOTV 5v5 spectator team sidebars & spectator keybind clutter!
                    mirv.exec("cl_drawhud 1; cl_draw_only_deathnotices 0; cl_drawhud_force_radar 0; spec_hide_players 1; cl_spec_show_bindings 0; cl_spec_stats 0; spec_show_xray 0");
                }} else {{
                    mirv.exec("cl_drawhud 1; cl_draw_only_deathnotices 1; cl_drawhud_force_radar 0; spec_show_xray 0");
                }}
            }} else {{
                activeCamMode = take.mode;
                if (take.showDeathnotices) {{
                    mirv.exec("cl_drawhud 1; cl_draw_only_deathnotices 1; cl_drawhud_force_radar 0");
                }} else {{
                    mirv.exec("cl_drawhud 0; cl_drawhud_force_radar 0");
                }}
            }}

            if (take.clearDeathmsg) {{
                mirv.exec("mirv_deathmsg clear");
            }}

            mirv.exec(`mirv_streams record take "${{take.name}}"`);

            const gapAhead = take.startTick - tick;
            // Smart Forward Glide: if next take is 36..4200 ticks ahead on the current timeline,
            // fast-forward directly instead of triggering an expensive backward keyframe `demo_gototick` reload!
            if (gapAhead >= 36 && gapAhead <= 4200) {{
                if (gapAhead > 54) {{
                    const ffSpeed = (gapAhead > 640) ? 7 : 5;
                    mirv.exec(`demo_timescale ${{ffSpeed}}`);
                    if (mirv.isDemoPaused()) mirv.exec("demo_resume");
                    phase = "FASTFORWARD";
                }} else {{
                    mirv.exec("demo_timescale 1");
                    if (mirv.isDemoPaused()) mirv.exec("demo_resume");
                    phase = "PREROLL";
                }}
            }} else {{
                const seekTarget = (take.gotoTick !== null) ? take.gotoTick : Math.max(32, take.startTick - 68);
                take._effectiveGoto = seekTarget;
                mirv.exec("demo_timescale 1");
                mirv.exec(`demo_gototick ${{seekTarget}}`);
                if (mirv.isDemoPaused()) mirv.exec("demo_resume");
                seekIssuedFrame = frameCounter;
                phase = "SEEKING";
            }}
            return;
        }}

        if (phase === "SEEKING") {{
            if (mirv.isDemoPaused()) mirv.exec("demo_resume");
            const targetGoto = (take._effectiveGoto !== undefined) ? take._effectiveGoto : (take.gotoTick || 32);
            if (frameCounter - seekIssuedFrame > 10 && tick >= targetGoto - 32 && tick < take.startTick - 8) {{
                trail = [];
                camState = null;
                hideDemoAndPerfPanoramaPanels();
                enforceCleanCvarsEveryFrame();
                if (take.clearDeathmsg) mirv.exec("mirv_deathmsg clear");
                if (take.startTick - tick > 52) {{
                    mirv.exec("demo_timescale 4");
                    phase = "FASTFORWARD";
                }} else {{
                    mirv.exec("demo_timescale 1");
                    phase = "PREROLL";
                }}
                return;
            }}
            if (frameCounter - seekIssuedFrame > 420) {{
                mirv.exec(`demo_gototick ${{targetGoto}}`);
                seekIssuedFrame = frameCounter;
            }}
            return;
        }}

        if (phase === "FASTFORWARD") {{
            if (take.mode === "POV") ensurePovLock(take, tick, true);
            else ensureRoamingMode(take);
            if (tick >= take.startTick - 44) {{
                mirv.exec("demo_timescale 1");
                phase = "PREROLL";
            }}
            return;
        }}

        if (phase === "PREROLL") {{
            let povLocked = true;
            if (take.mode === "POV") {{
                povLocked = ensurePovLock(take, tick, true);
                if (!povLocked && tick >= take.startTick - 10 && tick < take.startTick + 10) {{
                    if (!prerollSlowedForLock) {{
                        mirv.exec("demo_timescale 0.2");
                        prerollSlowedForLock = true;
                    }}
                }} else if (prerollSlowedForLock) {{
                    mirv.exec("demo_timescale 1");
                    prerollSlowedForLock = false;
                }}
            }} else {{
                ensureRoamingMode(take);
            }}

            if (tick >= take.startTick && (povLocked || tick >= take.startTick + 10)) {{
                if (prerollSlowedForLock) {{
                    mirv.exec("demo_timescale 1");
                    prerollSlowedForLock = false;
                }}
                enforceCleanCvarsEveryFrame();
                const obsNow = getLocalObserverState();
                const lockTag = (take.mode === "POV" && obsNow) ? ` [obsCtrl=${{obsNow.targetCtrlIndex}} obsSid=${{obsNow.targetSteamId}}]` : "";
                log(`>>> RECORD START: ${{take.name}} at tick=${{tick}}${{lockTag}} <<<`);
                mirv.exec("mirv_streams record start");
                phase = "RECORDING";
            }}
            return;
        }}

        if (phase === "RECORDING") {{
            if (take.mode === "POV") ensurePovLock(take, tick, false);
            else ensureRoamingMode(take);

            if (tick >= take.endTick) {{
                log(`<<< RECORD END: ${{take.name}} at tick=${{tick}} >>>`);
                mirv.exec("mirv_streams record end");
                cooldownFrames = 0;
                phase = "COOLDOWN";
            }}
            return;
        }}

        if (phase === "COOLDOWN") {{
            cooldownFrames++;
            if (cooldownFrames >= 8) {{
                takeIndex++;
                phase = "SETUP_TAKE";
            }}
            return;
        }}
    }});

    globalThis[ID] = true;
    log("AutoFragmovie Director v2 armed.");
}}
"""


def _patch_cs2_video_txt_for_fullscreen(video_txt: Path, width: int, height: int, aspect_mode: int):
    """
    Temporarily configures cs2_video.txt for CS2 native Exclusive Fullscreen (setting.fullscreen=1)
    so 4:3 (e.g. 1280x960) switches display output and stretches edge-to-edge across the entire monitor
    just like real gameplay, with focus-loss minimization disabled during capture!
    (Original file bytes are restored byte-for-byte in `finally:` right after CS2 exits.)
    """
    if not video_txt or not video_txt.exists():
        return
    txt = video_txt.read_text(encoding="utf-8", errors="ignore")
    overrides = {
        "setting.defaultres": str(width),
        "setting.defaultresheight": str(height),
        "setting.aspectratiomode": str(aspect_mode),
        "setting.fullscreen": "1",
        "setting.coop_fullscreen": "0",
        "setting.nowindowborder": "1",
        "setting.fullscreen_min_on_focus_loss": "0",
        "setting.mat_vsync": "0",
    }
    import re
    for key, val in overrides.items():
        pat = rf'("{re.escape(key)}"\s+)"[^"]*"'
        if re.search(pat, txt):
            txt = re.sub(pat, rf'\g<1>"{val}"', txt)
        else:
            # Insert before final closing brace
            rbrace = txt.rfind("}")
            if rbrace != -1:
                txt = txt[:rbrace] + f'\t"{key}"\t\t"{val}"\n' + txt[rbrace:]
    video_txt.write_text(txt, encoding="utf-8")


def run_hlae_batch_capture(
    dem_path: Path,
    cs2_root: Path,
    plans: list[RoundEditPlan],
    inter_bridges: list[InterHighlightBridgePlan] | None = None,
    capture_fps: int = 60,
    resolution_mode: str = "game_stretched_1080p",
    export_mode: str = "both",
    required_take_names: set[str] | None = None,
    source_archive_path: Path | None = None,
    log_cb: Callable[[str], None] | None = None,
    progress_cb: Callable[[float, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, int]:
    """
    Executes HLAE + CS2 batch capture at the user's native CS2 resolution (or selected mode),
    backing up and restoring user CS2 cfg files afterwards and spawning ZERO visible CMD windows.
    """
    enforce_e_drive_temp()
    hlae_exe = HLAE_DIR / "HLAE.exe"
    hook_dll = HLAE_DIR / "x64" / "AfxHookSource2.dll"
    snippets_dir = HLAE_DIR / "resources" / "AfxHookSource2" / "snippets"
    cs2_exe = cs2_root / "game" / "bin" / "win64" / "cs2.exe"

    if not hlae_exe.exists() or not hook_dll.exists():
        raise FileNotFoundError(
            f"未找到便携版 HLAE 组件: {hlae_exe}\n请下载 HLAE 便携包并解压至项目的 tools/hlae/ 目录。"
        )
    if not cs2_exe.exists():
        raise FileNotFoundError(
            f"未找到 CS2 客户端可执行文件: {cs2_exe}\n请点击主界面上方「⚙ 路径设置」指定正确的 Counter-Strike Global Offensive 根目录。"
        )
    if is_cs2_running():
        raise RuntimeError("检测到 CS2 当前正在运行！请先关闭正在运行的 CS2 游戏客户端后再启动自动录制。")

    # Automatically bind HLAE's ffmpeg.ini (in UTF-16LE BOM for Chinese path compatibility!)
    ensure_hlae_ffmpeg_binding()

    if TAKES_DIR.exists():
        shutil.rmtree(TAKES_DIR, ignore_errors=True)
    TAKES_DIR.mkdir(parents=True, exist_ok=True)
    snippets_dir.mkdir(parents=True, exist_ok=True)

    # Detect user's native CS2 resolution & back up their cfg files before launching CS2!
    vid_cfg = detect_cs2_video_config()
    cfg_backups: list[tuple[Path, bytes]] = []
    for fp in vid_cfg.get("cfg_files", []):
        if fp.exists():
            try:
                cfg_backups.append((fp, fp.read_bytes()))
            except OSError:
                pass

    if resolution_mode == "force_1080p":
        cap_w, cap_h, cap_aspect = 1920, 1080, 1
    else:
        cap_w = (vid_cfg["width"] // 2) * 2
        cap_h = (vid_cfg["height"] // 2) * 2
        cap_aspect = int(vid_cfg.get("aspect_mode", 0))

    if vid_cfg.get("video_txt"):
        _patch_cs2_video_txt_for_fullscreen(vid_cfg["video_txt"], cap_w, cap_h, cap_aspect)

    if log_cb:
        log_cb(
            f"采用原生独占全屏拉伸模式录制: {cap_w}×{cap_h} ({vid_cfg['aspect_label']} 硬件满屏拉伸，"
            f"{capture_fps}FPS 实时流畅管线，结束后自动还原游戏配置)"
        )

    expected_take_names: list[str] = []
    director_js = generate_director_js(
        plans,
        inter_bridges=inter_bridges,
        capture_fps=capture_fps,
        export_mode=export_mode,
        out_take_names=expected_take_names,
        required_take_names=required_take_names,
    )
    director_js_path = snippets_dir / "auto_director.js"
    director_js_path.write_text(director_js, encoding="utf-8")

    csgo_dir = cs2_root / "game" / "csgo"
    staged_dem = csgo_dir / "auto_stage.dem"
    staged_cfg = csgo_dir / "cfg" / "auto_stage.cfg"
    console_log = csgo_dir / "console.log"

    total_takes = len(expected_take_names) or director_js.count('"mode":')
    exact_start_ticks: dict[str, int] = {}
    afx_errors: list[str] = []

    try:
        if not dem_path.exists():
            if source_archive_path is not None and source_archive_path.exists():
                from .demo_analyzer import extract_to_dem

                if log_cb:
                    log_cb(f"检测到解压缓存 {dem_path.name} 已不在缓存目录，正在从源录像包 {source_archive_path.name} 自动重新提取 .dem 供 CS2 加载...")
                dem_path = extract_to_dem(source_archive_path, log_cb=log_cb)
            else:
                raise FileNotFoundError(
                    f"找不到待挂载至 CS2 的解压录像文件 ({dem_path})，请重新在顶部导入一次该 Demo 文件后再启动录制。"
                )

        for f in (staged_dem, staged_cfg, console_log):
            if f.exists():
                try:
                    f.unlink()
                except OSError:
                    pass

        try:
            os.link(dem_path, staged_dem)
            if log_cb:
                log_cb("已通过同盘 NTFS 硬链接极速挂载 Demo（零额外空间占用）。")
        except OSError:
            shutil.copy2(dem_path, staged_dem)
            if log_cb:
                log_cb("已将 Demo 挂载至 CS2 回放目录。")

        staged_cfg.write_text(
            'sv_cheats 1\ncl_demo_predict 0\ncl_spectator_predict 0\ncl_trueview_show_doa_predictions 0\n'
            'con_enable 1\nsnd_mute_losefocus 0\nengine_no_focus_sleep 0\n'
            'mirv_endofmatch 0\nmirv_script_load "auto_director.js"\nplaydemo auto_stage\n',
            encoding="utf-8",
        )

        # Pass -fullscreen -w -h WITHOUT -afxDisableSteamStorage so CS2 enters true GPU-stretched Fullscreen!
        cmd_line = (
            f"-steam -insecure +sv_lan 1 -console -condebug "
            f"-novid -fullscreen -w {cap_w} -h {cap_h} +exec auto_stage"
        )
        args = [
            str(hlae_exe),
            "-customLoader",
            "-noGui",
            "-autoStart",
            "-hookDllPath",
            str(hook_dll),
            "-programPath",
            str(cs2_exe),
            "-cmdLine",
            cmd_line,
        ]

        if log_cb:
            log_cb(f"正在通过 HLAE 启动 CS2 引擎录制（共 {total_takes} 段多视角镜头 @ {cap_w}×{cap_h} {capture_fps}FPS）...")
        proc = subprocess.Popen(args, cwd=str(HLAE_DIR), **hidden_subprocess_kwargs())

        start_ts = time.time()
        cs2_seen = False
        log_pos = 0
        done_takes = 0
        timeout_sec = max(360, total_takes * 45)

        while True:
            if cancel_event and cancel_event.is_set():
                if log_cb:
                    log_cb("收到用户取消指令，正在安全终止 CS2 录制进程...")
                subprocess.run(["taskkill", "/F", "/IM", "cs2.exe"], capture_output=True, **hidden_subprocess_kwargs())
                raise InterruptedError("用户已取消录制任务。")

            elapsed = time.time() - start_ts
            running = is_cs2_running()
            if running and not cs2_seen:
                cs2_seen = True
                if log_cb:
                    log_cb("CS2 渲染引擎已启动，正在加载地图与时间轴...")

            if console_log.exists():
                try:
                    raw_bytes = console_log.read_bytes()
                    if len(raw_bytes) > log_pos:
                        chunk = raw_bytes[log_pos:].decode("utf-8", errors="replace")
                        log_pos = len(raw_bytes)
                        for line in chunk.splitlines():
                            low_l = line.lower()
                            if "incompatible" in low_l or "older version" in low_l or "newer version" in low_l or "demo protocol" in low_l:
                                subprocess.run(["taskkill", "/F", "/IM", "cs2.exe"], capture_output=True, **hidden_subprocess_kwargs())
                                raise RuntimeError(
                                    f"CS2 拒绝播放该旧版录像 ({line.strip()})。\n"
                                    f"原因：该 Demo 录制于旧版 CS2 协议，需在 Steam库 -> 右键 Counter-Strike 2 -> 属性 -> 测试版 中切换对应旧版本分支，或使用当前新版本录制的 Demo。"
                                )
                            if "afxerror:" in low_l or "error: could not create" in low_l:
                                err_clean = line.strip()
                                afx_errors.append(err_clean)
                                if log_cb:
                                    log_cb(f"[HLAE 底层错误] {err_clean}")
                            if "[AUTO_DIRECTOR]" in line:
                                msg = line.split("[AUTO_DIRECTOR]", 1)[1].strip()
                                if log_cb:
                                    log_cb(f"[HLAE] {msg}")
                                if ">>> RECORD START:" in msg:
                                    parts = msg.replace("<<<", "").split()
                                    tname = parts[3]
                                    for p in parts:
                                        if p.startswith("tick="):
                                            exact_start_ticks[tname] = int(p.split("=")[1])
                                elif "<<< RECORD END:" in msg:
                                    done_takes += 1
                                    if progress_cb:
                                        frac = min(1.0, done_takes / max(1, total_takes))
                                        progress_cb(frac, f"已录制机位 {done_takes}/{total_takes}")
                except RuntimeError:
                    raise
                except OSError:
                    pass

            if cs2_seen and not running:
                if log_cb:
                    log_cb("CS2 多视角素材录制完毕并已自动退出。")
                break

            if not cs2_seen and elapsed > 50 and proc.poll() is not None:
                raise RuntimeError("HLAE 启动后未能拉起 CS2，请确认 Steam 客户端已登录并在后台运行。")

            if elapsed > timeout_sec:
                subprocess.run(["taskkill", "/F", "/IM", "cs2.exe"], capture_output=True, **hidden_subprocess_kwargs())
                raise TimeoutError(f"CS2 录制超时（>{timeout_sec}s），已自动保护退出。")

            time.sleep(0.35)

        # Verify all expected takes actually wrote non-empty video.mp4 files before entering Stage 2
        missing_takes = [
            tname for tname in expected_take_names
            if not (TAKES_DIR / tname / "video.mp4").exists() or (TAKES_DIR / tname / "video.mp4").stat().st_size < 256
        ]
        if missing_takes:
            afx_hint = ("\nHLAE 底层报错: " + " | ".join(afx_errors[:3])) if afx_errors else ""
            preview_missing = ", ".join(missing_takes[:4]) + (f" 等共 {len(missing_takes)} 段" if len(missing_takes) > 4 else "")
            raise RuntimeError(
                f"HLAE 录制结束后缺失机位视频文件 ({preview_missing})。\n"
                f"录制存放目录: {TAKES_DIR}{afx_hint}"
            )

        return exact_start_ticks

    finally:
        for f in (staged_dem, staged_cfg, console_log):
            if f.exists():
                try:
                    f.unlink()
                except OSError:
                    pass
        # Restore user's original CS2 video & user convars byte-for-byte!
        for fp, raw_data in cfg_backups:
            try:
                fp.write_bytes(raw_data)
            except OSError:
                pass
