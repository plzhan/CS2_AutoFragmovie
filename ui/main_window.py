"""
Modern CS2 Tactical Dark Esports Desktop GUI (CustomTkinter).
Features:
- Authentic Counter-Strike 2 tactical background canvas (CT/AK-47/Glock HUD watermarks, Dust2 silhouette, amber/cyan borders)
- Three-platform support: Steam Official Matchmaking (replays) / 5E Arena / Perfect World Arena + automatic Demo version compatibility check
- Fullscreen-Windowed 4:3 Stretched smooth 60FPS real-time capture default
- Inline Online Royalty-Free Music Search + 1-click Background Preview (winmm) + Download to `<APP_ROOT>/music_library`.
"""

import ctypes
import os
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk
from PIL import Image, ImageEnhance

from core.config import (
    APP_ROOT,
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
    load_settings,
    save_settings,
)
from core.demo_analyzer import MatchAnalysis, MultiKillHighlight, analyze_demo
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
    COLOR_LABEL_TO_ID,
    INTRO_LABEL_TO_MODE,
    INTRO_MODE_LABELS,
    ORDERED_STYLE_IDS,
    STYLE_TEMPLATES,
    DirectorConfig,
)
from core.video_composer import compose_export_pipeline

ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")

BG_DARK = "#090D14"
CARD_BG = "#101724"
CARD_BORDER = "#24344D"
CS2_AMBER_BORDER = "#C88A14"
ITEM_BG = "#151F30"
ITEM_SELECTED_BG = "#1B2E4B"
ACCENT_CYAN = "#00C2FF"
ACCENT_CYAN_HOVER = "#0099CC"
ACCENT_GOLD = "#FFB800"
ACCENT_PURPLE = "#A855F7"
ACCENT_GREEN = "#10B981"
ACCENT_RED = "#EF4444"
TEXT_MAIN = "#F1F5F9"
TEXT_MUTED = "#94A3B8"

EXPORT_MODE_LABELS = {
    "合并为一条总合集 MP4": "merge",
    "分视频独立导出 (每段一个MP4)": "split",
    "同时输出 (独立分片 + 合并总合集)": "both",
}
EXPORT_CODE_TO_LABEL = {v: k for k, v in EXPORT_MODE_LABELS.items()}

PLATFORM_META = {
    "custom": ("常用Demo目录", "custom_demo_dir"),
    "official": ("Steam官匹录像目录", "official_demo_dir"),
    "5e": ("5E对战平台Demo目录", "five_e_demo_dir"),
    "pw": ("完美世界竞技平台Demo目录", "pw_demo_dir"),
}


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


class DemoPathSetupDialog(ctk.CTkToplevel):
    """
    Explicit Demo & CS2 Directory Setup Wizard.
    Guides new GitHub users on first launch (or anytime via '⚙ 路径设置') to explicitly confirm
    their personal Demo folders and CS2 client directory, with optional 1-click reference scan.
    """

    def __init__(self, master: "AutoFragmovieApp", first_run: bool = False):
        super().__init__(master)
        self.app = master
        self.first_run = first_run

        self.title(
            "⚙ 首次使用向导 · 请确认 Demo 录像与 CS2 游戏路径"
            if first_run
            else "⚙ Demo 录像存放目录与 CS2 游戏路径设置"
        )
        self.geometry("820x590")
        self.minsize(760, 560)
        self.configure(fg_color=BG_DARK)
        self.transient(master)
        self.grab_set()
        ico_file = UI_ASSETS_DIR / "cs2_icon.ico"
        if ico_file.exists():
            self.after(120, lambda: self._safe_set_icon(ico_file))

        self._vars: dict[str, tk.StringVar] = {}
        self._status_lbls: dict[str, ctk.CTkLabel] = {}
        self._build_ui()
        self._refresh_all_statuses()

    def _safe_set_icon(self, ico_file: Path):
        try:
            self.iconbitmap(str(ico_file))
        except Exception:
            pass

    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        top = ctk.CTkFrame(self, fg_color=CARD_BG, corner_radius=10, border_width=1, border_color=CS2_AMBER_BORDER)
        top.grid(row=0, column=0, padx=18, pady=(14, 8), sticky="ew")
        hdr_txt = (
            "👋 欢迎使用 CS2 高光自动剪辑器！请先确认你的 Demo 存放路径"
            if self.first_run
            else "⚙ 配置各平台 Demo 录像目录与 CS2 客户端根目录"
        )
        ctk.CTkLabel(top, text=hdr_txt, font=("Microsoft YaHei UI", 16, "bold"), text_color=ACCENT_GOLD).pack(
            anchor="w", padx=16, pady=(10, 3)
        )
        ctk.CTkLabel(
            top,
            text="请手动指定你实际存放比赛 Demo 的文件夹（不玩的平台可留空；也可点左下角「扫描默认路径」自动填入后再核对确认）：",
            font=("Microsoft YaHei UI", 11),
            text_color=TEXT_MUTED,
        ).pack(anchor="w", padx=16, pady=(0, 10))

        body = ctk.CTkScrollableFrame(self, fg_color=CARD_BG, corner_radius=10, border_width=1, border_color=CARD_BORDER)
        body.grid(row=1, column=0, padx=18, pady=4, sticky="nsew")
        body.grid_columnconfigure(0, weight=1)

        fields = [
            (
                "custom_demo_dir",
                "⭐ 个人常用 Demo 文件夹（强烈推荐）",
                "你平时集中存放下载好的 .dem / .zip 比赛录像的任意自定义目录（支持任意盘符）",
                self.app.settings.get("custom_demo_dir", ""),
            ),
            (
                "official_demo_dir",
                "Steam 官方匹配录像目录（官匹）",
                r"通常位于 ...\Counter-Strike Global Offensive\game\csgo\replays",
                self.app.settings.get("official_demo_dir", ""),
            ),
            (
                "five_e_demo_dir",
                "5E 对战平台 Demo 目录",
                r"可在 5E 客户端「设置 -> 录像管理」查看，默认常在 %APPDATA%\5E对战平台\demo",
                self.app.settings.get("five_e_demo_dir", ""),
            ),
            (
                "pw_demo_dir",
                "完美世界竞技平台 Demo 目录",
                r"可在完美平台「设置 -> 录像路径」查看，默认常在 %APPDATA%\Wmpvp\demo",
                self.app.settings.get("pw_demo_dir", ""),
            ),
            (
                "cs2_root",
                "🎮 CS2 游戏客户端根目录（内录必填）",
                r"Steam 库右键 Counter-Strike 2 -> 管理 -> 浏览本地文件（含 game\bin\win64\cs2.exe 的目录）",
                self.app.var_cs2_root.get().strip() or self.app.settings.get("cs2_root", ""),
            ),
        ]

        for idx, (key, title, hint, init_val) in enumerate(fields):
            row_card = ctk.CTkFrame(body, fg_color="#0B101A", corner_radius=8, border_width=1, border_color="#1E2C45")
            row_card.grid(row=idx, column=0, padx=10, pady=5, sticky="ew")
            row_card.grid_columnconfigure(0, weight=1)

            hdr_line = ctk.CTkFrame(row_card, fg_color="transparent")
            hdr_line.grid(row=0, column=0, columnspan=2, padx=12, pady=(7, 1), sticky="ew")
            ctk.CTkLabel(hdr_line, text=title, font=("Microsoft YaHei UI", 12, "bold"), text_color=TEXT_MAIN).pack(side="left")
            st_lbl = ctk.CTkLabel(hdr_line, text="", font=("Microsoft YaHei UI", 11), text_color=TEXT_MUTED)
            st_lbl.pack(side="right")
            self._status_lbls[key] = st_lbl

            ctk.CTkLabel(row_card, text=hint, font=("Microsoft YaHei UI", 10), text_color=TEXT_MUTED).grid(
                row=1, column=0, columnspan=2, padx=12, pady=(0, 3), sticky="w"
            )

            var = tk.StringVar(value=init_val)
            var.trace_add("write", lambda *_, k=key: self._refresh_single_status(k))
            self._vars[key] = var

            ent = ctk.CTkEntry(row_card, textvariable=var, height=28, font=("Microsoft YaHei UI", 11))
            ent.grid(row=2, column=0, padx=(12, 6), pady=(0, 8), sticky="ew")

            ctk.CTkButton(
                row_card,
                text="📂 浏览选择",
                width=94,
                height=28,
                fg_color="#1E293B",
                hover_color="#334155",
                font=("Microsoft YaHei UI", 11),
                command=lambda k=key, t=title: self._pick_dir(k, t),
            ).grid(row=2, column=1, padx=(0, 12), pady=(0, 8))

        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.grid(row=2, column=0, padx=18, pady=(8, 14), sticky="ew")

        ctk.CTkButton(
            foot,
            text="🔍 自动扫描本机常见默认路径填入（供参考）",
            width=260,
            height=34,
            fg_color="#1E293B",
            hover_color="#334155",
            font=("Microsoft YaHei UI", 12),
            command=self._auto_fill_reference_paths,
        ).pack(side="left")

        ctk.CTkButton(
            foot,
            text="✅ 确认并保存路径配置",
            width=180,
            height=34,
            fg_color=ACCENT_GOLD,
            hover_color="#D99B00",
            text_color="#090D14",
            font=("Microsoft YaHei UI", 13, "bold"),
            command=self._save_and_close,
        ).pack(side="right", padx=(8, 0))

        ctk.CTkButton(
            foot,
            text="稍后设置",
            width=96,
            height=34,
            fg_color="#334155",
            hover_color="#475569",
            font=("Microsoft YaHei UI", 12),
            command=self.destroy,
        ).pack(side="right")

    def _pick_dir(self, key: str, title: str):
        cur = self._vars[key].get().strip()
        init_d = cur if (cur and Path(cur).exists()) else str(APP_ROOT)
        chosen = filedialog.askdirectory(title=f"选择 {title}", initialdir=init_d, parent=self)
        if chosen:
            self._vars[key].set(chosen)

    def _refresh_single_status(self, key: str):
        lbl = self._status_lbls.get(key)
        if not lbl:
            return
        raw = self._vars[key].get().strip()
        if not raw:
            lbl.configure(text="⚪ 未设置（可留空）" if key != "cs2_root" else "⚠ 请指定 CS2 根目录", text_color=TEXT_MUTED)
            return
        p = Path(raw)
        try:
            if key == "cs2_root":
                exe = p / "game" / "bin" / "win64" / "cs2.exe"
                if exe.exists():
                    lbl.configure(text="✅ 已识别 cs2.exe", text_color=ACCENT_GREEN)
                else:
                    lbl.configure(text="❌ 未找到 game\\bin\\win64\\cs2.exe", text_color=ACCENT_RED)
                return
            if p.exists() and p.is_dir():
                cnt = _count_demos_in_dir(p)
                lbl.configure(text=f"✅ 目录有效（当前含 {cnt} 个录像文件）", text_color=ACCENT_GREEN)
            else:
                lbl.configure(text="❌ 该目录不存在", text_color=ACCENT_RED)
        except OSError:
            lbl.configure(text="⚠ 当前无权限读取该路径", text_color=ACCENT_GOLD)

    def _refresh_all_statuses(self):
        for k in self._vars:
            self._refresh_single_status(k)

    def _auto_fill_reference_paths(self):
        cs2_cur = self._vars["cs2_root"].get().strip()
        c_root = Path(cs2_cur) if (cs2_cur and Path(cs2_cur).exists()) else discover_cs2_root()
        if c_root and not cs2_cur:
            self._vars["cs2_root"].set(str(c_root))

        detected = auto_detect_platform_demo_dirs(c_root)
        key_map = {
            "official": "official_demo_dir",
            "5e": "five_e_demo_dir",
            "pw": "pw_demo_dir",
        }
        filled = 0
        for short_k, setting_k in key_map.items():
            dp = detected.get(short_k)
            if dp and not self._vars[setting_k].get().strip():
                self._vars[setting_k].set(str(dp))
                filled += 1
        self._refresh_all_statuses()
        messagebox.showinfo(
            "扫描完成",
            f"已将本机探测到的默认路径填入空白栏（新填入 {filled} 项）。\n请核对是否为你的真实录像保存目录，确认无误后点击「✅ 确认并保存路径配置」。",
            parent=self,
        )

    def _save_and_close(self):
        cs2_val = self._vars["cs2_root"].get().strip()
        if cs2_val and not (Path(cs2_val) / "game" / "bin" / "win64" / "cs2.exe").exists():
            if not messagebox.askyesno(
                "CS2 路径核对",
                "当前填写的 CS2 根目录下未找到 game\\bin\\win64\\cs2.exe，录制时将无法启动游戏。\n仍要暂时保存吗？",
                parent=self,
            ):
                return

        for k, var in self._vars.items():
            self.app.settings[k] = var.get().strip()
        self.app.settings["paths_confirmed"] = True
        save_settings(self.app.settings)

        if cs2_val:
            self.app.var_cs2_root.set(cs2_val)
            self.app.client_patch = detect_cs2_client_patch(Path(cs2_val))
        self.app.platform_dirs = get_effective_demo_dirs(self.app.settings)
        self.app._append_log("✅ 已更新并保存本机 Demo 录像目录与 CS2 客户端路径配置。")
        self.destroy()


class AutoFragmovieApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        enforce_workspace_temp()
        self.settings = load_settings()
        self.platform_dirs = get_effective_demo_dirs(self.settings)
        self.game_vid_cfg = detect_cs2_video_config()
        c_root_init = Path(self.settings["cs2_root"]) if self.settings.get("cs2_root") else None
        self.client_patch = detect_cs2_client_patch(c_root_init)
        self.previewer = WinmmAudioPreviewer()

        gw, gh, ga = self.game_vid_cfg["width"], self.game_vid_cfg["height"], self.game_vid_cfg["aspect_label"]
        self.res_label_to_code = {
            f"原生全屏 {ga} 拉伸满屏录制 ({gw}×{gh} ➔ 1920×1080 实战观感)": "game_stretched_1080p",
            f"原生全屏 {ga} 录制 · 保持 {gw}×{gh} 原始像素比例导出": "game_native",
            "原生全屏 16:9 高清录制与导出 (1920×1080)": "force_1080p",
        }
        self.res_code_to_label = {v: k for k, v in self.res_label_to_code.items()}

        self.analysis: MatchAnalysis | None = None
        self.filtered_highlights: list[MultiKillHighlight] = []
        self.check_vars: dict[str, tk.BooleanVar] = {}
        self.online_tracks: list[OnlineTrack] = []
        self._track_label_map: dict[str, OnlineTrack] = {}
        self.worker_thread: threading.Thread | None = None
        self.cancel_event = threading.Event()
        self._bg_pil: Image.Image | None = None
        self._bg_resize_after_id: str | None = None
        self._task_start_ts: float | None = None
        self._applying_template_ui: bool = False
        self._style_buttons: dict[str, ctk.CTkButton] = {}
        self._card_cam_labels: list[tuple[MultiKillHighlight, bool, ctk.CTkLabel]] = []
        self.active_style_id: str = str(self.settings.get("style_id", "classic_tactical") or "classic_tactical")
        if self.active_style_id not in STYLE_TEMPLATES:
            self.active_style_id = "classic_tactical"

        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("CS2.AutoFragmovie.Studio.2.0")
        except Exception:
            pass

        self.title("CS2 高光自动剪辑器 v2.0 // DIRECTOR STUDIO · 7大电影风格与模块化镜头工作台 (官匹 · 5E · 完美)")
        self.geometry("1380x900")
        self.minsize(1200, 800)
        self.configure(fg_color=BG_DARK)
        ico_file = UI_ASSETS_DIR / "cs2_icon.ico"
        if ico_file.exists():
            try:
                self.iconbitmap(str(ico_file))
            except Exception:
                pass

        self._setup_cs2_background()
        self._build_layout()
        self.refresh_disk_meter()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        # Prompt new users on first launch to explicitly confirm their Demo & CS2 paths!
        if not self.settings.get("paths_confirmed", False):
            self.after(280, lambda: self._open_path_setup_dialog(first_run=True))

    # ------------------------------------------------------------------
    # CS2 Tactical Wallpaper Backdrop
    # ------------------------------------------------------------------
    def _setup_cs2_background(self):
        bg_file = UI_ASSETS_DIR / "cs2_bg.jpg"
        if bg_file.exists():
            try:
                img = Image.open(bg_file).convert("RGB")
                # Subtle contrast & brightness tuning so left CT operator & right AK/Glock silhouettes shine cleanly!
                img = ImageEnhance.Brightness(img).enhance(1.08)
                self._bg_pil = img
                self.lbl_bg = ctk.CTkLabel(self, text="", fg_color=BG_DARK)
                self.lbl_bg.place(x=0, y=0, relwidth=1, relheight=1)
                self._refresh_bg_image(1320, 860)
                self.bind("<Configure>", self._on_window_resize)
            except Exception:
                self._bg_pil = None

    def _on_window_resize(self, event):
        if event.widget is not self or self._bg_pil is None:
            return
        w, h = max(800, event.width), max(600, event.height)
        if self._bg_resize_after_id:
            self.after_cancel(self._bg_resize_after_id)
        self._bg_resize_after_id = self.after(90, lambda: self._refresh_bg_image(w, h))

    def _refresh_bg_image(self, w: int, h: int):
        if self._bg_pil is None:
            return
        resized = self._bg_pil.resize((w, h), Image.Resampling.BILINEAR)
        ctk_img = ctk.CTkImage(light_image=resized, dark_image=resized, size=(w, h))
        self.lbl_bg.configure(image=ctk_img)
        self.lbl_bg._image_ref = ctk_img

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _build_layout(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        # Side padding (54px) exposes the CS2 CT Operator (left) & AK-47/Glock-18 tactical HUD artwork (right)!
        side_pad = 54

        # 1. Top CS2 Tactical Header + 8GB Workspace Quota Meter
        header = ctk.CTkFrame(
            self,
            fg_color=CARD_BG,
            corner_radius=10,
            border_width=1,
            border_color=CS2_AMBER_BORDER,
        )
        header.grid(row=0, column=0, padx=side_pad, pady=(12, 5), sticky="ew")
        header.grid_columnconfigure(1, weight=1)

        title_box = ctk.CTkFrame(header, fg_color="transparent")
        title_box.grid(row=0, column=0, padx=16, pady=9, sticky="w")
        ctk.CTkLabel(
            title_box,
            text="⌖ CS2 高光自动剪辑器",
            font=("Microsoft YaHei UI", 21, "bold"),
            text_color=ACCENT_GOLD,
        ).pack(side="left")
        ctk.CTkLabel(
            title_box,
            text=" DIRECTOR v2.0 ",
            corner_radius=5,
            fg_color="#261D0A",
            text_color=ACCENT_GOLD,
            font=("Consolas", 11, "bold"),
        ).pack(side="left", padx=(8, 4), pady=(2, 0))
        ver_tag = f"CS2 v{self.client_patch['patch_str']}" if self.client_patch.get("patch_str") else "CS2"
        ctk.CTkLabel(
            title_box,
            text=f" [ {ver_tag} · 官匹/5E/完美 ] ",
            font=("Microsoft YaHei UI", 12, "bold"),
            text_color=ACCENT_CYAN,
        ).pack(side="left", padx=(2, 4), pady=(2, 0))

        init_prof = STYLE_TEMPLATES[self.active_style_id]
        self.lbl_header_style = ctk.CTkLabel(
            title_box,
            text=f"  当前模板: {init_prof.short_btn_label}  ",
            corner_radius=6,
            fg_color="#162235",
            text_color=init_prof.accent_hex,
            font=("Microsoft YaHei UI", 11, "bold"),
        )
        self.lbl_header_style.pack(side="left", padx=(4, 0), pady=(2, 0))

        quota_box = ctk.CTkFrame(header, fg_color="transparent")
        quota_box.grid(row=0, column=2, padx=14, pady=8, sticky="e")

        self.lbl_quota = ctk.CTkLabel(
            quota_box,
            text="工作区配额: 计算中...",
            font=("Microsoft YaHei UI", 12),
            text_color=TEXT_MUTED,
        )
        self.lbl_quota.grid(row=0, column=0, padx=(0, 10))

        self.prog_quota = ctk.CTkProgressBar(quota_box, width=140, height=10, progress_color=ACCENT_GREEN)
        self.prog_quota.grid(row=0, column=1, padx=(0, 10))
        self.prog_quota.set(0.02)

        ctk.CTkButton(
            quota_box,
            text="🧹 清理缓存",
            width=90,
            height=28,
            fg_color="#1E293B",
            hover_color="#334155",
            font=("Microsoft YaHei UI", 12),
            command=self._on_clean_cache_clicked,
        ).grid(row=0, column=2)

        # 2. Demo Input Bar (Official / 5E / Perfect World)
        demo_bar = ctk.CTkFrame(self, fg_color=CARD_BG, corner_radius=10, border_width=1, border_color=CARD_BORDER)
        demo_bar.grid(row=1, column=0, padx=side_pad, pady=5, sticky="ew")
        demo_bar.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            demo_bar,
            text="🎯 录像源 Demo:",
            font=("Microsoft YaHei UI", 13, "bold"),
            text_color=TEXT_MAIN,
        ).grid(row=0, column=0, padx=(14, 8), pady=9)

        self.var_demo_path = tk.StringVar(value="")
        self.ent_demo = ctk.CTkEntry(
            demo_bar,
            textvariable=self.var_demo_path,
            placeholder_text="选择 官匹 / 5E / 完美 Demo 文件（支持 .dem / .zip / .gz / .dem.gz / .bz2）...",
            height=33,
            font=("Microsoft YaHei UI", 12),
        )
        self.ent_demo.grid(row=0, column=1, padx=4, pady=9, sticky="ew")

        btn_frame = ctk.CTkFrame(demo_bar, fg_color="transparent")
        btn_frame.grid(row=0, column=2, padx=(4, 12), pady=7)

        ctk.CTkButton(
            btn_frame,
            text="📂 选择文件",
            width=88,
            height=33,
            fg_color=ACCENT_GOLD,
            hover_color="#D99B00",
            text_color="#090D14",
            font=("Microsoft YaHei UI", 12, "bold"),
            command=lambda: self._browse_demo(None),
        ).pack(side="left", padx=2)

        for lbl_txt, key in (("常用目录", "custom"), ("官匹目录", "official"), ("5E目录", "5e"), ("完美目录", "pw")):
            ctk.CTkButton(
                btn_frame,
                text=lbl_txt,
                width=72,
                height=33,
                fg_color="#1E293B",
                hover_color="#334155",
                font=("Microsoft YaHei UI", 11),
                command=lambda k=key: self._browse_platform_demo(k),
            ).pack(side="left", padx=2)

        ctk.CTkButton(
            btn_frame,
            text="⚙ 路径设置",
            width=84,
            height=33,
            fg_color="#27364F",
            hover_color="#3B4F73",
            text_color=ACCENT_GOLD,
            font=("Microsoft YaHei UI", 11, "bold"),
            command=lambda: self._open_path_setup_dialog(first_run=False),
        ).pack(side="left", padx=2)

        ctk.CTkButton(
            btn_frame,
            text="⚡ 载入最新对局",
            width=114,
            height=33,
            fg_color="#0F766E",
            hover_color="#0D9488",
            font=("Microsoft YaHei UI", 12, "bold"),
            command=self._load_latest_platform_demo,
        ).pack(side="left", padx=(3, 0))

        # 3. Main Workspace
        workspace = ctk.CTkFrame(self, fg_color=BG_DARK, corner_radius=0)
        workspace.grid(row=2, column=0, padx=side_pad, pady=5, sticky="nsew")
        workspace.grid_columnconfigure(0, weight=3)
        workspace.grid_columnconfigure(1, weight=2)
        workspace.grid_rowconfigure(0, weight=1)

        self._build_left_highlight_panel(workspace)
        self._build_right_settings_panel(workspace)

        # 4. Bottom Tactical Execution Dock
        bottom = ctk.CTkFrame(self, fg_color=CARD_BG, corner_radius=10, border_width=1, border_color=CARD_BORDER)
        bottom.grid(row=3, column=0, padx=side_pad, pady=(5, 12), sticky="ew")
        bottom.grid_columnconfigure(0, weight=1)

        status_row = ctk.CTkFrame(bottom, fg_color="transparent")
        status_row.grid(row=0, column=0, columnspan=2, padx=14, pady=(7, 3), sticky="ew")
        status_row.grid_columnconfigure(0, weight=1)

        self.lbl_stage = ctk.CTkLabel(
            status_row,
            text="就绪：请导入 官匹 / 5E / 完美 Demo，自动识别全部 3杀/4杀/5杀 并以原生全屏 4:3 拉伸流畅录制。",
            font=("Microsoft YaHei UI", 12, "bold"),
            text_color=ACCENT_CYAN,
            anchor="w",
        )
        self.lbl_stage.grid(row=0, column=0, sticky="ew", padx=(0, 10))

        self.lbl_pct = ctk.CTkLabel(
            status_row,
            text="0.0%  |  待命",
            font=("Consolas", 12, "bold"),
            text_color=ACCENT_GOLD,
            anchor="e",
        )
        self.lbl_pct.grid(row=0, column=1, sticky="e")

        self.prog_task = ctk.CTkProgressBar(status_row, height=12, progress_color=ACCENT_GOLD)
        self.prog_task.grid(row=1, column=0, columnspan=2, pady=(4, 2), sticky="ew")
        self.prog_task.set(0.0)

        self.txt_log = ctk.CTkTextbox(
            bottom,
            height=96,
            fg_color="#070A0F",
            text_color="#CBD5E1",
            font=("Consolas", 11),
            corner_radius=6,
            border_width=1,
            border_color="#1B2638",
        )
        self.txt_log.grid(row=1, column=0, padx=(14, 8), pady=(2, 9), sticky="ew")
        self._append_log(
            f"系统就绪：CS2客户端版本 v{self.client_patch.get('patch_str') or '未知'} | "
            f"默认全屏窗口 {self.game_vid_cfg['aspect_label']} ({self.game_vid_cfg['width']}×{self.game_vid_cfg['height']}) 拉伸流畅录制。"
        )

        action_col = ctk.CTkFrame(bottom, fg_color="transparent")
        action_col.grid(row=1, column=1, padx=(4, 14), pady=(2, 9), sticky="ns")

        self.btn_start = ctk.CTkButton(
            action_col,
            text="🎬 开始全屏拉伸内录与剪辑",
            width=218,
            height=52,
            fg_color=ACCENT_GOLD,
            hover_color="#D99B00",
            text_color="#090D14",
            font=("Microsoft YaHei UI", 14, "bold"),
            command=self._on_start_render,
        )
        self.btn_start.pack(pady=(0, 6))

        self.btn_stop = ctk.CTkButton(
            action_col,
            text="⏹ 停止当前任务",
            width=218,
            height=32,
            fg_color="#334155",
            hover_color=ACCENT_RED,
            font=("Microsoft YaHei UI", 12, "bold"),
            state="disabled",
            command=self._on_stop_render,
        )
        self.btn_stop.pack()

    def _build_left_highlight_panel(self, parent):
        left = ctk.CTkFrame(parent, fg_color=CARD_BG, corner_radius=10, border_width=1, border_color=CARD_BORDER)
        left.grid(row=0, column=0, padx=(0, 6), sticky="nsew")
        left.grid_columnconfigure(0, weight=1)
        left.grid_rowconfigure(3, weight=1)

        top_row = ctk.CTkFrame(left, fg_color="transparent")
        top_row.grid(row=0, column=0, padx=14, pady=(9, 3), sticky="ew")
        ctk.CTkLabel(
            top_row,
            text="☠ 3杀及以上 (3K / 4K / 5K ACE) 战术高光库",
            font=("Microsoft YaHei UI", 15, "bold"),
            text_color=TEXT_MAIN,
        ).pack(side="left")

        self.lbl_match_info = ctk.CTkLabel(
            top_row,
            text="尚未载入 Demo",
            font=("Microsoft YaHei UI", 12, "bold"),
            text_color=ACCENT_GOLD,
        )
        self.lbl_match_info.pack(side="right")

        filter_row = ctk.CTkFrame(left, fg_color="#0B101A", corner_radius=8, border_width=1, border_color="#1A253A")
        filter_row.grid(row=1, column=0, padx=14, pady=4, sticky="ew")

        ctk.CTkLabel(filter_row, text="玩家筛选:", font=("Microsoft YaHei UI", 12), text_color=TEXT_MUTED).pack(
            side="left", padx=(10, 4), pady=6
        )
        self.var_player_filter = tk.StringVar(value="全部玩家 (全场 3K+)")
        self.cmb_player = ctk.CTkOptionMenu(
            filter_row,
            variable=self.var_player_filter,
            values=["全部玩家 (全场 3K+)"],
            width=235,
            height=28,
            fg_color="#1E293B",
            button_color="#334155",
            font=("Microsoft YaHei UI", 12),
            command=lambda _: self._apply_highlight_filters(),
        )
        self.cmb_player.pack(side="left", padx=4, pady=6)

        ctk.CTkLabel(filter_row, text="回合范围:", font=("Microsoft YaHei UI", 12), text_color=TEXT_MUTED).pack(
            side="left", padx=(10, 4), pady=6
        )
        self.var_round_filter = tk.StringVar(value="全局 (整场所有 3K+ 回合)")
        self.cmb_round = ctk.CTkOptionMenu(
            filter_row,
            variable=self.var_round_filter,
            values=["全局 (整场所有 3K+ 回合)"],
            width=195,
            height=28,
            fg_color="#1E293B",
            button_color="#334155",
            font=("Microsoft YaHei UI", 12),
            command=lambda _: self._apply_highlight_filters(),
        )
        self.cmb_round.pack(side="left", padx=4, pady=6)

        sel_bar = ctk.CTkFrame(left, fg_color="transparent")
        sel_bar.grid(row=2, column=0, padx=14, pady=(2, 4), sticky="ew")

        for txt, mode in (
            ("全选当前列表", "all"),
            ("仅选五杀 ACE", "5k"),
            ("仅选最高分 TOP1", "top1"),
            ("清空勾选", "none"),
        ):
            ctk.CTkButton(
                sel_bar,
                text=txt,
                width=106,
                height=26,
                fg_color="#1E293B",
                hover_color="#334155",
                font=("Microsoft YaHei UI", 11),
                command=lambda m=mode: self._quick_select(m),
            ).pack(side="left", padx=(0, 6))

        self.lbl_sel_count = ctk.CTkLabel(
            sel_bar,
            text="已勾选 0 段",
            font=("Microsoft YaHei UI", 12, "bold"),
            text_color=ACCENT_GOLD,
        )
        self.lbl_sel_count.pack(side="right")

        self.scroll_hl = ctk.CTkScrollableFrame(left, fg_color="#0A0E17", corner_radius=8)
        self.scroll_hl.grid(row=3, column=0, padx=14, pady=(2, 10), sticky="nsew")
        self.scroll_hl.grid_columnconfigure(0, weight=1)

        self.lbl_empty_hint = ctk.CTkLabel(
            self.scroll_hl,
            text="\n\n⌖ COUNTER-STRIKE 2 TACTICAL ANALYZER\n\n点击上方「选择文件」或「⚡ 载入最新对局」\n3~5 秒自动解析 官匹 / 5E / 完美 全场 3杀·4杀·5杀 与移步换境路线",
            font=("Microsoft YaHei UI", 13),
            text_color=TEXT_MUTED,
            justify="center",
        )
        self.lbl_empty_hint.grid(row=0, column=0, pady=42)

    def _build_right_settings_panel(self, parent):
        right = ctk.CTkScrollableFrame(
            parent,
            fg_color=CARD_BG,
            corner_radius=10,
            border_width=1,
            border_color=CARD_BORDER,
        )
        right.grid(row=0, column=1, padx=(6, 0), sticky="nsew")
        right.grid_columnconfigure(0, weight=1)

        hdr_row = ctk.CTkFrame(right, fg_color="transparent")
        hdr_row.grid(row=0, column=0, padx=14, pady=(8, 4), sticky="ew")
        ctk.CTkLabel(
            hdr_row,
            text="🎬 战术导演风格工作台 & 在线曲库",
            font=("Microsoft YaHei UI", 15, "bold"),
            text_color=ACCENT_GOLD,
        ).pack(side="left")
        ctk.CTkLabel(
            hdr_row,
            text="7大模板一键套用 · 镜头元素可自由微调",
            font=("Microsoft YaHei UI", 11),
            text_color=TEXT_MUTED,
        ).pack(side="right", pady=(2, 0))

        # ==================================================================
        # Section 1: 7 Cinematic Style Templates (One-Click Visual Deck)
        # ==================================================================
        sec_style = self._make_section(right, 1, "1. 电影级剪辑风格模板库（一键套用预设 · 共 7 种风格）")

        grid_row1 = ctk.CTkFrame(sec_style, fg_color="transparent")
        grid_row1.pack(fill="x", padx=10, pady=(4, 3))
        for col_i in range(4):
            grid_row1.grid_columnconfigure(col_i, weight=1)

        grid_row2 = ctk.CTkFrame(sec_style, fg_color="transparent")
        grid_row2.pack(fill="x", padx=10, pady=(0, 6))
        for col_i in range(3):
            grid_row2.grid_columnconfigure(col_i, weight=1)

        self._style_buttons.clear()
        for idx_s, sid in enumerate(ORDERED_STYLE_IDS):
            prof = STYLE_TEMPLATES[sid]
            row_parent = grid_row1 if idx_s < 4 else grid_row2
            col_pos = idx_s if idx_s < 4 else (idx_s - 4)
            btn = ctk.CTkButton(
                row_parent,
                text=prof.short_btn_label,
                height=30,
                corner_radius=6,
                fg_color="#162032",
                hover_color="#243552",
                border_width=1,
                border_color="#2B3D5B",
                text_color=TEXT_MAIN,
                font=("Microsoft YaHei UI", 11, "bold"),
                command=lambda s_key=sid: self._on_select_style_template(s_key, apply_preset_values=True),
            )
            btn.grid(row=0, column=col_pos, padx=2, pady=1, sticky="ew")
            self._style_buttons[sid] = btn

        # Style Blueprint Info Card
        self.frm_style_blueprint = ctk.CTkFrame(
            sec_style,
            fg_color="#0E1624",
            corner_radius=7,
            border_width=1,
            border_color=ACCENT_CYAN,
        )
        self.frm_style_blueprint.pack(fill="x", padx=10, pady=(0, 8))

        bp_top = ctk.CTkFrame(self.frm_style_blueprint, fg_color="transparent")
        bp_top.pack(fill="x", padx=10, pady=(6, 2))

        self.lbl_style_title = ctk.CTkLabel(
            bp_top,
            text="",
            font=("Microsoft YaHei UI", 12, "bold"),
            text_color=ACCENT_GOLD,
        )
        self.lbl_style_title.pack(side="left")

        self.lbl_style_badge = ctk.CTkLabel(
            bp_top,
            text="",
            corner_radius=4,
            fg_color="#1B2A44",
            text_color=ACCENT_CYAN,
            font=("Microsoft YaHei UI", 10, "bold"),
        )
        self.lbl_style_badge.pack(side="left", padx=(6, 0))

        self.btn_reset_style = ctk.CTkButton(
            bp_top,
            text="↺ 恢复默认参数",
            width=86,
            height=22,
            fg_color="#1E293B",
            hover_color="#334155",
            font=("Microsoft YaHei UI", 10),
            command=lambda: self._on_select_style_template(self.active_style_id, apply_preset_values=True),
        )
        self.btn_reset_style.pack(side="right", padx=(4, 0))

        self.btn_style_bgm = ctk.CTkButton(
            bp_top,
            text="♪ 搜推荐战歌",
            width=84,
            height=22,
            fg_color="#0F766E",
            hover_color="#0D9488",
            font=("Microsoft YaHei UI", 10, "bold"),
            command=self._on_search_recommended_style_bgm,
        )
        self.btn_style_bgm.pack(side="right")

        self.lbl_style_desc = ctk.CTkLabel(
            self.frm_style_blueprint,
            text="",
            font=("Microsoft YaHei UI", 11),
            text_color="#CBD5E1",
            justify="left",
            anchor="w",
            wraplength=435,
        )
        self.lbl_style_desc.pack(fill="x", padx=10, pady=(1, 2))

        self.lbl_style_recipe = ctk.CTkLabel(
            self.frm_style_blueprint,
            text="",
            font=("Microsoft YaHei UI", 10, "bold"),
            text_color=ACCENT_CYAN,
            justify="left",
            anchor="w",
            wraplength=435,
        )
        self.lbl_style_recipe.pack(fill="x", padx=10, pady=(0, 7))

        # ==================================================================
        # Section 2: Composable Shot-Strategy Elements (Modular Parameters)
        # ==================================================================
        sec_mod = self._make_section(right, 2, "2. 镜头策略元素组合矩阵（模板自动配置 · 可自由开关微调）")

        intro_row = ctk.CTkFrame(sec_mod, fg_color="transparent")
        intro_row.pack(fill="x", padx=12, pady=(4, 4))
        ctk.CTkLabel(
            intro_row,
            text="开场镜头:",
            width=64,
            anchor="w",
            font=("Microsoft YaHei UI", 11, "bold"),
            text_color=TEXT_MUTED,
        ).pack(side="left")

        init_intro_code = self.settings.get("intro_mode", STYLE_TEMPLATES[self.active_style_id].intro_mode)
        self.var_intro_mode = tk.StringVar(
            value=INTRO_MODE_LABELS.get(init_intro_code, INTRO_MODE_LABELS["orbit_120"])
        )
        self.cmb_intro_mode = ctk.CTkOptionMenu(
            intro_row,
            variable=self.var_intro_mode,
            values=list(INTRO_MODE_LABELS.values()),
            height=27,
            fg_color="#1E293B",
            button_color="#334155",
            font=("Microsoft YaHei UI", 11),
            command=lambda _: self._on_modular_element_tweaked(),
        )
        self.cmb_intro_mode.pack(side="left", fill="x", expand=True)

        # 2x3 Orthogonal Camera Element Switches
        sw_grid = ctk.CTkFrame(sec_mod, fg_color="#0E1523", corner_radius=6, border_width=1, border_color="#1B2840")
        sw_grid.pack(fill="x", padx=12, pady=(2, 5))
        sw_grid.grid_columnconfigure(0, weight=1)
        sw_grid.grid_columnconfigure(1, weight=1)

        base_dcfg = DirectorConfig.from_settings(self.settings)
        self.var_mvp_showcase = tk.BooleanVar(value=base_dcfg.enable_mvp_showcase)
        self.var_duel_3p = tk.BooleanVar(value=base_dcfg.enable_duel_3p)
        self.var_global_overview = tk.BooleanVar(value=base_dcfg.enable_global_overview)
        self.var_enemy_pov = tk.BooleanVar(value=base_dcfg.enable_enemy_pov)
        self.var_3d_cam = tk.BooleanVar(value=base_dcfg.enable_inter_bridge)
        self.var_outro_pullback = tk.BooleanVar(value=base_dcfg.enable_outro_pullback)

        switch_specs = [
            (0, 0, "🏆 全场最佳仰拍+后侧铭牌", self.var_mvp_showcase, ACCENT_GOLD),
            (0, 1, "⚔️ 对枪过程第三视角同框", self.var_duel_3p, "#F97316"),
            (1, 0, "🦅 交火全局战场态势俯瞰", self.var_global_overview, ACCENT_CYAN),
            (1, 1, "👁 穿插敌方受击第一视角", self.var_enemy_pov, ACCENT_CYAN),
            (2, 0, "🌐 跨多杀 3D 移步换境", self.var_3d_cam, ACCENT_GREEN),
            (2, 1, "🌅 终章高空拉升+黑屏淡出", self.var_outro_pullback, ACCENT_PURPLE),
        ]
        for r_i, c_i, sw_txt, sw_var, sw_col in switch_specs:
            ctk.CTkSwitch(
                sw_grid,
                text=sw_txt,
                variable=sw_var,
                progress_color=sw_col,
                font=("Microsoft YaHei UI", 11),
                command=self._on_modular_element_tweaked,
            ).grid(row=r_i, column=c_i, padx=8, pady=5, sticky="w")

        grade_row = ctk.CTkFrame(sec_mod, fg_color="transparent")
        grade_row.pack(fill="x", padx=12, pady=(2, 4))
        ctk.CTkLabel(
            grade_row,
            text="电影调色:",
            width=64,
            anchor="w",
            font=("Microsoft YaHei UI", 11, "bold"),
            text_color=TEXT_MUTED,
        ).pack(side="left")
        self.var_color_grade = tk.StringVar(
            value=COLOR_GRADE_LABELS.get(base_dcfg.color_grade_id, COLOR_GRADE_LABELS["classic_vivid"])
        )
        ctk.CTkOptionMenu(
            grade_row,
            variable=self.var_color_grade,
            values=list(COLOR_GRADE_LABELS.values()),
            height=27,
            fg_color="#1E293B",
            button_color="#334155",
            font=("Microsoft YaHei UI", 11),
            command=lambda _: self._on_modular_element_tweaked(),
        ).pack(side="left", fill="x", expand=True)

        sl_row = ctk.CTkFrame(sec_mod, fg_color="transparent")
        sl_row.pack(fill="x", padx=12, pady=(1, 1))
        ctk.CTkLabel(sl_row, text="爆头慢放倍率:", font=("Microsoft YaHei UI", 11), text_color=TEXT_MUTED).pack(side="left")
        init_slow = float(base_dcfg.slowmo_factor)
        self.lbl_slow_val = ctk.CTkLabel(
            sl_row,
            text=self._fmt_slow_text(init_slow),
            font=("Microsoft YaHei UI", 11, "bold"),
            text_color=ACCENT_GOLD,
        )
        self.lbl_slow_val.pack(side="right")

        self.var_slowmo = tk.DoubleVar(value=init_slow)
        ctk.CTkSlider(
            sec_mod,
            from_=0.35,
            to=1.00,
            number_of_steps=13,
            variable=self.var_slowmo,
            progress_color=ACCENT_CYAN,
            command=lambda v: (
                self.lbl_slow_val.configure(text=self._fmt_slow_text(float(v))),
                self._on_modular_element_tweaked(),
            ),
        ).pack(fill="x", padx=12, pady=(1, 7))

        # ==================================================================
        # Section 3: Export Mode, Fullscreen 4:3 Stretched Resolution & FPS
        # ==================================================================
        sec1 = self._make_section(right, 3, "3. 导出合集模式、原生全屏 4:3 拉伸画幅 & 帧率")
        default_exp_lbl = EXPORT_CODE_TO_LABEL.get(self.settings.get("export_mode", "both"), "同时输出 (独立分片 + 合并总合集)")
        self.var_export_mode = tk.StringVar(value=default_exp_lbl)
        ctk.CTkOptionMenu(
            sec1,
            variable=self.var_export_mode,
            values=list(EXPORT_MODE_LABELS.keys()),
            height=28,
            fg_color="#1E293B",
            button_color=ACCENT_CYAN,
            button_hover_color=ACCENT_CYAN_HOVER,
            font=("Microsoft YaHei UI", 12, "bold"),
        ).pack(fill="x", padx=12, pady=(4, 4))

        default_res_lbl = self.res_code_to_label.get(
            self.settings.get("resolution_mode", "game_stretched_1080p"),
            next(iter(self.res_label_to_code.keys())),
        )
        self.var_res_mode = tk.StringVar(value=default_res_lbl)
        ctk.CTkOptionMenu(
            sec1,
            variable=self.var_res_mode,
            values=list(self.res_label_to_code.keys()),
            height=28,
            fg_color="#1E293B",
            button_color="#334155",
            font=("Microsoft YaHei UI", 11),
        ).pack(fill="x", padx=12, pady=(0, 5))

        fps_row = ctk.CTkFrame(sec1, fg_color="transparent")
        fps_row.pack(fill="x", padx=12, pady=(0, 7))
        ctk.CTkLabel(fps_row, text="CS2 录制流畅度:", font=("Microsoft YaHei UI", 11), text_color=TEXT_MUTED).pack(side="left")
        init_fps = "120 FPS 超采" if int(self.settings.get("capture_fps", 60)) >= 100 else "60 FPS 流畅推荐"
        self.var_fps_mode = tk.StringVar(value=init_fps)
        ctk.CTkSegmentedButton(
            fps_row,
            values=["60 FPS 流畅推荐", "120 FPS 超采"],
            variable=self.var_fps_mode,
            selected_color=ACCENT_CYAN,
            font=("Microsoft YaHei UI", 11),
        ).pack(side="right")

        # ==================================================================
        # Section 4: Audio + Online Free Music Search / Preview / Download
        # ==================================================================
        sec3 = self._make_section(right, 4, "4. 配乐踩点 & 联网免费搜歌试听下载")

        init_bgm_lbl = "使用本地/已下载音乐踩点" if self.settings.get("bgm_mode") == "custom" else "内置808战歌+残局心跳"
        self.var_bgm_mode = tk.StringVar(value=init_bgm_lbl)
        ctk.CTkSegmentedButton(
            sec3,
            values=["内置808战歌+残局心跳", "使用本地/已下载音乐踩点"],
            variable=self.var_bgm_mode,
            selected_color=ACCENT_CYAN,
            font=("Microsoft YaHei UI", 11, "bold"),
        ).pack(fill="x", padx=12, pady=(4, 5))

        # Online Search Row (No extra popup window — clean inline search, preview, and download!)
        search_row = ctk.CTkFrame(sec3, fg_color="transparent")
        search_row.pack(fill="x", padx=12, pady=(2, 3))
        self.var_music_query = tk.StringVar(value="phonk")
        ent_q = ctk.CTkEntry(
            search_row,
            textvariable=self.var_music_query,
            placeholder_text="搜免版权战歌: phonk / dark trap / rock / dnb ...",
            height=28,
            font=("Microsoft YaHei UI", 11),
        )
        ent_q.pack(side="left", fill="x", expand=True, padx=(0, 5))
        ent_q.bind("<Return>", lambda _: self._on_search_music())

        self.btn_search_music = ctk.CTkButton(
            search_row,
            text="🔍 联网搜歌",
            width=86,
            height=28,
            fg_color=ACCENT_CYAN,
            hover_color=ACCENT_CYAN_HOVER,
            text_color="#041019",
            font=("Microsoft YaHei UI", 11, "bold"),
            command=self._on_search_music,
        )
        self.btn_search_music.pack(side="right")

        # Quick Fragmovie Genre Chips
        tags_row = ctk.CTkFrame(sec3, fg_color="transparent")
        tags_row.pack(fill="x", padx=12, pady=(0, 4))
        ctk.CTkLabel(tags_row, text="热门风格:", font=("Microsoft YaHei UI", 10), text_color=TEXT_MUTED).pack(side="left", padx=(0, 4))
        for lbl_kw, search_kw in (
            ("Phonk", "phonk"),
            ("高燃踩点", "高燃"),
            ("Dark Trap", "dark trap"),
            ("Cyberpunk", "cyberpunk"),
            ("DnB", "drum and bass"),
        ):
            ctk.CTkButton(
                tags_row,
                text=lbl_kw,
                width=52,
                height=22,
                fg_color="#1B2538",
                hover_color="#2D3E5E",
                font=("Microsoft YaHei UI", 10),
                command=lambda q=search_kw: self._quick_music_tag(q),
            ).pack(side="left", padx=2)

        # Result Dropdown + Preview (试听) + Download to Local Material (下载当素材)
        res_row = ctk.CTkFrame(sec3, fg_color="transparent")
        res_row.pack(fill="x", padx=12, pady=(1, 5))
        self.var_online_track = tk.StringVar(value="先点上方「🔍 联网搜歌」获取免版权曲目...")
        self.cmb_online_tracks = ctk.CTkOptionMenu(
            res_row,
            variable=self.var_online_track,
            values=["先点上方「🔍 联网搜歌」获取免版权曲目..."],
            height=28,
            fg_color="#1E293B",
            button_color="#334155",
            font=("Microsoft YaHei UI", 11),
        )
        self.cmb_online_tracks.pack(fill="x", pady=(0, 4))

        act_music_row = ctk.CTkFrame(sec3, fg_color="transparent")
        act_music_row.pack(fill="x", padx=12, pady=(0, 6))
        self.btn_preview_music = ctk.CTkButton(
            act_music_row,
            text="▶ 试听选中曲目",
            width=112,
            height=27,
            fg_color="#1E293B",
            hover_color="#334155",
            font=("Microsoft YaHei UI", 11, "bold"),
            command=self._on_toggle_preview_music,
        )
        self.btn_preview_music.pack(side="left", padx=(0, 5))

        self.btn_dl_music = ctk.CTkButton(
            act_music_row,
            text="⬇ 下载到本地并设为BGM",
            height=27,
            fg_color="#0F766E",
            hover_color="#0D9488",
            font=("Microsoft YaHei UI", 11, "bold"),
            command=self._on_download_music_material,
        )
        self.btn_dl_music.pack(side="left", fill="x", expand=True, padx=(0, 5))

        ctk.CTkButton(
            act_music_row,
            text="📂 素材库",
            width=72,
            height=27,
            fg_color="#1E293B",
            hover_color="#334155",
            font=("Microsoft YaHei UI", 11),
            command=self._open_music_library,
        ).pack(side="right")

        # Active Local BGM File Row
        bgm_pick = ctk.CTkFrame(sec3, fg_color="transparent")
        bgm_pick.pack(fill="x", padx=12, pady=(0, 5))
        self.var_bgm_path = tk.StringVar(value=self.settings.get("custom_bgm_path", ""))
        ctk.CTkEntry(
            bgm_pick,
            textvariable=self.var_bgm_path,
            placeholder_text="当前本地 BGM 素材路径（可联网下载自动填入，或手动选本地 MP3/WAV）...",
            height=27,
            font=("Microsoft YaHei UI", 11),
        ).pack(side="left", fill="x", expand=True, padx=(0, 5))
        ctk.CTkButton(
            bgm_pick,
            text="选本地文件",
            width=78,
            height=27,
            fg_color="#1E293B",
            hover_color="#334155",
            font=("Microsoft YaHei UI", 11),
            command=self._browse_bgm,
        ).pack(side="right")

        vol_row = ctk.CTkFrame(sec3, fg_color="transparent")
        vol_row.pack(fill="x", padx=12, pady=(0, 2))
        ctk.CTkLabel(vol_row, text="配乐混音音量:", font=("Microsoft YaHei UI", 11), text_color=TEXT_MUTED).pack(side="left")
        init_vol = float(self.settings.get("bgm_volume", 0.80))
        self.lbl_vol_val = ctk.CTkLabel(
            vol_row,
            text=f"{int(round(init_vol * 100))}%",
            font=("Microsoft YaHei UI", 11, "bold"),
            text_color=ACCENT_CYAN,
        )
        self.lbl_vol_val.pack(side="right")
        self.var_bgm_vol = tk.DoubleVar(value=init_vol)
        ctk.CTkSlider(
            sec3,
            from_=0.0,
            to=1.20,
            number_of_steps=24,
            variable=self.var_bgm_vol,
            progress_color=ACCENT_CYAN,
            command=lambda v: self.lbl_vol_val.configure(text=f"{int(round(float(v) * 100))}%"),
        ).pack(fill="x", padx=12, pady=(1, 8))

        # Section 5: Game, Demo & Output Paths (Any Drive Supported)
        sec4 = self._make_section(right, 5, "5. 游戏与成品输出路径（支持任意磁盘目录）")

        cs2_row = ctk.CTkFrame(sec4, fg_color="transparent")
        cs2_row.pack(fill="x", padx=12, pady=(4, 3))
        ctk.CTkLabel(cs2_row, text="CS2目录:", width=62, anchor="w", font=("Microsoft YaHei UI", 11), text_color=TEXT_MUTED).pack(side="left")
        self.var_cs2_root = tk.StringVar(value=self.settings.get("cs2_root", ""))
        ctk.CTkEntry(cs2_row, textvariable=self.var_cs2_root, height=26, font=("Microsoft YaHei UI", 11)).pack(
            side="left", fill="x", expand=True, padx=4
        )
        ctk.CTkButton(
            cs2_row, text="浏览", width=50, height=26, fg_color="#1E293B", font=("Microsoft YaHei UI", 11), command=self._browse_cs2_root
        ).pack(side="right")

        out_row = ctk.CTkFrame(sec4, fg_color="transparent")
        out_row.pack(fill="x", padx=12, pady=(3, 4))
        ctk.CTkLabel(out_row, text="成品目录:", width=62, anchor="w", font=("Microsoft YaHei UI", 11), text_color=TEXT_MUTED).pack(side="left")
        self.var_output_dir = tk.StringVar(value=self.settings.get("output_dir", str(OUTPUTS_DIR)))
        ctk.CTkEntry(out_row, textvariable=self.var_output_dir, height=26, font=("Microsoft YaHei UI", 11)).pack(
            side="left", fill="x", expand=True, padx=4
        )
        ctk.CTkButton(
            out_row,
            text="📂 打开",
            width=64,
            height=26,
            fg_color="#0F766E",
            hover_color="#0D9488",
            font=("Microsoft YaHei UI", 11, "bold"),
            command=self._open_output_folder,
        ).pack(side="right")

        ctk.CTkButton(
            sec4,
            text="⚙ 配置各平台 Demo 录像存放路径 (常用 / 官匹 / 5E / 完美)",
            height=27,
            fg_color="#1E293B",
            hover_color="#334155",
            text_color=ACCENT_GOLD,
            font=("Microsoft YaHei UI", 11),
            command=lambda: self._open_path_setup_dialog(first_run=False),
        ).pack(fill="x", padx=12, pady=(2, 8))

        # Sync initial Style Blueprint card state (keeping any previously saved custom toggles)
        self._on_select_style_template(self.active_style_id, apply_preset_values=False)

    def _build_current_director_config(self) -> DirectorConfig:
        dcfg = DirectorConfig.from_style_template(self.active_style_id)
        dcfg.intro_mode = INTRO_LABEL_TO_MODE.get(self.var_intro_mode.get(), dcfg.intro_mode)
        dcfg.enable_mvp_showcase = bool(self.var_mvp_showcase.get())
        dcfg.enable_duel_3p = bool(self.var_duel_3p.get())
        dcfg.max_duel_3p_per_round = max(1, dcfg.profile.max_duel_3p_per_round) if dcfg.enable_duel_3p else 0
        dcfg.enable_global_overview = bool(self.var_global_overview.get())
        dcfg.enable_enemy_pov = bool(self.var_enemy_pov.get())
        dcfg.enable_inter_bridge = bool(self.var_3d_cam.get())
        dcfg.enable_outro_pullback = bool(self.var_outro_pullback.get())
        dcfg.color_grade_id = COLOR_LABEL_TO_ID.get(self.var_color_grade.get(), dcfg.color_grade_id)
        dcfg.slowmo_factor = round(float(self.var_slowmo.get()), 2)
        return dcfg

    def _is_modified_from_template(self, dcfg: DirectorConfig) -> bool:
        prof = STYLE_TEMPLATES[self.active_style_id]
        return (
            dcfg.intro_mode != prof.intro_mode
            or dcfg.enable_mvp_showcase != prof.enable_mvp_showcase
            or dcfg.enable_duel_3p != prof.enable_duel_3p
            or dcfg.enable_global_overview != prof.enable_global_overview
            or dcfg.enable_enemy_pov != prof.enable_enemy_pov
            or dcfg.enable_inter_bridge != prof.enable_inter_bridge
            or dcfg.enable_outro_pullback != prof.enable_outro_pullback
            or dcfg.color_grade_id != prof.color_grade_id
            or abs(dcfg.slowmo_factor - prof.default_slowmo) > 0.02
        )

    def _on_select_style_template(self, style_id: str, apply_preset_values: bool = True):
        if style_id not in STYLE_TEMPLATES:
            style_id = "classic_tactical"
        self.active_style_id = style_id
        prof = STYLE_TEMPLATES[style_id]

        if apply_preset_values:
            self._applying_template_ui = True
            try:
                self.var_intro_mode.set(INTRO_MODE_LABELS.get(prof.intro_mode, INTRO_MODE_LABELS["orbit_120"]))
                self.var_mvp_showcase.set(prof.enable_mvp_showcase)
                self.var_duel_3p.set(prof.enable_duel_3p)
                self.var_global_overview.set(prof.enable_global_overview)
                self.var_enemy_pov.set(prof.enable_enemy_pov)
                self.var_3d_cam.set(prof.enable_inter_bridge)
                self.var_outro_pullback.set(prof.enable_outro_pullback)
                self.var_color_grade.set(COLOR_GRADE_LABELS.get(prof.color_grade_id, COLOR_GRADE_LABELS["classic_vivid"]))
                self.var_slowmo.set(prof.default_slowmo)
                self.lbl_slow_val.configure(text=self._fmt_slow_text(prof.default_slowmo))
            finally:
                self._applying_template_ui = False

        self._refresh_style_blueprint_ui()
        self._refresh_highlight_card_previews()

    def _on_modular_element_tweaked(self):
        if self._applying_template_ui:
            return
        self._refresh_style_blueprint_ui()
        self._refresh_highlight_card_previews()

    def _refresh_style_blueprint_ui(self):
        prof = STYLE_TEMPLATES[self.active_style_id]
        dcfg = self._build_current_director_config()
        modified = self._is_modified_from_template(dcfg)

        for sid, btn in self._style_buttons.items():
            s_prof = STYLE_TEMPLATES[sid]
            if sid == self.active_style_id:
                btn.configure(
                    fg_color="#1D2F4D",
                    border_width=2,
                    border_color=s_prof.accent_hex,
                    text_color=s_prof.accent_hex,
                )
            else:
                btn.configure(
                    fg_color="#141D2E",
                    border_width=1,
                    border_color="#263650",
                    text_color=TEXT_MAIN,
                )

        self.frm_style_blueprint.configure(border_color=prof.accent_hex)
        self.lbl_style_title.configure(text=prof.title_cn, text_color=prof.accent_hex)
        badge_txt = f" ✨ 已自定义微调 " if modified else f" {prof.badge} "
        self.lbl_style_badge.configure(
            text=badge_txt,
            text_color=ACCENT_GOLD if modified else prof.accent_hex,
        )
        self.lbl_style_desc.configure(text=prof.tagline)
        self.lbl_style_recipe.configure(text=f"镜头流水线: {prof.recipe_chain}")
        if hasattr(self, "lbl_header_style"):
            suffix = " (自定义)" if modified else ""
            self.lbl_header_style.configure(
                text=f"  当前模板: {prof.short_btn_label}{suffix}  ",
                text_color=prof.accent_hex,
            )

    def _on_search_recommended_style_bgm(self):
        prof = STYLE_TEMPLATES[self.active_style_id]
        self._quick_music_tag(prof.recommended_bgm_query)

    def _refresh_highlight_card_previews(self):
        if not self._card_cam_labels:
            return
        dcfg = self._build_current_director_config()
        for hl, is_top, lbl in self._card_cam_labels:
            try:
                if lbl.winfo_exists():
                    lbl.configure(text=self._format_highlight_card_line2(hl, dcfg, is_top))
            except Exception:
                pass

    @staticmethod
    def _format_highlight_card_line2(hl: MultiKillHighlight, dcfg: DirectorConfig, is_top: bool) -> str:
        route = " ➔ ".join([k["callout"] for k in hl.kills if k["callout"]]) or "多点位正面交锋"
        cam_preview = preview_highlight_camera_tags(hl, dcfg, is_match_mvp=is_top)
        duel_avail = sum(1 for k in hl.kills if qualifies_for_duel_3p(k))
        epov_avail = sum(1 for k in hl.kills if qualifies_for_enemy_pov(k))
        telemetry_tag = f"可调度机位[3P对枪:{duel_avail} | 敌POV:{epov_avail}]"
        return f"标签: {hl.badge_title}  |  路线: {route}  |  当前运镜: [{cam_preview}]  |  {telemetry_tag}  |  评分: {int(hl.score)}"

    def _make_section(self, parent, row: int, title: str):
        box = ctk.CTkFrame(parent, fg_color="#0B101A", corner_radius=8, border_width=1, border_color="#1E2C45")
        box.grid(row=row, column=0, padx=12, pady=4, sticky="ew")
        ctk.CTkLabel(
            box,
            text=title,
            font=("Microsoft YaHei UI", 12, "bold"),
            text_color=ACCENT_CYAN,
        ).pack(anchor="w", padx=12, pady=(6, 2))
        return box

    @staticmethod
    def _fmt_slow_text(val: float) -> str:
        if val >= 0.96:
            return "1.00x (原速无慢放)"
        return f"{val:.2f}x 子弹时间"

    # ------------------------------------------------------------------
    # Online Free Music Search, Preview & Download Handlers
    # ------------------------------------------------------------------
    def _quick_music_tag(self, keyword: str):
        self.var_music_query.set(keyword)
        self._on_search_music()

    def _on_search_music(self):
        q = self.var_music_query.get().strip() or "phonk"
        self.btn_search_music.configure(state="disabled", text="搜索中...")

        def _worker():
            try:
                tracks = search_online_tracks(q, limit=32)
                self.after(0, lambda: self._populate_online_tracks(q, tracks))
            except Exception as e:
                self._append_log(f"[音乐搜索失败] {e}")
                self.after(0, lambda err=str(e): messagebox.showwarning("联网搜歌提示", err))
            finally:
                self.after(0, lambda: self.btn_search_music.configure(state="normal", text="🔍 联网搜歌"))

        threading.Thread(target=_worker, daemon=True).start()

    def _populate_online_tracks(self, query: str, tracks: list[OnlineTrack]):
        self.online_tracks = tracks
        self._track_label_map.clear()
        if not tracks:
            self.cmb_online_tracks.configure(values=["未搜到匹配曲目，请换个英文关键词如 phonk / trap"])
            self.var_online_track.set("未搜到匹配曲目，请换个英文关键词如 phonk / trap")
            self._append_log(f"[在线曲库] 关键词 '{query}' 未找到可免费流式下载的曲目。")
            return

        labels = []
        for idx, tr in enumerate(tracks, 1):
            lbl = f"{idx:02d}. {tr.display_label}"
            labels.append(lbl)
            self._track_label_map[lbl] = tr
        self.cmb_online_tracks.configure(values=labels)
        self.var_online_track.set(labels[0])
        self._append_log(f"[在线曲库] 搜索 '{query}' 成功返回 {len(tracks)} 首免版权曲目，可点击「▶ 试听」或「⬇ 下载」。")

    def _on_toggle_preview_music(self):
        if self.previewer.is_playing:
            self.previewer.stop()
            self.btn_preview_music.configure(text="▶ 试听选中曲目", fg_color="#1E293B")
            return

        tr = self._track_label_map.get(self.var_online_track.get())
        if not tr:
            # Also allow previewing currently selected local BGM file if no online track searched yet!
            local_p = Path(self.var_bgm_path.get().strip()) if self.var_bgm_path.get().strip() else None
            if local_p and local_p.exists():
                try:
                    self.previewer.play_file(local_p)
                    self.btn_preview_music.configure(text="⏹ 停止试听", fg_color=ACCENT_RED)
                except Exception as e:
                    messagebox.showwarning("试听失败", str(e))
                return
            messagebox.showinfo("提示", "请先点击「🔍 联网搜歌」选择一首曲目，或在下方选择一个本地音乐文件。")
            return

        self.btn_preview_music.configure(state="disabled", text="缓冲中...")

        def _worker():
            try:
                # Download ~420 KB preview buffer (~20-25s of MP3) in ~0.15s on domestic CDN for instant playback!
                pfile = download_online_track(tr, save_to_library=False, max_bytes=420_000)

                def _start_play():
                    try:
                        self.previewer.play_file(pfile)
                        self.btn_preview_music.configure(state="normal", text="⏹ 停止试听", fg_color=ACCENT_RED)
                        self._append_log(f"♪ 正在后台极速试听 ({tr.source_badge}): {tr.title} — {tr.artist}")
                    except Exception as err:
                        self.btn_preview_music.configure(state="normal", text="▶ 试听选中曲目", fg_color="#1E293B")
                        messagebox.showwarning("试听播放失败", str(err))

                self.after(0, _start_play)
            except Exception as e:
                self._append_log(f"[试听失败] {e}")
                self.after(
                    0,
                    lambda err=str(e): (
                        self.btn_preview_music.configure(state="normal", text="▶ 试听选中曲目", fg_color="#1E293B"),
                        messagebox.showwarning("试听提示", err),
                    ),
                )

        threading.Thread(target=_worker, daemon=True).start()

    def _on_download_music_material(self):
        tr = self._track_label_map.get(self.var_online_track.get())
        if not tr:
            messagebox.showinfo("提示", "请先点击「🔍 联网搜歌」并在下拉框中选择要下载的曲目。")
            return

        self.btn_dl_music.configure(state="disabled", text="正在下载至本地素材库...")

        def _worker():
            try:
                saved_mp3 = download_online_track(tr, save_to_library=True, max_bytes=None, log_cb=self._append_log)

                def _apply():
                    self.var_bgm_path.set(str(saved_mp3))
                    self.var_bgm_mode.set("使用本地/已下载音乐踩点")
                    self.refresh_disk_meter()
                    self._append_log(f"✅ 已保存至本地音乐素材库并设为当前 BGM: {saved_mp3}")

                self.after(0, _apply)
            except Exception as e:
                self._append_log(f"[下载失败] {e}")
                self.after(0, lambda err=str(e): messagebox.showerror("音乐下载失败", err))
            finally:
                self.after(0, lambda: self.btn_dl_music.configure(state="normal", text="⬇ 下载到本地并设为BGM"))

        threading.Thread(target=_worker, daemon=True).start()

    def _open_music_library(self):
        MUSIC_LIB_DIR.mkdir(parents=True, exist_ok=True)
        os.startfile(str(MUSIC_LIB_DIR))

    # ------------------------------------------------------------------
    # Logging & Disk Meter
    # ------------------------------------------------------------------
    def _append_log(self, msg: str):
        def _do():
            self.txt_log.insert("end", msg + "\n")
            self.txt_log.see("end")

        self.after(0, _do)

    def _set_stage(self, frac: float | None, text: str):
        def _do():
            self.lbl_stage.configure(text=text)
            if frac is not None:
                clamped = max(0.0, min(1.0, frac))
                self.prog_task.set(clamped)
                if self._task_start_ts is not None:
                    el = max(0, int(time.time() - self._task_start_ts))
                    self.lbl_pct.configure(text=f"{clamped * 100:5.1f}%  |  已耗时 {el // 60:02d}:{el % 60:02d}")
                else:
                    self.lbl_pct.configure(text=f"{clamped * 100:5.1f}%" if clamped > 0 else "0.0%  |  待命")

        self.after(0, _do)

    def refresh_disk_meter(self):
        rep = get_disk_usage_report()
        used_gb = rep["total_bytes"] / (1024 ** 3)
        bud_gb = rep["budget_bytes"] / (1024 ** 3)
        free_gb = rep["disk_free_bytes"] / (1024 ** 3)
        drv = rep.get("drive_label") or "本地"
        ratio = min(1.0, rep["total_bytes"] / max(1, rep["budget_bytes"]))
        color = ACCENT_GREEN if ratio < 0.70 else (ACCENT_GOLD if ratio < 0.90 else ACCENT_RED)
        self.lbl_quota.configure(text=f"工作区占用 ({drv}): {used_gb:.2f} / {bud_gb:.2f} GB (磁盘剩余 {free_gb:.1f} GB)")
        self.prog_quota.configure(progress_color=color)
        self.prog_quota.set(max(0.02, ratio))

    def _on_clean_cache_clicked(self):
        if self.worker_thread and self.worker_thread.is_alive():
            messagebox.showwarning("任务运行中", "请等待当前录制/剪辑任务完成后再清理临时缓存。")
            return
        self.previewer.stop()
        self.btn_preview_music.configure(text="▶ 试听选中曲目", fg_color="#1E293B")
        clean_temp_cache(keep_extracted_dem=False)
        self.refresh_disk_meter()
        self._append_log(f"已清空 {APP_ROOT / 'cache'} 下的所有临时解压与中间录制缓存（音乐素材库与成品保留）。")

    # ------------------------------------------------------------------
    # Demo Path Setup & Browsing
    # ------------------------------------------------------------------
    def _open_path_setup_dialog(self, first_run: bool = False):
        DemoPathSetupDialog(self, first_run=first_run)

    def _browse_platform_demo(self, key: str):
        self.platform_dirs = get_effective_demo_dirs(self.settings)
        pdir = self.platform_dirs.get(key)
        if pdir and pdir.exists():
            self._browse_demo(pdir)
            return

        plat_cn, setting_field = PLATFORM_META.get(key, ("该平台Demo目录", "custom_demo_dir"))
        if messagebox.askyesno(
            "请指定 Demo 存放目录",
            f"尚未配置【{plat_cn}】（或先前配置的文件夹不存在）。\n\n是否现在手动选择并保存【{plat_cn}】？",
        ):
            chosen = filedialog.askdirectory(title=f"选择 {plat_cn}", initialdir=str(APP_ROOT))
            if chosen:
                self.settings[setting_field] = chosen
                self.settings["paths_confirmed"] = True
                save_settings(self.settings)
                self.platform_dirs = get_effective_demo_dirs(self.settings)
                self._append_log(f"✅ 已保存【{plat_cn}】: {chosen}")
                self._browse_demo(Path(chosen))

    def _browse_demo(self, init_dir: Path | None):
        fallback_dir = self.platform_dirs.get("custom") or APP_ROOT
        start_dir = str(init_dir) if (init_dir and init_dir.exists()) else str(fallback_dir)
        fpath = filedialog.askopenfilename(
            title="选择 官匹 / 5E / 完美世界竞技平台 Demo 文件",
            initialdir=start_dir,
            filetypes=[
                ("CS2 Demo 及压缩包", "*.dem *.zip *.gz *.bz2"),
                ("所有文件", "*.*"),
            ],
        )
        if fpath:
            self.var_demo_path.set(fpath)
            self._start_parse_demo(Path(fpath))

    def _load_latest_platform_demo(self):
        self.platform_dirs = get_effective_demo_dirs(self.settings)
        configured_dirs = [p for p in self.platform_dirs.values() if p and p.exists()]
        if not configured_dirs:
            if messagebox.askyesno(
                "请先确认 Demo 存放目录",
                "你尚未配置任何 Demo 存放目录（常用目录 / 官匹 / 5E / 完美）。\n\n是否现在打开「⚙ 路径设置」指定你的 Demo 文件夹？",
            ):
                self._open_path_setup_dialog(first_run=False)
            return

        candidates: list[Path] = []
        valid_suffixes = (".dem", ".zip", ".gz", ".bz2")
        for pdir in configured_dirs:
            try:
                for f in pdir.iterdir():
                    if f.is_file() and f.name.lower().endswith(valid_suffixes) and not f.name.lower().endswith(".dem.info"):
                        if f.name.lower() == "auto_stage.dem":
                            continue
                        candidates.append(f)
            except OSError:
                continue
        if not candidates:
            messagebox.showinfo(
                "已配置目录中暂无录像",
                "在你已配置的 Demo 目录中暂未找到 .dem / .zip / .gz / .bz2 录像文件。\n请点击「📂 选择文件」直接指定录像，或在「⚙ 路径设置」中核对目录。",
            )
            return
        newest = max(candidates, key=lambda p: p.stat().st_mtime)
        self.var_demo_path.set(str(newest))
        self._start_parse_demo(newest)

    def _start_parse_demo(self, demo_file: Path):
        if self.worker_thread and self.worker_thread.is_alive():
            messagebox.showwarning("繁忙", "当前有任务正在执行，请稍候。")
            return

        self.btn_start.configure(state="disabled")
        self._set_stage(0.15, f"正在解析录像: {demo_file.name} ...")

        def _worker():
            try:
                res = analyze_demo(demo_file, log_cb=self._append_log)
                self.after(0, lambda: self._on_demo_parsed(res))
            except Exception as e:
                self._append_log(f"[错误] 解析失败: {e}")
                self._set_stage(0.0, f"解析失败: {e}")
                self.after(0, lambda err=str(e): messagebox.showerror("Demo 解析失败", err))
            finally:
                self._task_start_ts = None
                self.after(0, lambda: self.btn_start.configure(state="normal"))
                self.after(0, self.refresh_disk_meter)

        self.worker_thread = threading.Thread(target=_worker, daemon=True)
        self.worker_thread.start()

    def _on_demo_parsed(self, res: MatchAnalysis):
        self.analysis = res
        ver_str = f"v{res.demo_patch_version}" if res.demo_patch_version else "未知版本"
        warn_badge = " ⚠旧版协议" if res.version_warning else ""
        self.lbl_match_info.configure(
            text=f"[{res.platform} · {ver_str}{warn_badge}] {res.map_display} · 共{res.total_rounds}局 · {len(res.highlights)}段3K+",
            text_color=ACCENT_RED if res.version_warning else ACCENT_GOLD,
        )

        p_values = ["全部玩家 (全场 3K+)"]
        self._player_label_to_sid: dict[str, str] = {}
        for p in res.players:
            lbl = f"{p.display_name}  [{p.multikill_total}段3K+ | {p.kills}K/{p.deaths}D {p.hs_percent:.0f}%HS]"
            p_values.append(lbl)
            self._player_label_to_sid[lbl] = p.steamid
        self.cmb_player.configure(values=p_values)
        self.var_player_filter.set(p_values[0])

        rounds_with_3k = sorted({h.round_num for h in res.highlights})
        r_values = ["全局 (整场所有 3K+ 回合)"]
        self._round_label_to_num: dict[str, int] = {}
        for rn in rounds_with_3k:
            cnt = sum(1 for h in res.highlights if h.round_num == rn)
            rlbl = f"第 {rn:02d} 回合 (当局 {cnt} 段 3K+)"
            r_values.append(rlbl)
            self._round_label_to_num[rlbl] = rn
        self.cmb_round.configure(values=r_values)
        self.var_round_filter.set(r_values[0])

        self._apply_highlight_filters(default_select="top_or_all")

        if res.version_warning:
            self._set_stage(1.0, res.version_warning)
            messagebox.showwarning("录像与客户端版本跨代提示", res.version_warning)
        else:
            self._set_stage(1.0, f"解析就绪：共找到 {len(res.highlights)} 段 3杀及以上高光，版本与当前 CS2 客户端完全兼容！")

    def _apply_highlight_filters(self, default_select: str = "keep"):
        for w in self.scroll_hl.winfo_children():
            w.destroy()

        if not self.analysis or not self.analysis.highlights:
            ctk.CTkLabel(
                self.scroll_hl,
                text="\n该场录像中未检出 3杀及以上 (3K+) 回合。",
                font=("Microsoft YaHei UI", 13),
                text_color=TEXT_MUTED,
            ).grid(row=0, column=0, pady=30)
            self.filtered_highlights = []
            self._update_selected_counter()
            return

        sel_sid = getattr(self, "_player_label_to_sid", {}).get(self.var_player_filter.get())
        sel_rnd = getattr(self, "_round_label_to_num", {}).get(self.var_round_filter.get())

        filtered = []
        for h in self.analysis.highlights:
            if sel_sid and h.player_steamid != sel_sid:
                continue
            if sel_rnd and h.round_num != sel_rnd:
                continue
            filtered.append(h)

        self.filtered_highlights = filtered
        if not filtered:
            ctk.CTkLabel(
                self.scroll_hl,
                text="\n当前筛选条件下没有 3杀及以上 (3K+) 片段，请切换玩家或回合范围。",
                font=("Microsoft YaHei UI", 13),
                text_color=TEXT_MUTED,
            ).grid(row=0, column=0, pady=30)
            self._update_selected_counter()
            return

        top_id = max(filtered, key=lambda x: x.score).highlight_id
        old_states = {k: v.get() for k, v in self.check_vars.items()}
        self.check_vars.clear()
        self._card_cam_labels.clear()

        for row_idx, hl in enumerate(filtered):
            is_top = hl.highlight_id == top_id
            if default_select == "top_or_all":
                init_val = (hl.kill_count >= 5) or is_top
            else:
                init_val = old_states.get(hl.highlight_id, False)

            bvar = tk.BooleanVar(value=init_val)
            self.check_vars[hl.highlight_id] = bvar
            self._create_highlight_card(row_idx, hl, bvar, is_top=is_top)

        self._update_selected_counter()

    def _create_highlight_card(self, row_idx: int, hl: MultiKillHighlight, bvar: tk.BooleanVar, is_top: bool = False):
        tier_color = ACCENT_GOLD if hl.kill_count >= 5 else (ACCENT_PURPLE if hl.kill_count == 4 else ACCENT_CYAN)
        tier_text = "★ 五杀 ACE" if hl.kill_count >= 5 else ("◆ 四杀 4K" if hl.kill_count == 4 else "● 三杀 3K")

        card = ctk.CTkFrame(
            self.scroll_hl,
            fg_color=ITEM_SELECTED_BG if bvar.get() else ITEM_BG,
            corner_radius=8,
            border_width=1,
            border_color=tier_color if bvar.get() else "#26334D",
        )
        card.grid(row=row_idx, column=0, padx=4, pady=4, sticky="ew")
        card.grid_columnconfigure(2, weight=1)

        def _on_toggle():
            on = bvar.get()
            card.configure(
                fg_color=ITEM_SELECTED_BG if on else ITEM_BG,
                border_color=tier_color if on else "#26334D",
            )
            self._update_selected_counter()

        chk = ctk.CTkCheckBox(
            card,
            text="",
            width=24,
            variable=bvar,
            fg_color=ACCENT_GOLD,
            checkmark_color="#090D14",
            command=_on_toggle,
        )
        chk.grid(row=0, column=0, rowspan=2, padx=(12, 4), pady=10)

        badge = ctk.CTkLabel(
            card,
            text=tier_text,
            width=88,
            height=28,
            corner_radius=6,
            fg_color="#090D14",
            text_color=tier_color,
            font=("Microsoft YaHei UI", 12, "bold"),
        )
        badge.grid(row=0, column=1, rowspan=2, padx=6, pady=10)

        wpns = "/".join(fmt_weapon(w) for w in hl.weapons)
        r_label = f"第 {hl.round_num:02d} 回合{' (手枪局)' if hl.is_pistol_round else ''}"
        mvp_flag = "  🏆全场最佳候选" if is_top else ""
        line1 = f"{r_label}{mvp_flag}   |   玩家: {hl.player_name} [{hl.team_side}]   |   武器: {wpns}   |   爆头: {hl.hs_rate_str}"
        ctk.CTkLabel(
            card,
            text=line1,
            font=("Microsoft YaHei UI", 13, "bold"),
            text_color=ACCENT_GOLD if is_top else TEXT_MAIN,
            anchor="w",
        ).grid(row=0, column=2, padx=8, pady=(8, 1), sticky="ew")

        dcfg = self._build_current_director_config()
        line2 = self._format_highlight_card_line2(hl, dcfg, is_top)
        lbl_l2 = ctk.CTkLabel(
            card,
            text=line2,
            font=("Microsoft YaHei UI", 11),
            text_color=TEXT_MUTED,
            anchor="w",
        )
        lbl_l2.grid(row=1, column=2, padx=8, pady=(0, 8), sticky="ew")
        self._card_cam_labels.append((hl, is_top, lbl_l2))

    def _quick_select(self, mode: str):
        if not self.filtered_highlights:
            return
        top_id = max(self.filtered_highlights, key=lambda x: x.score).highlight_id
        for hl in self.filtered_highlights:
            bv = self.check_vars.get(hl.highlight_id)
            if not bv:
                continue
            if mode == "all":
                bv.set(True)
            elif mode == "none":
                bv.set(False)
            elif mode == "5k":
                bv.set(hl.kill_count >= 5)
            elif mode == "top1":
                bv.set(hl.highlight_id == top_id)
        self._apply_highlight_filters(default_select="keep")

    def _update_selected_counter(self):
        cnt = sum(1 for v in self.check_vars.values() if v.get())
        self.lbl_sel_count.configure(text=f"已勾选 {cnt} 段高光")

    # ------------------------------------------------------------------
    # Settings Pickers
    # ------------------------------------------------------------------
    def _browse_bgm(self):
        init_d = str(MUSIC_LIB_DIR) if MUSIC_LIB_DIR.exists() else str(APP_ROOT)
        fpath = filedialog.askopenfilename(
            title="选择本地或已下载的背景音乐文件",
            initialdir=init_d,
            filetypes=[("音频文件", "*.mp3 *.wav *.flac *.m4a *.ogg *.aac"), ("所有文件", "*.*")],
        )
        if fpath:
            self.var_bgm_path.set(fpath)
            self.var_bgm_mode.set("使用本地/已下载音乐踩点")

    def _browse_cs2_root(self):
        d = filedialog.askdirectory(title="选择 Counter-Strike Global Offensive 根目录")
        if d:
            self.var_cs2_root.set(d)

    def _open_output_folder(self):
        out_p = Path(self.var_output_dir.get().strip() or str(OUTPUTS_DIR))
        out_p.mkdir(parents=True, exist_ok=True)
        os.startfile(str(out_p))

    def _collect_and_save_settings(self) -> dict:
        out_dir = Path(self.var_output_dir.get().strip() or str(OUTPUTS_DIR))
        dcfg = self._build_current_director_config()
        cfg = dict(self.settings)
        cfg.update({
            "cs2_root": self.var_cs2_root.get().strip(),
            "output_dir": str(out_dir),
            "export_mode": EXPORT_MODE_LABELS.get(self.var_export_mode.get(), "both"),
            "resolution_mode": self.res_label_to_code.get(self.var_res_mode.get(), "game_stretched_1080p"),
            "style_id": dcfg.style_id,
            "intro_mode": dcfg.intro_mode,
            "enable_mvp_showcase": dcfg.enable_mvp_showcase,
            "enable_duel_3p": dcfg.enable_duel_3p,
            "enable_global_overview": dcfg.enable_global_overview,
            "enable_enemy_pov": dcfg.enable_enemy_pov,
            "enable_3d_cam": dcfg.enable_inter_bridge,
            "enable_inter_bridge": dcfg.enable_inter_bridge,
            "enable_outro_pullback": dcfg.enable_outro_pullback,
            "color_grade_id": dcfg.color_grade_id,
            "slowmo_factor": dcfg.slowmo_factor,
            "capture_fps": 120 if "120" in self.var_fps_mode.get() else 60,
            "bgm_mode": "custom" if "本地" in self.var_bgm_mode.get() else "builtin",
            "custom_bgm_path": self.var_bgm_path.get().strip(),
            "bgm_volume": round(float(self.var_bgm_vol.get()), 2),
            "output_crf": 16,
            "auto_clean_cache": True,
        })
        save_settings(cfg)
        self.settings = cfg
        return cfg

    # ------------------------------------------------------------------
    # Full Automated Recording & Editing Pipeline Execution
    # ------------------------------------------------------------------
    def _on_start_render(self):
        if not self.analysis:
            messagebox.showinfo("请先导入 Demo", "请先选择并解析一场 官匹 / 5E / 完美 Demo 录像。")
            return

        if self.analysis.version_warning:
            if not messagebox.askyesno(
                "旧版 Demo 协议警告",
                f"{self.analysis.version_warning}\n\n确定仍要强行尝试启动 CS2 录制吗？",
            ):
                return

        selected_hls = [
            hl for hl in self.filtered_highlights
            if self.check_vars.get(hl.highlight_id) and self.check_vars[hl.highlight_id].get()
        ]
        if not selected_hls:
            messagebox.showinfo("未勾选片段", "请在左侧列表中至少勾选 1 段 3杀及以上高光回合。")
            return

        cfg = self._collect_and_save_settings()
        if cfg["bgm_mode"] == "custom" and (not cfg["custom_bgm_path"] or not Path(cfg["custom_bgm_path"]).exists()):
            messagebox.showwarning("未找到音乐素材", "你选择了「使用本地/已下载音乐踩点」，请先联网搜歌点「⬇ 下载到本地并设为BGM」，或选择本地音频文件。")
            return

        rep = get_disk_usage_report()
        if rep["total_bytes"] > MAX_BUDGET_BYTES * 0.92:
            messagebox.showwarning(
                "工作区 8GB 配额接近上限",
                f"{APP_ROOT} 当前已占用超过 7.3 GB，请先清理旧成品或点击右上角「清理缓存」。",
            )
            return

        # Stop any active music preview before recording CS2 audio!
        self.previewer.stop()
        self.btn_preview_music.configure(text="▶ 试听选中曲目", fg_color="#1E293B")

        self.cancel_event.clear()
        self._task_start_ts = time.time()
        self.btn_start.configure(state="disabled")
        self.btn_stop.configure(state="normal")
        self._set_stage(0.02, "正在初始化多视角导演方案与全图 3D 导航路线...")

        def _pipeline_worker():
            try:
                dcfg = DirectorConfig.from_settings(cfg)
                s_prof = dcfg.profile
                mvp_hl = max(selected_hls, key=lambda h: h.score)
                self._append_log("=" * 72)
                self._append_log(
                    f"开始自动化成片任务：共选中 {len(selected_hls)} 段 3K+ 高光 | "
                    f"导演风格: 【{s_prof.title_cn}】 | 导出模式: {self.var_export_mode.get()}"
                )
                if dcfg.enable_mvp_showcase or dcfg.intro_mode == "mvp_low_angle":
                    self._append_log(
                        f"  🏆 已锁定本场最佳主角: {mvp_hl.player_name} (第 {mvp_hl.round_num} 回合 {mvp_hl.kill_count}杀 · "
                        f"评分 {int(mvp_hl.score)}) -> 启用低机位仰视慢镜 + 后侧立体信息铭牌！"
                    )

                plans = []
                for i, hl in enumerate(selected_hls):
                    is_mvp = hl.highlight_id == mvp_hl.highlight_id
                    plan = build_round_edit_plan(
                        hl=hl,
                        prefix=f"r{hl.round_num:02d}_p{i + 1}",
                        enable_enemy_pov=dcfg.enable_enemy_pov,
                        enable_3d_cam=dcfg.has_any_3d_cam,
                        slowmo_factor=dcfg.slowmo_factor,
                        director_cfg=dcfg,
                        nav_graph=self.analysis.nav_graph,
                        is_match_mvp=is_mvp,
                    )
                    plans.append(plan)
                    t_chain = " ➔ ".join(plan.transition_summary) if plan.transition_summary else "无内部切镜"
                    c_chain = " + ".join(plan.camera_summary) if plan.camera_summary else "纯主视角"
                    self._append_log(
                        f"  [单段规划] 第 {hl.round_num} 回合 {hl.player_name} ({hl.kill_count}K): "
                        f"{len(plan.takes)} 机位 [{c_chain}] | 内部衔接: [{t_chain}]"
                    )

                inter_bridges = []
                if cfg["export_mode"] in ("merge", "both") and len(plans) >= 2 and dcfg.enable_inter_bridge:
                    inter_bridges = build_inter_multikill_bridges(
                        nav_graph=self.analysis.nav_graph,
                        plans=plans,
                        enable_3d_cam=True,
                        director_cfg=dcfg,
                    )
                    for br in inter_bridges:
                        arc = (br.take.flythrough or {}).get("arc_length", 0)
                        self._append_log(
                            f"  [跨多杀移步换境] R{br.from_highlight.round_num} ({br.from_highlight.kill_count}K) "
                            f"➔ R{br.to_highlight.round_num} ({br.to_highlight.kill_count}K) · 3D走廊轨迹 {arc:.0f}u"
                        )

                self._set_stage(0.05, "阶段 1/2：正在以原生全屏 4:3 拉伸模式录制 CS2 多视角素材（请勿手动关闭游戏）...")
                exact_ticks = run_hlae_batch_capture(
                    dem_path=self.analysis.dem_path,
                    cs2_root=Path(cfg["cs2_root"]),
                    plans=plans,
                    inter_bridges=inter_bridges,
                    capture_fps=cfg["capture_fps"],
                    resolution_mode=cfg["resolution_mode"],
                    export_mode=cfg["export_mode"],
                    log_cb=self._append_log,
                    progress_cb=lambda f, msg: self._set_stage(0.05 + f * 0.53, f"阶段 1/2 (CS2全屏内录): {msg}"),
                    cancel_event=self.cancel_event,
                )
                self.after(0, self.refresh_disk_meter)

                self._set_stage(0.56, "阶段 2/2 (后期合成与合并): 正在启动分镜慢放补帧、转场衔接与总集压制...")
                outputs = compose_export_pipeline(
                    plans=plans,
                    exact_start_ticks=exact_ticks,
                    output_dir=Path(cfg["output_dir"]),
                    inter_bridges=inter_bridges,
                    export_mode=cfg["export_mode"],
                    capture_fps=cfg["capture_fps"],
                    resolution_mode=cfg["resolution_mode"],
                    output_crf=cfg["output_crf"],
                    bgm_mode=cfg["bgm_mode"],
                    custom_bgm_path=cfg["custom_bgm_path"],
                    bgm_volume=cfg["bgm_volume"],
                    auto_clean=True,
                    log_cb=self._append_log,
                    progress_cb=lambda f, msg: self._set_stage(0.56 + f * 0.44, f"阶段 2/2 · 当前任务: {msg}"),
                    cancel_event=self.cancel_event,
                )

                out_lines = "\n".join(f"• {p.name} ({p.stat().st_size / 1e6:.1f} MB)" for p in outputs)
                self._append_log(f"✅ 全部成片导出完毕！共生成 {len(outputs)} 个视频文件:\n{out_lines}")
                self._set_stage(1.0, f"✅ 成片完成！已导出 {len(outputs)} 个 MP4 文件至 {cfg['output_dir']}")

                def _notify_done():
                    self.refresh_disk_meter()
                    if messagebox.askyesno("🎬 剪辑成片完成", f"已成功生成 {len(outputs)} 个高光视频：\n\n{out_lines}\n\n是否立即打开成品文件夹？"):
                        self._open_output_folder()

                self.after(0, _notify_done)

            except InterruptedError as ie:
                self._append_log(f"[已取消] {ie}")
                self._set_stage(0.0, "任务已手动取消，正在回收临时缓存...")
                clean_temp_cache(keep_extracted_dem=True)
            except Exception as e:
                self._append_log(f"[失败] {e}")
                self._set_stage(0.0, f"任务出错: {e}")
                self.after(0, lambda err=str(e): messagebox.showerror("自动剪辑出错", err))
            finally:
                self._task_start_ts = None
                self.after(0, lambda: self.btn_start.configure(state="normal"))
                self.after(0, lambda: self.btn_stop.configure(state="disabled"))
                self.after(0, self.refresh_disk_meter)

        self.worker_thread = threading.Thread(target=_pipeline_worker, daemon=True)
        self.worker_thread.start()

    def _on_stop_render(self):
        self.cancel_event.set()
        self.btn_stop.configure(state="disabled")
        self._append_log("正在发送停止信号，请稍候...")

    def _on_close(self):
        self.previewer.stop()
        if self.worker_thread and self.worker_thread.is_alive():
            if not messagebox.askyesno("确认退出", "当前仍有录制或剪辑任务正在运行，确定要强制停止并退出吗？"):
                return
            self.cancel_event.set()
        try:
            self._collect_and_save_settings()
        except Exception:
            pass
        self.destroy()
