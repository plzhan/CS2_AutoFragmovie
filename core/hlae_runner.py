"""
Automated HLAE + CS2 Multi-POV Batch Recorder.
- Uses in-memory Win32 process snapshot + hidden subprocess flags (ZERO flashing CMD windows!)
- Respects user's native CS2 resolution & aspect ratio from cs2_video.txt and backs up/restores user cfg files
- Locks sv_grenade_trajectory_prac_pipreview = false directly in C++ engine memory via AdvancedfxCVar every frame
- Hides CSGOHudDemoPlayback & HudPerfStatsBasics natively via mirv_panorama (zero cropping / zero black bars).
"""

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


def generate_director_js(
    plans: list[RoundEditPlan],
    inter_bridges: list[InterHighlightBridgePlan] | None = None,
    capture_fps: int = 60,
) -> str:
    """Serialize all HlaeTakeSpecs (per-round + inter-multikill '移步换境' bridges) into an autonomous HLAE JS state machine."""
    js_takes = []

    def _append_take(owner_sid: str, t):
        js_takes.append({
            "name": t.take_name,
            "mode": t.mode,
            "ownerSteamId": owner_sid,
            "steamId": t.steam_id,
            "playerName": t.player_name,
            "killTick": int(t.kill_tick),
            "gotoTick": int(t.goto_tick) if t.goto_tick is not None else None,
            "startTick": int(t.start_tick),
            "endTick": int(t.end_tick),
            "clearDeathmsg": bool(t.clear_deathmsg),
            "arenaCam": t.arena_cam,
            "flythrough": t.flythrough,
            "orbitCfg": t.orbit_cfg,
        })

    bridge_map = {}
    for br in (inter_bridges or []):
        bridge_map[br.to_highlight.highlight_id] = br

    for idx, plan in enumerate(plans):
        if idx > 0 and plan.highlight.highlight_id in bridge_map:
            br = bridge_map[plan.highlight.highlight_id]
            _append_take(plan.highlight.player_steamid, br.take)
        owner_sid = plan.highlight.player_steamid
        for t in plan.takes:
            _append_take(owner_sid, t)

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
        for (let i = 1; i <= 64; i++) {{
            const ent = mirv.getEntityFromIndex(i);
            if (null !== ent && ent.isPlayerController()) {{
                let sid = "";
                let pname = "";
                try {{ sid = String(ent.getSteamId()); }} catch (_) {{}}
                try {{ pname = String(ent.getSanitizedPlayerName()); }} catch (_) {{}}
                if ((steamId && sid.indexOf(steamId) !== -1) || (fallbackName && pname === fallbackName)) {{
                    return {{ index: i, controller: ent, name: pname, steamId: sid }};
                }}
            }}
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
        const targetHandle = localPawn.getObserverTargetHandle();
        if (mirv.isHandleValid(targetHandle)) {{
            const targetPawn = mirv.getEntityFromIndex(mirv.getHandleEntryIndex(targetHandle));
            if (null !== targetPawn && targetPawn.isPlayerPawn()) {{
                const ctrlHandle = targetPawn.getPlayerControllerHandle();
                if (mirv.isHandleValid(ctrlHandle)) {{
                    targetCtrlIndex = mirv.getHandleEntryIndex(ctrlHandle);
                }}
            }}
        }}
        return {{ obsMode: obsMode, targetCtrlIndex: targetCtrlIndex }};
    }}

    function ensurePovLock(take, currentTick) {{
        if (take.steamId !== take.ownerSteamId && currentTick >= take.killTick - 4) {{
            return;
        }}
        if (frameCounter - lastSpecCmdFrame < 14) return;
        const target = findPlayerController(take.steamId, take.playerName);
        if (!target) return;

        const obs = getLocalObserverState();
        if (!obs) {{
            mirv.exec(`spec_mode 2; spec_player ${{target.index}}`);
            lastSpecCmdFrame = frameCounter;
            return;
        }}
        if (obs.targetCtrlIndex !== target.index) {{
            mirv.exec(`spec_player ${{target.index}}`);
            lastSpecCmdFrame = frameCounter;
        }}
        if (obs.obsMode !== 2) {{
            const cmds = ["spec_mode 2", "spec_mode 1", "spec_mode"];
            mirv.exec(cmds[specRetryStep % cmds.length]);
            specRetryStep++;
            lastSpecCmdFrame = frameCounter;
        }}
    }}

    function ensureRoamingMode(take) {{
        if (frameCounter - lastSpecCmdFrame < 14) return;
        const obs = getLocalObserverState();
        const owner = findPlayerController(take.ownerSteamId, take.playerName);
        if (!obs || (obs.obsMode === 2 && (!owner || obs.targetCtrlIndex === owner.index))) {{
            const cmds = ["spec_mode 5", "spec_mode 4", "spec_mode 3", "spec_mode"];
            mirv.exec(cmds[specRetryStep % cmds.length]);
            specRetryStep++;
            lastSpecCmdFrame = frameCounter;
        }}
    }}

    function updateOwnerTrail(take) {{
        const target = findPlayerController(take.ownerSteamId, take.playerName);
        if (!target) return null;
        const pawnHandle = target.controller.getPlayerPawnHandle();
        if (!mirv.isHandleValid(pawnHandle)) return null;
        const pawn = mirv.getEntityFromIndex(mirv.getHandleEntryIndex(pawnHandle));
        if (!pawn) return null;
        const org = pawn.getRenderEyeOrigin();
        const ang = pawn.getRenderEyeAngles();
        const sample = {{ x: org[0], y: org[1], z: org[2], pitch: ang[0], yaw: ang[1] }};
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

    mirv.events.cViewRenderSetupView.on(VIEW_ID, (e) => {{
        if (activeCamMode === "NONE" || !activeTake) return;
        if (phase !== "PREROLL" && phase !== "RECORDING") return;

        if (activeCamMode === "CAM_TRAIL") {{
            const cur = updateOwnerTrail(activeTake);
            if (!cur) return;

            const oc = activeTake.orbitCfg || {{}};
            const orbDir = (oc.orbit_dir === -1) ? -1.0 : 1.0;
            const radii = (oc.radii && oc.radii.length >= 2) ? oc.radii : [118.0, 118.0, 118.0, 118.0, 118.0];
            const stTick = (oc.orbit_start_tick !== undefined) ? oc.orbit_start_tick : activeTake.startTick;
            const etTick = (oc.orbit_end_tick !== undefined) ? oc.orbit_end_tick : activeTake.endTick;
            const span = Math.max(16, etTick - stTick);
            const rawU = Math.max(0.0, Math.min(1.0, (mirv.getDemoTick() - stTick) / span));

            if (camState === null) {{
                camState = {{
                    px: cur.x, py: cur.y, pz: cur.z,
                    pyaw: cur.yaw, ppitch: cur.pitch,
                    u: rawU,
                    cx: cur.x, cy: cur.y, cz: cur.z,
                    cpitch: 0.0, cyaw: cur.yaw,
                    initedCam: false
                }};
            }} else {{
                camState.px += (cur.x - camState.px) * 0.28;
                camState.py += (cur.y - camState.py) * 0.28;
                camState.pz += (cur.z - camState.pz) * 0.28;
                camState.pyaw = lerpAngle(camState.pyaw, cur.yaw, 0.22);
                camState.ppitch += (cur.pitch - camState.ppitch) * 0.25;
                camState.u += (rawU - camState.u) * 0.26;
            }}

            const u = camState.u;
            // Phase 1 (u: 0 -> 0.78): 1-body-back (~118u) 180-deg orbit from front of subject -> open side -> directly behind!
            // Phase 2 (u: 0.78 -> 1.00): Seamless push-in from 1-body-back into back of head (R->18u) aligning to 1st-person POV!
            const wOrb = Math.max(0.0, Math.min(1.0, u / 0.78));
            const sOrb = wOrb * wOrb * (3.0 - 2.0 * wOrb);

            const wPush = Math.max(0.0, Math.min(1.0, (u - 0.78) / 0.22));
            const sPush = wPush * wPush * (3.0 - 2.0 * wPush);

            const rScaled = sOrb * (radii.length - 1);
            const rIdx = Math.min(radii.length - 2, Math.floor(rScaled));
            const rFrac = rScaled - rIdx;
            const baseR = radii[rIdx] * (1.0 - rFrac) + radii[rIdx + 1] * rFrac;
            const activeR = baseR * (1.0 - sPush) + 18.0 * sPush;

            const yawRad = (camState.pyaw * Math.PI) / 180.0;
            const phi = yawRad + orbDir * Math.PI * sOrb;

            const desiredX = camState.px + activeR * Math.cos(phi);
            const desiredY = camState.py + activeR * Math.sin(phi);
            const zLift = 22.0 * (1.0 - sPush);
            const desiredZ = camState.pz + zLift;

            const fwdBlend = Math.pow(sOrb, 3.0) * (0.35 + 0.65 * sPush);
            const fwdDist = 260.0 * fwdBlend;
            const pitchRad = (-camState.ppitch * Math.PI) / 180.0;
            const lookX = camState.px + Math.cos(yawRad) * Math.cos(pitchRad) * fwdDist;
            const lookY = camState.py + Math.sin(yawRad) * Math.cos(pitchRad) * fwdDist;
            const lookZ = (camState.pz - 12.0 * (1.0 - fwdBlend)) + Math.sin(pitchRad) * fwdDist;

            const look = calcLookAngles(desiredX, desiredY, desiredZ, lookX, lookY, lookZ);
            const targetPitch = look.pitch * (1.0 - sPush * 0.85) + camState.ppitch * (sPush * 0.85);
            const targetYaw = lerpAngle(look.yaw, camState.pyaw, sPush * 0.85);

            if (!camState.initedCam) {{
                camState.cx = desiredX;
                camState.cy = desiredY;
                camState.cz = desiredZ;
                camState.cpitch = targetPitch;
                camState.cyaw = targetYaw;
                camState.initedCam = true;
            }} else {{
                const followAlpha = 0.24 + 0.35 * sPush;
                camState.cx += (desiredX - camState.cx) * followAlpha;
                camState.cy += (desiredY - camState.cy) * followAlpha;
                camState.cz += (desiredZ - camState.cz) * followAlpha;
                camState.cpitch += (targetPitch - camState.cpitch) * followAlpha;
                camState.cyaw = lerpAngle(camState.cyaw, targetYaw, followAlpha);
            }}

            const roll = -orbDir * 2.8 * Math.sin(Math.PI * sOrb) * (1.0 - sPush);
            const fov = 82.0 + 8.0 * sPush;

            return {{
                x: camState.cx, y: camState.cy, z: camState.cz,
                rX: camState.cpitch, rY: camState.cyaw, rZ: roll, fov: fov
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
            if (cooldownFrames === 60) {{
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
            applyDeathmsgOwner(take.ownerSteamId);
            hideDemoAndPerfPanoramaPanels();
            enforceCleanCvarsEveryFrame();

            if (take.mode === "POV") {{
                activeCamMode = "NONE";
                mirv.exec("cl_drawhud 1; cl_draw_only_deathnotices 1");
            }} else {{
                activeCamMode = take.mode;
                mirv.exec("cl_drawhud 0");
            }}

            if (take.clearDeathmsg) {{
                mirv.exec("mirv_deathmsg clear");
            }}

            mirv.exec(`mirv_streams record take "${{take.name}}"`);

            if (take.gotoTick !== null) {{
                mirv.exec("demo_timescale 1");
                mirv.exec(`demo_gototick ${{take.gotoTick}}`);
                if (mirv.isDemoPaused()) mirv.exec("demo_resume");
                seekIssuedFrame = frameCounter;
                phase = "SEEKING";
            }} else {{
                if (tick < take.startTick - 110) {{
                    mirv.exec("demo_timescale 5");
                    phase = "FASTFORWARD";
                }} else {{
                    mirv.exec("demo_timescale 1");
                    phase = "PREROLL";
                }}
            }}
            return;
        }}

        if (phase === "SEEKING") {{
            if (mirv.isDemoPaused()) mirv.exec("demo_resume");
            if (frameCounter - seekIssuedFrame > 15 && tick >= take.gotoTick - 32 && tick < take.startTick - 12) {{
                trail = [];
                camState = null;
                mirv.exec("demo_timescale 1");
                hideDemoAndPerfPanoramaPanels();
                enforceCleanCvarsEveryFrame();
                if (take.clearDeathmsg) mirv.exec("mirv_deathmsg clear");
                phase = "PREROLL";
                return;
            }}
            if (frameCounter - seekIssuedFrame > 480) {{
                mirv.exec(`demo_gototick ${{take.gotoTick}}`);
                seekIssuedFrame = frameCounter;
            }}
            return;
        }}

        if (phase === "FASTFORWARD") {{
            if (take.mode === "POV") ensurePovLock(take, tick);
            if (tick >= take.startTick - 96) {{
                mirv.exec("demo_timescale 1");
                phase = "PREROLL";
            }}
            return;
        }}

        if (phase === "PREROLL") {{
            if (take.mode === "POV") ensurePovLock(take, tick);
            else ensureRoamingMode(take);

            if (tick >= take.startTick) {{
                enforceCleanCvarsEveryFrame();
                log(`>>> RECORD START: ${{take.name}} at tick=${{tick}} <<<`);
                mirv.exec("mirv_streams record start");
                phase = "RECORDING";
            }}
            return;
        }}

        if (phase === "RECORDING") {{
            if (take.mode === "POV") ensurePovLock(take, tick);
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
            if (cooldownFrames >= 24) {{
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

    # Automatically bind HLAE's ffmpeg.ini to imageio-ffmpeg's binary so new GitHub users need zero manual FFmpeg setup!
    try:
        import imageio_ffmpeg

        ffmpeg_bin = Path(imageio_ffmpeg.get_ffmpeg_exe())
        ffmpeg_ini = HLAE_DIR / "ffmpeg" / "ffmpeg.ini"
        need_write_ini = True
        if ffmpeg_ini.exists():
            cur_ini = ffmpeg_ini.read_text(encoding="utf-8", errors="ignore")
            for ln in cur_ini.splitlines():
                if ln.strip().lower().startswith("path="):
                    configured_p = Path(ln.split("=", 1)[1].strip())
                    if configured_p.exists():
                        need_write_ini = False
        if need_write_ini and ffmpeg_bin.exists():
            ffmpeg_ini.parent.mkdir(parents=True, exist_ok=True)
            ffmpeg_ini.write_text(f"[Ffmpeg]\nPath={ffmpeg_bin}\n", encoding="utf-8")
    except Exception:
        pass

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

    director_js_path = snippets_dir / "auto_director.js"
    director_js_path.write_text(
        generate_director_js(plans, inter_bridges=inter_bridges, capture_fps=capture_fps),
        encoding="utf-8",
    )

    csgo_dir = cs2_root / "game" / "csgo"
    staged_dem = csgo_dir / "auto_stage.dem"
    staged_cfg = csgo_dir / "cfg" / "auto_stage.cfg"
    console_log = csgo_dir / "console.log"

    total_takes = sum(len(p.takes) for p in plans) + len(inter_bridges or [])
    exact_start_ticks: dict[str, int] = {}

    try:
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

            time.sleep(0.8)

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
