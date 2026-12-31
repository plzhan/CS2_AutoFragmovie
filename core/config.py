import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import shutil
import string
import subprocess
import sys
import tempfile
import winreg
from pathlib import Path

# Support both source execution and frozen PyInstaller portable EXE (`--onedir`):
# - APP_ROOT: writable portable directory holding CS2高光自动剪辑器.exe (or repo root), tools/, outputs/, music_library/, cache/, settings.json
# - BUNDLE_ROOT: PyInstaller `_internal` (`sys._MEIPASS`) holding bundled read-only assets (`ui/assets/`)
IS_FROZEN = bool(getattr(sys, "frozen", False))
if IS_FROZEN:
    APP_ROOT = Path(sys.executable).resolve().parent
    BUNDLE_ROOT = Path(getattr(sys, "_MEIPASS", APP_ROOT))
else:
    APP_ROOT = Path(__file__).resolve().parent.parent
    BUNDLE_ROOT = APP_ROOT

TOOLS_DIR = APP_ROOT / "tools"
HLAE_DIR = TOOLS_DIR / "hlae"
CACHE_DIR = APP_ROOT / "cache"
TMP_DIR = CACHE_DIR / "tmp"
EXTRACTED_DIR = CACHE_DIR / "extracted"
TAKES_DIR = CACHE_DIR / "takes"
POST_DIR = CACHE_DIR / "post_work"
OUTPUTS_DIR = APP_ROOT / "outputs"
MUSIC_LIB_DIR = APP_ROOT / "music_library"
UI_ASSETS_DIR = (BUNDLE_ROOT / "ui" / "assets") if (BUNDLE_ROOT / "ui" / "assets").exists() else (APP_ROOT / "ui" / "assets")
SETTINGS_FILE = APP_ROOT / "settings.json"

MAX_BUDGET_BYTES = 8 * (1024 ** 3)  # 8.00 GB default workspace quota budget
CREATE_NO_WINDOW = 0x08000000


def enforce_workspace_temp():
    """Redirect process TEMP/TMP into `<APP_ROOT>/cache/tmp` so system C:\\ temp is never polluted."""
    writable_dirs = [
        TOOLS_DIR,
        CACHE_DIR,
        TMP_DIR,
        EXTRACTED_DIR,
        TAKES_DIR,
        POST_DIR,
        OUTPUTS_DIR,
        MUSIC_LIB_DIR,
    ]
    if not IS_FROZEN:
        writable_dirs.append(UI_ASSETS_DIR)
    for d in writable_dirs:
        d.mkdir(parents=True, exist_ok=True)
    tmp_str = str(TMP_DIR)
    os.environ["TEMP"] = tmp_str
    os.environ["TMP"] = tmp_str
    os.environ["TMPDIR"] = tmp_str
    os.environ.setdefault("POLARS_SKIP_CPU_CHECK", "1")
    tempfile.tempdir = tmp_str


# Backwards-compatible alias
enforce_e_drive_temp = enforce_workspace_temp
enforce_workspace_temp()


def hidden_subprocess_kwargs() -> dict:
    """Guarantees child console binaries (ffmpeg, HLAE, taskkill) never flash a CMD window under pythonw.exe."""
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0  # SW_HIDE
    return {
        "creationflags": CREATE_NO_WINDOW,
        "startupinfo": si,
    }


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD),
        ("cntUsage", wt.DWORD),
        ("th32ProcessID", wt.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wt.DWORD),
        ("cntThreads", wt.DWORD),
        ("th32ParentProcessID", wt.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wt.DWORD),
        ("szExeFile", wt.WCHAR * wt.MAX_PATH),
    ]


def is_process_running_win32(exe_name: str = "cs2.exe") -> bool:
    """Zero-subprocess in-memory Win32 process snapshot check (never spawns tasklist.exe or CMD windows)."""
    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    kernel32 = ctypes.windll.kernel32
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID_HANDLE_VALUE or snap is None:
        return False
    target = exe_name.lower()
    try:
        pe = _PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if not kernel32.Process32FirstW(snap, ctypes.byref(pe)):
            return False
        while True:
            if pe.szExeFile.lower() == target:
                return True
            if not kernel32.Process32NextW(snap, ctypes.byref(pe)):
                break
        return False
    finally:
        kernel32.CloseHandle(snap)


def _iter_existing_drives() -> list[str]:
    drives = []
    bitmask = ctypes.windll.kernel32.GetLogicalDrives()
    for i, letter in enumerate(string.ascii_uppercase):
        if bitmask & (1 << i):
            drives.append(f"{letter}:\\")
    return drives


def discover_steam_root() -> Path | None:
    for hive, subkey, val_name in (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
    ):
        try:
            with winreg.OpenKey(hive, subkey) as k:
                steam_path, _ = winreg.QueryValueEx(k, val_name)
                p = Path(str(steam_path))
                if p.exists():
                    return p
        except Exception:
            pass

    for drv in _iter_existing_drives():
        for rel in ("Steam", "steam", r"Program Files (x86)\Steam", r"Program Files\Steam"):
            c = Path(drv) / rel
            try:
                if (c / "steam.exe").exists() or (c / "steamapps").exists():
                    return c
            except OSError:
                continue
    return None


def discover_cs2_root() -> Path | None:
    """Locate Counter-Strike 2 installation root directory across any Steam library folder."""
    candidates: list[Path] = []
    sp = discover_steam_root()
    if sp:
        candidates.append(sp / "steamapps" / "common" / "Counter-Strike Global Offensive")
        vdf = sp / "steamapps" / "libraryfolders.vdf"
        if vdf.exists():
            try:
                text = vdf.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                text = ""
            for line in text.splitlines():
                if '"path"' in line:
                    parts = line.split('"')
                    if len(parts) >= 4:
                        lib = Path(parts[3].replace("\\\\", "\\"))
                        candidates.append(lib / "steamapps" / "common" / "Counter-Strike Global Offensive")

    for drv in _iter_existing_drives():
        for rel in (
            r"SteamLibrary\steamapps\common\Counter-Strike Global Offensive",
            r"steam\steamapps\common\Counter-Strike Global Offensive",
            r"Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive",
        ):
            candidates.append(Path(drv) / rel)

    for c in candidates:
        try:
            if (c / "game" / "bin" / "win64" / "cs2.exe").exists():
                return c
        except OSError:
            continue
    return None


def detect_cs2_video_config() -> dict:
    """
    Read the active Steam account's CS2 default resolution & aspect ratio from cs2_video.txt.
    Returns {"width": int, "height": int, "aspect_mode": int, "aspect_label": str, "cfg_files": list[Path]}.
    """
    steam_root = discover_steam_root()
    active_uid = 0
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam\ActiveProcess") as k:
            val, _ = winreg.QueryValueEx(k, "ActiveUser")
            active_uid = int(val or 0)
    except Exception:
        pass

    video_txt: Path | None = None
    try:
        if steam_root and (steam_root / "userdata").exists():
            if active_uid > 0:
                cand = steam_root / "userdata" / str(active_uid) / "730" / "local" / "cfg" / "cs2_video.txt"
                if cand.exists():
                    video_txt = cand
            if video_txt is None:
                all_txts = list((steam_root / "userdata").glob("*/730/local/cfg/cs2_video.txt"))
                if all_txts:
                    video_txt = max(all_txts, key=lambda p: p.stat().st_mtime)
    except OSError:
        video_txt = None

    width, height, aspect_mode = 1920, 1080, 1
    cfg_files: list[Path] = []

    try:
        if video_txt and video_txt.exists():
            cfg_dir = video_txt.parent
            seen_cfgs: set[Path] = set()
            for fn in ("cs2_video.txt", "cs2_video.txt.bak", "cs2_user_convars_0_slot0.vcfg", "cs2_machine_convars.vcfg"):
                fp = cfg_dir / fn
                if fp.exists() and fp not in seen_cfgs:
                    cfg_files.append(fp)
                    seen_cfgs.add(fp)
            for vfp in cfg_dir.glob("*.vcfg"):
                if vfp.exists() and vfp not in seen_cfgs:
                    cfg_files.append(vfp)
                    seen_cfgs.add(vfp)

            txt = video_txt.read_text(encoding="utf-8", errors="ignore")
            mw = re.findall(r'"setting\.defaultres"\s+"(\d+)"', txt)
            mh = re.findall(r'"setting\.defaultresheight"\s+"(\d+)"', txt)
            ma = re.findall(r'"setting\.aspectratiomode"\s+"(\d+)"', txt)
            if mw:
                width = max(640, int(mw[-1]))
            if mh:
                height = max(480, int(mh[-1]))
            if ma:
                aspect_mode = int(ma[-1])
            else:
                ratio = width / max(1, height)
                aspect_mode = 0 if ratio < 1.45 else (2 if ratio < 1.68 else 1)
    except OSError:
        pass

    aspect_label = {0: "4:3", 1: "16:9", 2: "16:10"}.get(aspect_mode, f"{width}:{height}")
    return {
        "width": width,
        "height": height,
        "aspect_mode": aspect_mode,
        "aspect_label": aspect_label,
        "video_txt": video_txt,
        "cfg_files": cfg_files,
    }


def auto_detect_platform_demo_dirs(cs2_root: Path | None = None) -> dict[str, Path | None]:
    """
    Reference-only scanner for common default Demo folders (Official replays / 5E / Perfect World)
    to assist users inside the Path Setup Wizard when they click '自动扫描参考路径'.
    """
    home = Path.home()
    appdata = Path(os.environ.get("APPDATA") or (home / "AppData" / "Roaming"))
    localapp = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))

    c_root = cs2_root or discover_cs2_root()
    official_candidates: list[Path] = []
    if c_root:
        official_candidates.append(c_root / "game" / "csgo" / "replays")

    five_e_candidates: list[Path] = [appdata / "5E对战平台" / "demo"]
    for drv in _iter_existing_drives():
        five_e_candidates.append(Path(drv) / "5edemo")
        five_e_candidates.append(Path(drv) / "5EDemocache")
        five_e_candidates.append(Path(drv) / "5EArena" / "demo")

    pw_candidates: list[Path] = [
        appdata / "Wmpvp" / "demo",
        appdata / "Wmpvp" / "demos",
        localapp / "Wmpvp" / "demos",
    ]
    for root in (appdata / "Wmpvp", localapp / "Wmpvp"):
        try:
            if root.exists():
                for sub in root.rglob("*demo*"):
                    if sub.is_dir():
                        pw_candidates.insert(0, sub)
        except OSError:
            pass

    def _first_existing(cands: list[Path]) -> Path | None:
        for p in cands:
            try:
                if p.exists() and p.is_dir():
                    return p
            except OSError:
                continue
        return None

    return {
        "official": _first_existing(official_candidates),
        "5e": _first_existing(five_e_candidates),
        "pw": _first_existing(pw_candidates),
    }


# Backwards-compatible alias
discover_platform_demo_dirs = auto_detect_platform_demo_dirs


def get_effective_demo_dirs(settings: dict) -> dict[str, Path | None]:
    """
    Returns user-confirmed Demo directories from `settings.json` ('custom', 'official', '5e', 'pw').
    Only returns directories that are explicitly configured and currently exist on disk.
    """
    mapping = {
        "custom": settings.get("custom_demo_dir", ""),
        "official": settings.get("official_demo_dir", ""),
        "5e": settings.get("five_e_demo_dir", ""),
        "pw": settings.get("pw_demo_dir", ""),
    }
    out: dict[str, Path | None] = {}
    for k, raw in mapping.items():
        s = str(raw or "").strip()
        if s:
            p = Path(s)
            try:
                out[k] = p if (p.exists() and p.is_dir()) else None
            except OSError:
                out[k] = None
        else:
            out[k] = None
    return out


def detect_cs2_client_patch(cs2_root: Path | None = None) -> dict:
    """
    Read installed CS2 client PatchVersion (e.g. '1.42.0.2' -> int_code 14202) from game/csgo/steam.inf.
    """
    c_root = cs2_root or discover_cs2_root()
    patch_str = ""
    patch_int = 0
    version_date = ""
    if c_root:
        inf = c_root / "game" / "csgo" / "steam.inf"
        try:
            if inf.exists():
                txt = inf.read_text(encoding="utf-8", errors="ignore")
                for line in txt.splitlines():
                    if line.startswith("PatchVersion="):
                        patch_str = line.split("=", 1)[1].strip()
                        digits = "".join(ch for ch in patch_str if ch.isdigit())
                        if digits:
                            patch_int = int(digits)
                    elif line.startswith("VersionDate="):
                        version_date = line.split("=", 1)[1].strip()
        except OSError:
            pass
    return {"patch_str": patch_str, "patch_int": patch_int, "version_date": version_date}


DEFAULT_SETTINGS = {
    "paths_confirmed": False,
    "cs2_root": str(discover_cs2_root() or ""),
    "custom_demo_dir": "",
    "official_demo_dir": "",
    "five_e_demo_dir": "",
    "pw_demo_dir": "",
    "output_dir": str(OUTPUTS_DIR),
    "export_mode": "both",                      # "split" | "merge" | "both"
    "resolution_mode": "game_stretched_1080p",  # "game_stretched_1080p" | "game_native" | "force_1080p"
    "style_id": "classic_tactical",             # One of STYLE_TEMPLATES keys
    "intro_mode": "orbit_120",                  # "orbit_120" | "mvp_low_angle" | "global_drop" | "ots_track" | "instant_pov"
    "enable_mvp_showcase": False,               # Play-of-the-Match low-angle slow-mo + rear-side plaque
    "enable_duel_3p": False,                    # Duel process 3rd-person dual-framing camera
    "enable_global_overview": False,            # Global battlefield Spidercam drop-in / cutaway
    "enable_enemy_pov": True,
    "enable_full_hud": False,                   # Per-node unified native CS2 HUD default (HP/Armor/Weapon/Ammo/Radar/Timer)
    "enable_3d_cam": False,
    "enable_inter_bridge": False,
    "inter_node_mode": "flash_cut",             # "flash_cut" | "whip_cut" | "bridge_3d"
    "enable_outro_pullback": True,
    "color_grade_id": "classic_vivid",
    "slowmo_factor": 0.48,                      # 0.35 ~ 1.00
    "bgm_mode": "builtin",                      # "builtin" | "custom"
    "custom_bgm_path": "",
    "bgm_volume": 0.80,
    "bgm_start_mode": "auto",                   # "auto" | "from_zero" | "manual"
    "bgm_start_sec": 0.0,
    "hud_corner": "bottom_right",               # "bottom_right" | "top_right" | "off"
    "rank_badge_mode": "auto",                  # "auto" | "manual" | "off"
    "rank_platform": "pw",                      # "pw" | "5e" | "official"
    "rank_prefix": "",                          # "" | "精英" | "巅峰" | "大师" | "战神" | "魔王"
    "rank_tier": "C+",                          # e.g. "C", "C+", "B+", "A+", "S", "2200+", "小老鹰 LE", "none"
    "capture_fps": 60,                          # 60 (smooth real-time) or 120 (supersampled)
    "output_crf": 16,
    "auto_clean_cache": True,
}


def load_settings() -> dict:
    cfg = dict(DEFAULT_SETTINGS)
    if SETTINGS_FILE.exists():
        try:
            saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            cfg.update(saved)
        except Exception:
            pass
    if not str(cfg.get("output_dir", "")).strip():
        cfg["output_dir"] = str(OUTPUTS_DIR)
    return cfg


def save_settings(cfg: dict):
    out_raw = str(cfg.get("output_dir", "")).strip()
    cfg["output_dir"] = out_raw if out_raw else str(OUTPUTS_DIR)
    SETTINGS_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    for p in path.rglob("*"):
        if p.is_file():
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


def get_disk_usage_report() -> dict:
    cache_b = dir_size_bytes(CACHE_DIR)
    out_b = dir_size_bytes(OUTPUTS_DIR)
    music_b = dir_size_bytes(MUSIC_LIB_DIR)
    tools_b = dir_size_bytes(TOOLS_DIR)
    if IS_FROZEN:
        code_b = dir_size_bytes(APP_ROOT / "_internal")
        try:
            code_b += Path(sys.executable).stat().st_size
        except OSError:
            pass
    else:
        code_b = sum(
            p.stat().st_size
            for sub in (APP_ROOT / "core", APP_ROOT / "ui")
            if sub.exists()
            for p in sub.rglob("*")
            if p.is_file()
        )
    total_b = cache_b + out_b + music_b + tools_b + code_b
    anchor = APP_ROOT.anchor or str(APP_ROOT)
    disk_usage = shutil.disk_usage(anchor)
    return {
        "drive_label": APP_ROOT.drive or "本地磁盘",
        "total_bytes": total_b,
        "cache_bytes": cache_b,
        "outputs_bytes": out_b,
        "tools_bytes": tools_b,
        "budget_bytes": MAX_BUDGET_BYTES,
        "remaining_budget_bytes": max(0, MAX_BUDGET_BYTES - total_b),
        "disk_free_bytes": disk_usage.free,
        "e_free_bytes": disk_usage.free,
    }


def clean_temp_cache(keep_extracted_dem: bool = False, preserve_dem_path: Path | None = None):
    """Purge intermediate recordings, post-work files, pip cache, and temp files."""
    targets = [TAKES_DIR, POST_DIR, TMP_DIR, CACHE_DIR / "pip"]
    for t in targets:
        if t.exists():
            shutil.rmtree(t, ignore_errors=True)

    if not keep_extracted_dem and EXTRACTED_DIR.exists():
        keep_resolved = None
        if preserve_dem_path is not None:
            try:
                keep_resolved = preserve_dem_path.resolve()
            except OSError:
                keep_resolved = preserve_dem_path
        if keep_resolved is None:
            shutil.rmtree(EXTRACTED_DIR, ignore_errors=True)
        else:
            for item in list(EXTRACTED_DIR.iterdir()):
                try:
                    if item.resolve() == keep_resolved:
                        continue
                    if item.is_dir():
                        shutil.rmtree(item, ignore_errors=True)
                    else:
                        item.unlink(missing_ok=True)
                except OSError:
                    pass
    enforce_workspace_temp()
