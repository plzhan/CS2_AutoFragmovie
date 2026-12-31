"""
GPU-Composited HTML5 Desktop Studio Backend & Native App-Window Shell (v2.1).

Replaces CPU-bound Tkinter/CustomTkinter widget trees with:
  1) Multi-threaded local loopback HTTP/JSON engine (`127.0.0.1:<ephemeral_port>`) with per-session token auth
  2) Dedicated chromeless Edge/Chromium `--app` desktop window (`Direct3D 11` + `DirectComposition` 144Hz/240Hz GPU resize!)
  3) Native Windows OS `IFileOpenDialog` file/folder pickers & `winmm` instant audio preview
  4) Strict player-SteamID64 render validation preventing any cross-player highlight bleed.
"""

from __future__ import annotations

import json
import mimetypes
import os
import secrets
import shutil
import subprocess
import threading
import time
import traceback
import urllib.parse
import webbrowser
import winreg
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from core.audio_engine import analyze_bgm_overview
from core.config import (
    APP_ROOT,
    BUNDLE_ROOT,
    CACHE_DIR,
    MAX_BUDGET_BYTES,
    MUSIC_LIB_DIR,
    OUTPUTS_DIR,
    UI_ASSETS_DIR,
    auto_detect_platform_demo_dirs,
    clean_temp_cache,
    detect_cs2_client_patch,
    detect_cs2_video_config,
    discover_cs2_root,
    enforce_workspace_temp,
    get_disk_usage_report,
    get_effective_demo_dirs,
    hidden_subprocess_kwargs,
    load_settings,
    save_settings,
)
from core.demo_analyzer import MatchAnalysis, MultiKillHighlight, analyze_demo, extract_to_dem
from core.hlae_runner import run_hlae_batch_capture
from core.music_search import (
    OnlineTrack,
    WinmmAudioPreviewer,
    download_online_track,
    search_online_tracks,
)
from core.strategy_engine import (
    build_inter_multikill_bridges,
    build_round_edit_plan,
    fmt_weapon,
    preview_highlight_camera_tags,
    qualifies_for_duel_3p,
    qualifies_for_enemy_pov,
)
from core.styles import (
    COLOR_GRADE_LABELS,
    HUD_CORNER_LABELS,
    INTER_NODE_MODE_LABELS,
    INTRO_MODE_LABELS,
    ORDERED_STYLE_IDS,
    RANK_PLATFORM_TIERS,
    RANK_PREFIX_OPTIONS,
    STYLE_TEMPLATES,
    DirectorConfig,
    resolve_effective_rank_badge,
)
from core.video_composer import build_master_collection_plan, compose_export_pipeline

WEB_ASSETS_DIR = (
    (BUNDLE_ROOT / "ui" / "web")
    if (BUNDLE_ROOT / "ui" / "web").exists()
    else (APP_ROOT / "ui" / "web")
)


def _count_demos_in_dir(p: Path | None) -> int:
    if not p:
        return 0
    try:
        if not p.exists() or not p.is_dir():
            return 0
        exts = (".dem", ".zip", ".gz", ".bz2")
        return sum(
            1
            for f in p.iterdir()
            if f.is_file()
            and f.name.lower().endswith(exts)
            and not f.name.lower().endswith(".dem.info")
            and f.name.lower() != "auto_stage.dem"
        )
    except OSError:
        return 0


def _inspect_path_status(key: str, raw_val: str) -> dict[str, Any]:
    raw = (raw_val or "").strip()
    if not raw:
        return {
            "ok": False,
            "level": "warn" if key == "cs2_root" else "muted",
            "text": "⚠ 请指定 CS2 根目录" if key == "cs2_root" else "⚪ 未设置（不玩的平台可留空）",
        }
    p = Path(raw)
    try:
        if key == "cs2_root":
            exe = p / "game" / "bin" / "win64" / "cs2.exe"
            if exe.exists():
                return {"ok": True, "level": "ok", "text": "✅ 已识别 cs2.exe"}
            return {"ok": False, "level": "err", "text": r"❌ 未找到 game\bin\win64\cs2.exe"}
        if p.exists() and p.is_dir():
            cnt = _count_demos_in_dir(p)
            return {"ok": True, "level": "ok", "text": f"✅ 目录有效（含 {cnt} 个录像）"}
        return {"ok": False, "level": "err", "text": "❌ 该目录不存在"}
    except OSError:
        return {"ok": False, "level": "warn", "text": "⚠ 无权限读取该目录"}


def _discover_app_mode_browser() -> Path | None:
    """Finds Microsoft Edge or Google Chrome on Windows for chromeless `--app` GPU window launch."""
    candidates: list[Path] = []
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for exe_name in ("msedge.exe", "chrome.exe"):
            try:
                with winreg.OpenKey(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}") as k:
                    val, _ = winreg.QueryValueEx(k, "")
                    if val:
                        candidates.append(Path(str(val).strip('"')))
            except Exception:
                pass

    prog_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    prog_64 = os.environ.get("ProgramFiles", r"C:\Program Files")
    local_app = os.environ.get("LOCALAPPDATA", "")
    for base in (prog_x86, prog_64, local_app):
        if not base:
            continue
        candidates.append(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe")
        candidates.append(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe")

    for c in candidates:
        try:
            if c.exists() and c.is_file():
                return c
        except OSError:
            continue
    return None


class StudioStateController:
    """Thread-safe controller bridging our deterministic CS2 analysis/HLAE/FFmpeg core to the HTML5 Studio."""

    def __init__(self, session_token: str):
        enforce_workspace_temp()
        self.session_token = session_token
        self.lock = threading.RLock()
        self.dialog_lock = threading.Lock()
        self.dialog_active = False

        self.settings = load_settings()
        self.game_vid_cfg = detect_cs2_video_config()
        c_root_init = Path(self.settings["cs2_root"]) if self.settings.get("cs2_root") else None
        self.client_patch = detect_cs2_client_patch(c_root_init)
        self.previewer = WinmmAudioPreviewer()

        self.analysis: MatchAnalysis | None = None
        self.online_tracks: list[OnlineTrack] = []
        self._online_track_map: dict[str, OnlineTrack] = {}
        self.previewing_track_id: str = ""
        self.previewing_start_sec: float = -1.0
        self._bgm_overview_cache: dict[tuple[str, int, int], dict[str, Any]] = {}

        self.worker_thread: threading.Thread | None = None
        self.cancel_event = threading.Event()
        self.busy_kind: str = ""  # "" | "parsing" | "rendering"
        self.task_start_ts: float | None = None
        self.progress_frac: float = 0.0
        self.stage_text: str = "就绪：请导入 Demo 录像，自动识别全部 1K~5K 节点与「🎯预瞄搜点突破」，每张卡片均可独立勾选受害者第一视角。"
        self.last_done_modal: dict[str, Any] | None = None
        self.last_error_modal: str = ""

        self.logs: list[dict[str, Any]] = []
        self._log_seq: int = 0
        self.last_heartbeat_ts: float = time.time()
        self.shutdown_requested: bool = False

        self.append_log(
            f"系统就绪 (v2.2.1 HTML5 GPU 工作台 · 同局倍速连贯 & 右下极简回合段位角标)：CS2客户端 v{self.client_patch.get('patch_str') or '未知'} | "
            f"原生全屏 {self.game_vid_cfg['aspect_label']} ({self.game_vid_cfg['width']}×{self.game_vid_cfg['height']}) 拉伸管线待命。"
        )

    def append_log(self, msg: str):
        with self.lock:
            self._log_seq += 1
            self.logs.append({"seq": self._log_seq, "text": str(msg), "ts": time.strftime("%H:%M:%S")})
            if len(self.logs) > 600:
                self.logs = self.logs[-600:]

    def set_stage(self, frac: float | None, text: str):
        with self.lock:
            self.stage_text = str(text)
            if frac is not None:
                self.progress_frac = max(0.0, min(1.0, float(frac)))

    def get_bootstrap_payload(self) -> dict[str, Any]:
        gw = self.game_vid_cfg["width"]
        gh = self.game_vid_cfg["height"]
        ga = self.game_vid_cfg["aspect_label"]

        res_options = [
            {
                "code": "game_stretched_1080p",
                "label": f"原生全屏 {ga} 拉伸满屏录制 ({gw}×{gh} ➔ 1920×1080 实战观感)",
            },
            {
                "code": "game_native",
                "label": f"原生全屏 {ga} 录制 · 保持 {gw}×{gh} 原始像素比例导出",
            },
            {
                "code": "force_1080p",
                "label": "原生全屏 16:9 高清录制与导出 (1920×1080)",
            },
        ]

        styles_payload = []
        for sid in ORDERED_STYLE_IDS:
            p = STYLE_TEMPLATES[sid]
            styles_payload.append({
                "style_id": p.style_id,
                "title_cn": p.title_cn,
                "short_btn_label": p.short_btn_label,
                "badge": p.badge,
                "accent_hex": p.accent_hex,
                "tagline": p.tagline,
                "recipe_chain": p.recipe_chain,
                "intro_mode": p.intro_mode,
                "enable_mvp_showcase": p.enable_mvp_showcase,
                "enable_duel_3p": p.enable_duel_3p,
                "max_duel_3p_per_round": p.max_duel_3p_per_round,
                "enable_global_overview": p.enable_global_overview,
                "enable_enemy_pov": p.enable_enemy_pov,
                "enable_inter_bridge": p.enable_inter_bridge,
                "enable_outro_pullback": p.enable_outro_pullback,
                "color_grade_id": p.color_grade_id,
                "default_slowmo": p.default_slowmo,
                "recommended_bgm_query": p.recommended_bgm_query,
                "inter_node_mode": p.inter_node_mode,
            })

        return {
            "version": "2.2.1",
            "client_patch": self.client_patch,
            "game_video": {
                "width": gw,
                "height": gh,
                "aspect_label": ga,
            },
            "settings": self.settings,
            "path_statuses": self.get_all_path_statuses(self.settings),
            "disk": self.get_disk_payload(),
            "styles": styles_payload,
            "intro_modes": [{"code": k, "label": v} for k, v in INTRO_MODE_LABELS.items()],
            "inter_node_modes": [{"code": k, "label": v} for k, v in INTER_NODE_MODE_LABELS.items()],
            "hud_corners": [{"code": k, "label": v} for k, v in HUD_CORNER_LABELS.items()],
            "rank_prefixes": [{"code": k, "label": v} for k, v in RANK_PREFIX_OPTIONS],
            "rank_platform_tiers": {
                plat: [{"code": c, "label": l, "color": col} for c, l, col in items]
                for plat, items in RANK_PLATFORM_TIERS.items()
            },
            "color_grades": [{"code": k, "label": v} for k, v in COLOR_GRADE_LABELS.items()],
            "resolution_options": res_options,
            "analysis": self.serialize_analysis(),
            "status": self.get_live_status(since_seq=0),
        }

    @staticmethod
    def get_all_path_statuses(cfg: dict[str, Any]) -> dict[str, Any]:
        keys = ("custom_demo_dir", "official_demo_dir", "five_e_demo_dir", "pw_demo_dir", "cs2_root")
        return {k: _inspect_path_status(k, str(cfg.get(k, "") or "")) for k in keys}

    @staticmethod
    def get_disk_payload() -> dict[str, Any]:
        rep = get_disk_usage_report()
        used_gb = rep["total_bytes"] / (1024 ** 3)
        bud_gb = rep["budget_bytes"] / (1024 ** 3)
        free_gb = rep["disk_free_bytes"] / (1024 ** 3)
        ratio = min(1.0, rep["total_bytes"] / max(1, rep["budget_bytes"]))
        return {
            "drive_label": rep.get("drive_label") or "本地",
            "used_gb": round(used_gb, 2),
            "budget_gb": round(bud_gb, 2),
            "free_gb": round(free_gb, 1),
            "ratio": round(ratio, 4),
            "total_bytes": rep["total_bytes"],
        }

    def get_live_status(self, since_seq: int = 0) -> dict[str, Any]:
        with self.lock:
            elapsed = max(0, int(time.time() - self.task_start_ts)) if self.task_start_ts is not None else 0
            new_logs = [item for item in self.logs if item["seq"] > since_seq]
            done_modal = self.last_done_modal
            self.last_done_modal = None
            err_modal = self.last_error_modal
            self.last_error_modal = ""
            is_busy = bool(self.worker_thread and self.worker_thread.is_alive())
            if not is_busy:
                self.busy_kind = ""
            return {
                "busy": is_busy,
                "busy_kind": self.busy_kind,
                "progress": round(self.progress_frac, 4),
                "stage_text": self.stage_text,
                "elapsed_sec": elapsed,
                "logs": new_logs,
                "latest_seq": self._log_seq,
                "preview_playing": self.previewer.is_playing,
                "preview_track_id": self.previewing_track_id if self.previewer.is_playing else "",
                "done_modal": done_modal,
                "error_modal": err_modal,
            }

    def serialize_analysis(self) -> dict[str, Any] | None:
        res = self.analysis
        if res is None:
            return None

        top_id = max(res.highlights, key=lambda x: x.score).highlight_id if res.highlights else ""
        players_out = [
            {
                "steamid": p.steamid,
                "primary_name": p.primary_name,
                "display_name": p.display_name,
                "team_num": p.team_num,
                "kills": p.kills,
                "deaths": p.deaths,
                "headshots": p.headshots,
                "hs_percent": round(p.hs_percent, 1),
                "k1_count": p.k1_count,
                "k2_count": p.k2_count,
                "k3_count": p.k3_count,
                "k4_count": p.k4_count,
                "k5_count": p.k5_count,
                "multikill_total": p.multikill_total,
                "preaim_entry_count": p.preaim_entry_count,
                "total_nodes": p.total_nodes,
                "detected_rank_text": p.detected_rank_text,
                "detected_rank_tier": p.detected_rank_tier,
            }
            for p in res.players
        ]

        dcfg_cur = DirectorConfig.from_settings(self.settings)
        highlights_out = []
        for h in res.highlights:
            is_top = h.highlight_id == top_id
            route_pts: list[str] = []
            for k in h.kills:
                c = k.get("callout")
                if c and (not route_pts or route_pts[-1] != c):
                    route_pts.append(c)
            duel_cnt = sum(1 for k in h.kills if qualifies_for_duel_3p(k))
            epov_cnt = sum(1 for k in h.kills if qualifies_for_enemy_pov(k))
            default_epov = bool(dcfg_cur.enable_enemy_pov and epov_cnt > 0)
            open_sky = bool((h.global_cam_profile or {}).get("is_open_sky", True))
            combat_span = (
                max(0.0, float(h.kills[-1]["tick"] - h.kills[0]["tick"]) / max(1.0, float(res.tickrate)))
                if len(h.kills) >= 2
                else 0.0
            )

            highlights_out.append({
                "highlight_id": h.highlight_id,
                "round_num": h.round_num,
                "first_kill_tick": int(h.kills[0]["tick"]) if h.kills else 0,
                "combat_span_sec": round(combat_span, 2),
                "is_pistol_round": h.is_pistol_round,
                "player_steamid": h.player_steamid,
                "player_name": h.player_name,
                "player_auto_rank": h.player_auto_rank,
                "player_auto_rank_tier": h.player_auto_rank_tier,
                "team_side": h.team_side,
                "kill_count": h.kill_count,
                "headshot_count": h.headshot_count,
                "hs_rate_str": h.hs_rate_str,
                "weapons": [fmt_weapon(w) for w in h.weapons[:3]],
                "badge_title": h.badge_title,
                "tactical_tags": list(h.tactical_tags),
                "is_preaim_peek": h.is_preaim_peek,
                "is_entry_clear": h.is_entry_clear,
                "is_opening_pick": h.is_opening_pick,
                "is_onetap": h.is_onetap,
                "is_preaim_or_entry": h.is_preaim_or_entry,
                "is_tactical_featured": h.is_tactical_featured,
                "is_clutch": h.is_clutch,
                "clutch_v_count": h.clutch_v_count,
                "min_hp": h.min_hp,
                "score": round(h.score, 1),
                "is_match_mvp": is_top,
                "route": " ➔ ".join(route_pts) if route_pts else "正面交火区",
                "duel_3p_avail": duel_cnt,
                "enemy_pov_avail": epov_cnt,
                "default_victim_pov": default_epov,
                "is_open_sky": open_sky,
                "cam_preview_force": preview_highlight_camera_tags(h, dcfg_cur, is_match_mvp=is_top, enemy_pov_mode="force"),
                "cam_preview_off": preview_highlight_camera_tags(h, dcfg_cur, is_match_mvp=is_top, enemy_pov_mode="off"),
            })

        cnt_3k = sum(1 for h in res.highlights if h.kill_count >= 3)
        cnt_pre_12k = sum(1 for h in res.highlights if h.kill_count <= 2 and h.is_preaim_or_entry)
        cnt_feat = sum(1 for h in res.highlights if h.is_tactical_featured)

        return {
            "source_path": str(res.source_path),
            "source_name": res.source_path.name,
            "platform": res.platform,
            "map_name": res.map_name,
            "map_display": res.map_display,
            "tickrate": res.tickrate,
            "total_rounds": res.total_rounds,
            "demo_patch_version": res.demo_patch_version,
            "client_patch_version": res.client_patch_version,
            "version_warning": res.version_warning,
            "top_highlight_id": top_id,
            "has_auto_ranks": any(bool(p.detected_rank_text) for p in res.players),
            "counts": {
                "all": len(res.highlights),
                "featured": cnt_feat,
                "preaim_entry": sum(1 for h in res.highlights if h.is_preaim_or_entry),
                "3k_plus": cnt_3k,
                "1k_2k": sum(1 for h in res.highlights if h.kill_count <= 2),
                "preaim_12k": cnt_pre_12k,
            },
            "players": players_out,
            "highlights": highlights_out,
        }

    # ------------------------------------------------------------------
    # Native Win32 File / Directory Pickers (Zero Tkinter Mainloop!)
    # ------------------------------------------------------------------
    def _run_native_file_dialog(self, kind: str, title: str, init_dir: str, filetypes=None) -> str:
        if not self.dialog_lock.acquire(blocking=False):
            return ""
        self.dialog_active = True
        try:
            import tkinter as tk
            from tkinter import filedialog

            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            ico_file = UI_ASSETS_DIR / "cs2_icon.ico"
            if ico_file.exists():
                try:
                    root.iconbitmap(str(ico_file))
                except Exception:
                    pass

            start_d = init_dir if (init_dir and Path(init_dir).exists()) else str(APP_ROOT)
            chosen = ""
            try:
                if kind == "dir":
                    chosen = filedialog.askdirectory(title=title, initialdir=start_d, parent=root) or ""
                else:
                    chosen = (
                        filedialog.askopenfilename(
                            title=title,
                            initialdir=start_d,
                            filetypes=filetypes or [("所有文件", "*.*")],
                            parent=root,
                        )
                        or ""
                    )
            finally:
                try:
                    root.destroy()
                except Exception:
                    pass
            return str(chosen).strip()
        finally:
            self.dialog_active = False
            self.last_heartbeat_ts = time.time()
            self.dialog_lock.release()

    def pick_demo_file(self, platform_key: str = "") -> dict[str, Any]:
        pdirs = get_effective_demo_dirs(self.settings)
        init_dir = str(pdirs.get("custom") or APP_ROOT)
        if platform_key:
            pdir = pdirs.get(platform_key)
            if pdir and pdir.exists():
                init_dir = str(pdir)
            else:
                return {"needs_setup": True, "platform_key": platform_key}

        chosen = self._run_native_file_dialog(
            kind="file",
            title="选择 官匹 / 5E / 完美世界竞技平台 Demo 文件",
            init_dir=init_dir,
            filetypes=[("CS2 Demo 及压缩包", "*.dem *.zip *.gz *.bz2"), ("所有文件", "*.*")],
        )
        return {"path": chosen, "needs_setup": False}

    def pick_bgm_file(self) -> str:
        init_d = str(MUSIC_LIB_DIR if MUSIC_LIB_DIR.exists() else APP_ROOT)
        return self._run_native_file_dialog(
            kind="file",
            title="选择本地或已下载的背景音乐文件",
            init_dir=init_d,
            filetypes=[("音频文件", "*.mp3 *.wav *.flac *.m4a *.ogg *.aac"), ("所有文件", "*.*")],
        )

    def pick_directory(self, title: str, current_dir: str = "") -> str:
        return self._run_native_file_dialog(kind="dir", title=title, init_dir=current_dir)

    # ------------------------------------------------------------------
    # Settings, Cache, Demo Parsing, Music & Production Handlers
    # ------------------------------------------------------------------
    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            self.settings.update(patch)
            save_settings(self.settings)
            cs2_val = str(self.settings.get("cs2_root", "") or "").strip()
            if cs2_val:
                self.client_patch = detect_cs2_client_patch(Path(cs2_val))
        return {
            "settings": self.settings,
            "path_statuses": self.get_all_path_statuses(self.settings),
            "client_patch": self.client_patch,
        }

    def scan_reference_paths(self, current_cs2_root: str = "") -> dict[str, Any]:
        c_root = Path(current_cs2_root) if (current_cs2_root and Path(current_cs2_root).exists()) else discover_cs2_root()
        detected = auto_detect_platform_demo_dirs(c_root)
        suggested = {
            "cs2_root": str(c_root) if c_root else "",
            "official_demo_dir": str(detected["official"]) if detected.get("official") else "",
            "five_e_demo_dir": str(detected["5e"]) if detected.get("5e") else "",
            "pw_demo_dir": str(detected["pw"]) if detected.get("pw") else "",
        }
        return {"suggested": suggested}

    def clean_cache(self) -> dict[str, Any]:
        if self.worker_thread and self.worker_thread.is_alive():
            raise RuntimeError("当前仍有录制或剪辑任务正在执行，请等待任务完成后再清理临时缓存。")
        self.previewer.stop()
        self.previewing_track_id = ""
        active_dem = self.analysis.dem_path if (self.analysis and self.analysis.dem_path) else None
        clean_temp_cache(keep_extracted_dem=False, preserve_dem_path=active_dem)
        if active_dem and active_dem.exists():
            self.append_log(f"🧹 已清空中间录制与历史缓存（已自动保留当前载入对局 {active_dem.name} 以供直接启动 CS2）。")
        else:
            self.append_log(f"🧹 已清空 {CACHE_DIR} 下的所有临时解压与中间录制缓存（音乐素材库与成品保留）。")
        return {"disk": self.get_disk_payload()}

    def find_latest_demo(self) -> dict[str, Any]:
        pdirs = get_effective_demo_dirs(self.settings)
        configured = [p for p in pdirs.values() if p and p.exists()]
        if not configured:
            return {"needs_setup": True, "path": ""}

        candidates: list[Path] = []
        exts = (".dem", ".zip", ".gz", ".bz2")
        for pdir in configured:
            try:
                for f in pdir.iterdir():
                    if (
                        f.is_file()
                        and f.name.lower().endswith(exts)
                        and not f.name.lower().endswith(".dem.info")
                        and f.name.lower() != "auto_stage.dem"
                    ):
                        candidates.append(f)
            except OSError:
                continue
        if not candidates:
            raise FileNotFoundError("在已配置的 Demo 目录中暂未找到 .dem / .zip / .gz / .bz2 录像文件。")
        newest = max(candidates, key=lambda p: p.stat().st_mtime)
        return {"needs_setup": False, "path": str(newest)}

    def parse_demo_sync(self, demo_path_str: str) -> dict[str, Any]:
        if self.worker_thread and self.worker_thread.is_alive():
            raise RuntimeError("当前正在执行录制或合成任务，请稍候再载入新录像。")
        demo_p = Path((demo_path_str or "").strip().strip('"'))
        if not demo_p.exists() or not demo_p.is_file():
            raise FileNotFoundError(f"找不到指定的 Demo 录像文件: {demo_p}")

        with self.lock:
            self.busy_kind = "parsing"
            self.task_start_ts = time.time()
        self.set_stage(0.18, f"正在深度解析 Demo 事件流与 1K~5K 预瞄搜点突破轨迹: {demo_p.name} ...")
        try:
            res = analyze_demo(demo_p, log_cb=self.append_log)
            with self.lock:
                self.analysis = res
            cnt_3k = sum(1 for h in res.highlights if h.kill_count >= 3)
            cnt_pre = sum(1 for h in res.highlights if h.kill_count <= 2 and h.is_preaim_or_entry)
            if res.version_warning:
                self.set_stage(1.0, res.version_warning)
            else:
                self.set_stage(
                    1.0,
                    f"解析就绪：检出 {cnt_3k} 段 3K+多杀 + {cnt_pre} 段 1K/2K 预瞄搜点突破（全量 {len(res.highlights)} 节点）！",
                )
            return {
                "analysis": self.serialize_analysis(),
                "disk": self.get_disk_payload(),
            }
        finally:
            with self.lock:
                self.busy_kind = ""
                self.task_start_ts = None

    # ------------------------------------------------------------------
    # Online Royalty-Free Music Search / Preview / Download
    # ------------------------------------------------------------------
    def search_music(self, query: str) -> dict[str, Any]:
        q = (query or "").strip() or "phonk"
        tracks = search_online_tracks(q, limit=32)
        with self.lock:
            self.online_tracks = tracks
            self._online_track_map = {t.track_id: t for t in tracks}
        self.append_log(f"[在线曲库] 搜索 '{q}' 返回 {len(tracks)} 首免版权战歌，支持一键后台试听与下载。")
        return {
            "tracks": [
                {
                    "track_id": t.track_id,
                    "title": t.title,
                    "artist": t.artist,
                    "genre": t.genre,
                    "duration_sec": t.duration_sec,
                    "source_badge": t.source_badge,
                    "display_label": t.display_label,
                }
                for t in tracks
            ]
        }

    def analyze_local_bgm(self, local_path: str = "", est_video_dur: float = 42.0) -> dict[str, Any]:
        lp = Path((local_path or self.settings.get("custom_bgm_path", "") or "").strip())
        if not lp.exists() or not lp.is_file():
            return {"available": False, "reason": "尚未选择有效的本地 BGM 音频文件"}

        est_clamped = max(8.0, min(300.0, float(est_video_dur or 42.0)))
        cache_key = (str(lp.resolve()), lp.stat().st_mtime_ns, int(round(est_clamped / 5.0)))
        with self.lock:
            cached = self._bgm_overview_cache.get(cache_key)
        if cached is not None:
            return {"available": True, **cached}

        info = analyze_bgm_overview(lp, est_video_dur=est_clamped, n_bars=112)
        with self.lock:
            self._bgm_overview_cache[cache_key] = info
            if len(self._bgm_overview_cache) > 24:
                self._bgm_overview_cache.pop(next(iter(self._bgm_overview_cache)))
        return {"available": True, **info}

    def toggle_preview_music(
        self,
        track_id: str = "",
        local_path: str = "",
        start_sec: float | None = None,
    ) -> dict[str, Any]:
        seek_sec = max(0.0, float(start_sec)) if start_sec is not None else 0.0
        target_id = track_id or "__local__"

        # Stop if clicking the exact same already-playing track & same offset (or explicit stop with no seek jump)
        if self.previewer.is_playing and (
            not (track_id or local_path)
            or (
                target_id == self.previewing_track_id
                and (start_sec is None or abs(seek_sec - self.previewing_start_sec) <= 0.35)
            )
        ):
            self.previewer.stop()
            self.previewing_track_id = ""
            self.previewing_start_sec = -1.0
            return {"playing": False, "track_id": "", "start_sec": 0.0}

        self.previewer.stop()
        self.previewing_track_id = ""
        self.previewing_start_sec = -1.0

        if track_id and track_id in self._online_track_map:
            tr = self._online_track_map[track_id]
            pfile = download_online_track(tr, save_to_library=False, max_bytes=420_000)
            self.previewer.play_file(pfile, start_sec=0.0)
            self.previewing_track_id = track_id
            self.previewing_start_sec = 0.0
            self.append_log(f"♪ 正在后台极速试听 ({tr.source_badge}): {tr.title} — {tr.artist}")
            return {"playing": True, "track_id": track_id, "start_sec": 0.0}

        lp = Path((local_path or self.settings.get("custom_bgm_path", "")).strip())
        if lp.exists() and lp.is_file():
            self.previewer.play_file(lp, start_sec=seek_sec)
            self.previewing_track_id = "__local__"
            self.previewing_start_sec = seek_sec
            mm = int(seek_sec) // 60
            ss = int(seek_sec) % 60
            self.append_log(f"♪ 正在从 {mm:02d}:{ss:02d} 起点试听本地配乐: {lp.name}")
            return {"playing": True, "track_id": "__local__", "start_sec": round(seek_sec, 2)}

        raise FileNotFoundError("请先联网搜索并选择一首曲目，或指定有效的本地音乐文件。")

    def download_music(self, track_id: str) -> dict[str, Any]:
        tr = self._online_track_map.get(track_id)
        if not tr:
            raise ValueError("未找到选中的在线曲目，请先执行一次联网搜歌。")
        saved_mp3 = download_online_track(tr, save_to_library=True, max_bytes=None, log_cb=self.append_log)
        self.update_settings({"custom_bgm_path": str(saved_mp3), "bgm_mode": "custom"})
        self.append_log(f"✅ 已保存至本地音乐素材库并自动设为当前 BGM: {saved_mp3}")
        return {
            "saved_path": str(saved_mp3),
            "settings": self.settings,
            "disk": self.get_disk_payload(),
        }

    # ------------------------------------------------------------------
    # Full Automated Recording & GPU Post-Production Pipeline
    # ------------------------------------------------------------------
    def start_render(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.worker_thread and self.worker_thread.is_alive():
            raise RuntimeError("当前已有录制或合成任务正在运行，请先等待完成或停止当前任务。")
        if not self.analysis:
            raise RuntimeError("请先导入并解析一场 CS2 比赛 Demo 录像。")

        settings_patch = payload.get("settings") or {}
        if isinstance(settings_patch, dict) and settings_patch:
            self.update_settings(settings_patch)

        cfg = dict(self.settings)
        ordered_ids_req = [str(x).strip() for x in (payload.get("selected_ids") or []) if str(x).strip()]
        victim_pov_map_req: dict[str, bool] = {
            str(k): bool(v) for k, v in (payload.get("victim_pov_map") or {}).items()
        }
        full_hud_map_req: dict[str, bool] = {
            str(k): bool(v) for k, v in (payload.get("full_hud_map") or {}).items()
        }
        # Authoritative Player-ID Lock: when user filtered UI to a specific player SteamID64,
        # NEVER allow any other player's highlight to sneak into the render batch!
        locked_player_sid = str(payload.get("locked_player_steamid") or "").strip()

        hl_lookup = {hl.highlight_id: hl for hl in self.analysis.highlights}
        seen_hids: set[str] = set()
        selected_hls: list[MultiKillHighlight] = []
        skipped_foreign: list[str] = []
        for hid in ordered_ids_req:
            if hid in seen_hids or hid not in hl_lookup:
                continue
            seen_hids.add(hid)
            hl = hl_lookup[hid]
            if locked_player_sid and locked_player_sid != "ALL" and hl.player_steamid != locked_player_sid:
                skipped_foreign.append(f"{hl.highlight_id}({hl.player_name})")
                continue
            selected_hls.append(hl)

        if not selected_hls:
            raise ValueError("未勾选有效的高光节点（若已筛选特定玩家，请勾选该玩家名下的至少 1 个高光节点）。")

        if skipped_foreign:
            self.append_log(f"🔒 玩家 ID 严格锁定保护：已自动剔除非当前筛选玩家的节点 {skipped_foreign}")

        if cfg["bgm_mode"] == "custom" and (not cfg.get("custom_bgm_path") or not Path(cfg["custom_bgm_path"]).exists()):
            raise FileNotFoundError("你选择了「使用本地/已下载音乐踩点」，请先下载在线战歌或选择有效的本地音频文件。")

        rep = get_disk_usage_report()
        if rep["total_bytes"] > MAX_BUDGET_BYTES * 0.92:
            raise RuntimeError(f"{APP_ROOT} 当前占用已超过 7.3 GB（接近 8GB 配额上限），请先点击顶部「🧹 清理缓存」或整理旧成品。")

        self.previewer.stop()
        self.previewing_track_id = ""

        default_full_hud = bool(cfg.get("enable_full_hud", False))
        node_epov_modes = {
            hl.highlight_id: ("force" if victim_pov_map_req.get(hl.highlight_id, False) else "off")
            for hl in selected_hls
        }
        node_full_hud_modes = {
            hl.highlight_id: bool(full_hud_map_req.get(hl.highlight_id, default_full_hud))
            for hl in selected_hls
        }

        self.cancel_event.clear()
        with self.lock:
            self.busy_kind = "rendering"
            self.task_start_ts = time.time()
            self.progress_frac = 0.02
            self.last_done_modal = None
            self.last_error_modal = ""
        self.set_stage(0.02, "正在初始化多视角导演方案与全图 3D 导航路线...")

        analysis_ref = self.analysis

        def _worker():
            try:
                dcfg = DirectorConfig.from_settings(cfg)
                s_prof = dcfg.profile
                inter_mode = dcfg.inter_node_mode
                inter_lbl = INTER_NODE_MODE_LABELS.get(inter_mode, inter_mode)
                mvp_hl = max(selected_hls, key=lambda h: h.score)
                forced_epov_total = sum(1 for v in node_epov_modes.values() if v == "force")
                full_hud_total = sum(1 for v in node_full_hud_modes.values() if v)
                players_involved = sorted({f"{h.player_name}({h.player_steamid})" for h in selected_hls})
                order_chain = " ➔ ".join(
                    f"#{idx_s + 1}:R{h.round_num:02d}({h.kill_count}K)" for idx_s, h in enumerate(selected_hls)
                )

                self.append_log("=" * 72)
                self.append_log(
                    f"🎬 开始自动化成片任务：共编排 {len(selected_hls)} 段战术节点 "
                    f"(含 {forced_epov_total} 段必带受害者视角 · {full_hud_total} 段开启原生血量枪械雷达HUD) | "
                    f"目标主角: {', '.join(players_involved)}"
                )
                self.append_log(f"  排片顺序: {order_chain}")
                hud_c = str(cfg.get("hud_corner", "bottom_right") or "bottom_right")
                eff_r_txt, _ = resolve_effective_rank_badge(
                    cfg,
                    auto_rank_text=selected_hls[0].player_auto_rank,
                    auto_rank_tier=selected_hls[0].player_auto_rank_tier,
                )
                rank_log = f"段位徽章: [{eff_r_txt}]" if eff_r_txt else "段位徽章: 不显示"
                self.append_log(
                    f"  导演风格: 【{s_prof.title_cn}】 | 节点衔接: {inter_lbl} | 角标: {HUD_CORNER_LABELS.get(hud_c, hud_c)} ({rank_log})"
                )
                if dcfg.enable_mvp_showcase or dcfg.intro_mode == "mvp_low_angle":
                    self.append_log(
                        f"  🏆 本场最佳特写主角: {mvp_hl.player_name} (第 {mvp_hl.round_num} 回合 {mvp_hl.kill_count}杀 · "
                        f"评分 {int(mvp_hl.score)}) -> 启用低仰角慢镜 + 后侧立体全息铭牌！"
                    )

                plans = []
                for i, hl in enumerate(selected_hls):
                    is_mvp = hl.highlight_id == mvp_hl.highlight_id
                    ep_mode = node_epov_modes.get(hl.highlight_id, "off")
                    hud_on = bool(node_full_hud_modes.get(hl.highlight_id, dcfg.enable_full_hud))
                    plan = build_round_edit_plan(
                        hl=hl,
                        prefix=f"s{i + 1:02d}_r{hl.round_num:02d}",
                        enable_enemy_pov=(ep_mode != "off"),
                        enable_3d_cam=dcfg.has_any_3d_cam,
                        slowmo_factor=dcfg.slowmo_factor,
                        director_cfg=dcfg,
                        nav_graph=analysis_ref.nav_graph,
                        is_match_mvp=is_mvp,
                        enemy_pov_mode=ep_mode,
                        show_full_hud=hud_on,
                    )
                    plans.append(plan)
                    t_chain = " ➔ ".join(plan.transition_summary) if plan.transition_summary else "无内部切镜"
                    c_chain = " + ".join(plan.camera_summary) if plan.camera_summary else "纯主视角"
                    ep_tag = "👁必带受害者POV" if ep_mode == "force" else "无受害者POV"
                    hud_tag = "🎮原生战斗HUD(血量/枪械/雷达)" if hud_on else "🎬纯净集锦画面"
                    self.append_log(
                        f"  [顺位 #{i + 1:02d}] R{hl.round_num:02d} {hl.player_name} ({hl.badge_title} · {ep_tag} · {hud_tag}): "
                        f"{len(plan.takes)} 机位 [{c_chain}] | 内部衔接: [{t_chain}]"
                    )

                inter_bridges = []
                if cfg["export_mode"] in ("merge", "both") and len(plans) >= 2 and inter_mode == "bridge_3d":
                    inter_bridges = build_inter_multikill_bridges(
                        nav_graph=analysis_ref.nav_graph,
                        plans=plans,
                        enable_3d_cam=True,
                        director_cfg=dcfg,
                    )
                    for br in inter_bridges:
                        arc = (br.take.flythrough or {}).get("arc_length", 0)
                        self.append_log(
                            f"  [跨节点移步换境] R{br.from_highlight.round_num} ({br.from_highlight.kill_count}K) "
                            f"➔ R{br.to_highlight.round_num} ({br.to_highlight.kill_count}K) · 3D走廊轨迹 {arc:.0f}u"
                        )

                req_takes: set[str] | None = None
                if cfg.get("export_mode") == "merge" and len(plans) >= 2:
                    master_prev = build_master_collection_plan(plans, inter_bridges, inter_node_mode=inter_mode)
                    req_takes = {s.take_name for s in master_prev.segments}

                if not analysis_ref.dem_path.exists() and analysis_ref.source_path and analysis_ref.source_path.exists():
                    self.append_log(f"检测到解压缓存已被清理，正在从源录像包 {analysis_ref.source_path.name} 自动恢复 .dem 供 CS2 播放...")
                    analysis_ref.dem_path = extract_to_dem(analysis_ref.source_path, log_cb=self.append_log)

                self.set_stage(0.05, "阶段 1/2：正在以原生全屏 4:3 拉伸模式顺时序录制 CS2 多视角素材（请勿手动关闭游戏）...")
                exact_ticks = run_hlae_batch_capture(
                    dem_path=analysis_ref.dem_path,
                    cs2_root=Path(cfg["cs2_root"]),
                    plans=plans,
                    inter_bridges=inter_bridges,
                    capture_fps=int(cfg.get("capture_fps", 60)),
                    resolution_mode=str(cfg.get("resolution_mode", "game_stretched_1080p")),
                    export_mode=str(cfg.get("export_mode", "both")),
                    required_take_names=req_takes,
                    source_archive_path=analysis_ref.source_path,
                    log_cb=self.append_log,
                    progress_cb=lambda f, msg: self.set_stage(0.05 + f * 0.52, f"阶段 1/2 (CS2全屏内录): {msg}"),
                    cancel_event=self.cancel_event,
                )

                self.set_stage(0.57, "阶段 2/2 (后期合成与合并): 正在启动多核并发补帧、连贯配乐混音与显卡硬件压制...")
                outputs = compose_export_pipeline(
                    plans=plans,
                    exact_start_ticks=exact_ticks,
                    output_dir=Path(cfg["output_dir"]),
                    inter_bridges=inter_bridges,
                    inter_node_mode=inter_mode,
                    export_mode=str(cfg.get("export_mode", "both")),
                    capture_fps=int(cfg.get("capture_fps", 60)),
                    resolution_mode=str(cfg.get("resolution_mode", "game_stretched_1080p")),
                    output_crf=int(cfg.get("output_crf", 16)),
                    bgm_mode=str(cfg.get("bgm_mode", "builtin")),
                    custom_bgm_path=str(cfg.get("custom_bgm_path", "")),
                    bgm_volume=float(cfg.get("bgm_volume", 0.80)),
                    bgm_start_mode=str(cfg.get("bgm_start_mode", "auto")),
                    bgm_start_sec=float(cfg.get("bgm_start_sec", 0.0)),
                    hud_corner=str(cfg.get("hud_corner", "bottom_right")),
                    rank_settings=cfg,
                    auto_clean=True,
                    log_cb=self.append_log,
                    progress_cb=lambda f, msg: self.set_stage(0.57 + f * 0.43, f"阶段 2/2 · {msg}"),
                    cancel_event=self.cancel_event,
                )

                files_info = [
                    {"name": p.name, "path": str(p), "size_mb": round(p.stat().st_size / (1024 ** 2), 2)}
                    for p in outputs
                ]
                out_lines = "\n".join(f"• {item['name']} ({item['size_mb']} MB)" for item in files_info)
                self.append_log(f"✅ 全部成片导出完毕！共生成 {len(outputs)} 个视频文件:\n{out_lines}")
                self.set_stage(1.0, f"✅ 成片完成！已导出 {len(outputs)} 个 MP4 文件至 {cfg['output_dir']}")
                with self.lock:
                    self.last_done_modal = {
                        "output_dir": str(cfg["output_dir"]),
                        "files": files_info,
                    }
            except InterruptedError as ie:
                self.append_log(f"[已取消] {ie}")
                self.set_stage(0.0, "任务已手动取消，正在回收临时缓存...")
                clean_temp_cache(keep_extracted_dem=True)
            except Exception as e:
                self.append_log(f"[失败] {e}")
                self.set_stage(0.0, f"任务出错: {e}")
                with self.lock:
                    self.last_error_modal = str(e)
            finally:
                with self.lock:
                    self.busy_kind = ""
                    self.task_start_ts = None

        self.worker_thread = threading.Thread(target=_worker, daemon=True)
        self.worker_thread.start()
        return {"started": True, "count": len(selected_hls)}

    def stop_render(self) -> dict[str, Any]:
        self.cancel_event.set()
        self.append_log("⏹ 正在发送安全停止信号，请稍候...")
        return {"stopping": True}


def create_studio_http_server(controller: StudioStateController) -> ThreadingHTTPServer:
    """Creates a thread-pooled local loopback HTTP server serving `ui/web/*` and `/api/*`."""

    class StudioRequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any):  # noqa: A002
            # Silence stdlib console access logging
            return

        def _send_json(self, status: int, data: dict[str, Any]):
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                pass

        def _send_bytes(self, status: int, content_type: str, raw: bytes, cache_ctrl: str = "no-cache"):
            try:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", cache_ctrl)
                self.end_headers()
                self.wfile.write(raw)
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                pass

        def _check_token(self, parsed_qs: dict[str, list[str]]) -> bool:
            hdr_tok = self.headers.get("X-Studio-Token", "").strip()
            qs_tok = (parsed_qs.get("token") or [""])[0].strip()
            return secrets.compare_digest(hdr_tok or qs_tok, controller.session_token)

        def _read_json_body(self) -> dict[str, Any]:
            clen = int(self.headers.get("Content-Length", "0") or "0")
            if clen <= 0:
                return {}
            body = self.rfile.read(clen)
            return json.loads(body.decode("utf-8"))

        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            route = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)
            controller.last_heartbeat_ts = time.time()

            # Static UI assets
            if route in ("/", "/index.html"):
                html_p = WEB_ASSETS_DIR / "index.html"
                raw_html = html_p.read_text(encoding="utf-8").replace("__STUDIO_SESSION_TOKEN__", controller.session_token)
                self._send_bytes(HTTPStatus.OK, "text/html; charset=utf-8", raw_html.encode("utf-8"))
                return

            if route in ("/styles.css", "/app.js"):
                fp = WEB_ASSETS_DIR / route.lstrip("/")
                if not fp.exists():
                    self._send_bytes(HTTPStatus.NOT_FOUND, "text/plain", b"Not Found")
                    return
                ctype = "text/css; charset=utf-8" if route.endswith(".css") else "application/javascript; charset=utf-8"
                self._send_bytes(HTTPStatus.OK, ctype, fp.read_bytes())
                return

            if route in ("/favicon.ico", "/assets/cs2_icon.ico"):
                ico_p = UI_ASSETS_DIR / "cs2_icon.ico"
                if ico_p.exists():
                    self._send_bytes(HTTPStatus.OK, "image/x-icon", ico_p.read_bytes(), cache_ctrl="max-age=3600")
                else:
                    self._send_bytes(HTTPStatus.NOT_FOUND, "text/plain", b"")
                return

            if route == "/assets/cs2_bg.jpg":
                bg_p = UI_ASSETS_DIR / "cs2_bg.jpg"
                if bg_p.exists():
                    self._send_bytes(HTTPStatus.OK, "image/jpeg", bg_p.read_bytes(), cache_ctrl="max-age=3600")
                else:
                    self._send_bytes(HTTPStatus.NOT_FOUND, "text/plain", b"")
                return

            # Authenticated JSON API GET endpoints
            if not self._check_token(qs):
                self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Invalid session token"})
                return

            try:
                if route == "/api/bootstrap":
                    self._send_json(HTTPStatus.OK, {"ok": True, **controller.get_bootstrap_payload()})
                elif route == "/api/status":
                    since = int((qs.get("since") or ["0"])[0] or "0")
                    self._send_json(HTTPStatus.OK, {"ok": True, **controller.get_live_status(since_seq=since)})
                elif route == "/api/heartbeat":
                    self._send_json(HTTPStatus.OK, {"ok": True, "ts": controller.last_heartbeat_ts})
                elif route == "/api/disk":
                    self._send_json(HTTPStatus.OK, {"ok": True, "disk": controller.get_disk_payload()})
                else:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": f"Unknown endpoint {route}"})
            except Exception as e:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(e)})

        def do_POST(self):
            parsed = urllib.parse.urlsplit(self.path)
            route = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)
            controller.last_heartbeat_ts = time.time()

            if not self._check_token(qs):
                self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Invalid session token"})
                return

            try:
                body = self._read_json_body()
                if route == "/api/shutdown":
                    # Only auto-shutdown on window close if no active CS2/FFmpeg render job is running
                    if not (controller.worker_thread and controller.worker_thread.is_alive()):
                        controller.previewer.stop()
                        controller.shutdown_requested = True
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

                if route == "/api/settings/save":
                    out = controller.update_settings(body.get("settings") or {})
                    if body.get("log_saved"):
                        controller.append_log("✅ 已更新并保存本机 Demo 录像目录与导演配置。")
                    self._send_json(HTTPStatus.OK, {"ok": True, **out})
                elif route == "/api/paths/check":
                    cfg_try = dict(controller.settings)
                    cfg_try.update(body.get("paths") or {})
                    self._send_json(HTTPStatus.OK, {"ok": True, "path_statuses": controller.get_all_path_statuses(cfg_try)})
                elif route == "/api/paths/scan":
                    out = controller.scan_reference_paths(str(body.get("cs2_root", "") or ""))
                    self._send_json(HTTPStatus.OK, {"ok": True, **out})
                elif route == "/api/cache/clean":
                    out = controller.clean_cache()
                    self._send_json(HTTPStatus.OK, {"ok": True, **out})
                elif route == "/api/dialog/pick_demo":
                    out = controller.pick_demo_file(str(body.get("platform_key", "") or ""))
                    self._send_json(HTTPStatus.OK, {"ok": True, **out})
                elif route == "/api/dialog/pick_dir":
                    chosen = controller.pick_directory(
                        title=str(body.get("title", "选择文件夹") or "选择文件夹"),
                        current_dir=str(body.get("current_dir", "") or ""),
                    )
                    self._send_json(HTTPStatus.OK, {"ok": True, "path": chosen})
                elif route == "/api/dialog/pick_bgm":
                    chosen = controller.pick_bgm_file()
                    self._send_json(HTTPStatus.OK, {"ok": True, "path": chosen})
                elif route == "/api/folder/open":
                    kind = str(body.get("kind", "output") or "output")
                    if kind == "music":
                        target_d = MUSIC_LIB_DIR
                    else:
                        raw_d = str(body.get("path") or controller.settings.get("output_dir") or OUTPUTS_DIR).strip()
                        target_d = Path(raw_d) if raw_d else OUTPUTS_DIR
                    target_d.mkdir(parents=True, exist_ok=True)
                    os.startfile(str(target_d))
                    self._send_json(HTTPStatus.OK, {"ok": True, "opened": str(target_d)})
                elif route == "/api/demo/latest":
                    out = controller.find_latest_demo()
                    self._send_json(HTTPStatus.OK, {"ok": True, **out})
                elif route == "/api/demo/parse":
                    out = controller.parse_demo_sync(str(body.get("path", "") or ""))
                    self._send_json(HTTPStatus.OK, {"ok": True, **out})
                elif route == "/api/music/search":
                    out = controller.search_music(str(body.get("query", "") or ""))
                    self._send_json(HTTPStatus.OK, {"ok": True, **out})
                elif route == "/api/music/preview":
                    raw_seek = body.get("start_sec")
                    out = controller.toggle_preview_music(
                        track_id=str(body.get("track_id", "") or ""),
                        local_path=str(body.get("local_path", "") or ""),
                        start_sec=(float(raw_seek) if raw_seek is not None else None),
                    )
                    self._send_json(HTTPStatus.OK, {"ok": True, **out})
                elif route == "/api/music/analyze_bgm":
                    out = controller.analyze_local_bgm(
                        local_path=str(body.get("local_path", "") or ""),
                        est_video_dur=float(body.get("est_video_dur") or 42.0),
                    )
                    self._send_json(HTTPStatus.OK, {"ok": True, **out})
                elif route == "/api/music/download":
                    out = controller.download_music(str(body.get("track_id", "") or ""))
                    self._send_json(HTTPStatus.OK, {"ok": True, **out})
                elif route == "/api/render/start":
                    out = controller.start_render(body)
                    self._send_json(HTTPStatus.OK, {"ok": True, **out})
                elif route == "/api/render/stop":
                    out = controller.stop_render()
                    self._send_json(HTTPStatus.OK, {"ok": True, **out})
                else:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": f"Unknown POST endpoint {route}"})
            except (ValueError, FileNotFoundError, RuntimeError) as e:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(e)})
            except Exception as e:
                traceback.print_exc()
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(e)})

    mimetypes.init()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), StudioRequestHandler)
    httpd.daemon_threads = True
    return httpd


def launch_html5_director_studio():
    """Starts the local Studio backend and opens the GPU-accelerated Edge/Chromium `--app` desktop window."""
    token = secrets.token_urlsafe(24)
    controller = StudioStateController(session_token=token)
    httpd = create_studio_http_server(controller)
    port = httpd.server_address[1]
    app_url = f"http://127.0.0.1:{port}/?token={urllib.parse.quote(token)}"

    srv_thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
    srv_thread.start()

    browser_exe = _discover_app_mode_browser()
    browser_proc: subprocess.Popen | None = None
    profile_dir = CACHE_DIR / "ui_webview_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)

    if browser_exe is not None:
        cmd = [
            str(browser_exe),
            f"--app={app_url}",
            f"--user-data-dir={profile_dir}",
            "--window-size=1440,910",
            "--disable-extensions",
            "--disable-features=Translate,msEdgeSidebarV2,msHubApps,msWelcomePage",
            "--no-first-run",
            "--no-default-browser-check",
        ]
        try:
            browser_proc = subprocess.Popen(cmd, **hidden_subprocess_kwargs())
        except Exception:
            browser_proc = None

    if browser_proc is None:
        webbrowser.open(app_url)

    boot_grace_until = time.time() + 25.0
    try:
        while not controller.shutdown_requested:
            time.sleep(0.35)
            now = time.time()
            is_busy = bool(controller.worker_thread and controller.worker_thread.is_alive())
            if controller.dialog_active or is_busy:
                controller.last_heartbeat_ts = now
                continue

            if browser_proc is not None and browser_proc.poll() is not None and now > (boot_grace_until - 18.0):
                # Give 1.5s grace in case browser handed off to an existing profile window still sending heartbeats
                if now - controller.last_heartbeat_ts > 2.2:
                    break

            if now > boot_grace_until and (now - controller.last_heartbeat_ts) > 12.0:
                break
    finally:
        controller.previewer.stop()
        try:
            httpd.shutdown()
            httpd.server_close()
        except Exception:
            pass
        # Clean transient browser cache logs while preserving small window placement prefs
        for sub_junk in ("Crashpad", "GrShaderCache", "ShaderCache", "BrowserMetrics"):
            jp = profile_dir / sub_junk
            if jp.exists():
                shutil.rmtree(jp, ignore_errors=True)
