import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import shutil
import subprocess
import tempfile
import winreg
from pathlib import Path

# Strictly anchor all files, caches, and OS temp dirs to E:\CS2_AutoFragmovie
APP_ROOT = Path(r"E:\CS2_AutoFragmovie")
TOOLS_DIR = APP_ROOT / "tools"
HLAE_DIR = TOOLS_DIR / "hlae"
CACHE_DIR = APP_ROOT / "cache"
TMP_DIR = CACHE_DIR / "tmp"
EXTRACTED_DIR = CACHE_DIR / "extracted"
TAKES_DIR = CACHE_DIR / "takes"
POST_DIR = CACHE_DIR / "post_work"
OUTPUTS_DIR = APP_ROOT / "outputs"
MUSIC_LIB_DIR = APP_ROOT / "music_library"
UI_ASSETS_DIR = APP_ROOT / "ui" / "assets"
SETTINGS_FILE = APP_ROOT / "settings.json"

MAX_BUDGET_BYTES = 8 * (1024 ** 3)  # 8.00 GB default budget on E:\
CREATE_NO_WINDOW = 0x08000000


def enforce_e_drive_temp():
    """Redirect process TEMP/TMP exclusively to E:\\CS2_AutoFragmovie\\cache\\tmp."""
    for d in (TOOLS_DIR, CACHE_DIR, TMP_DIR, EXTRACTED_DIR, TAKES_DIR, POST_DIR, OUTPUTS_DIR, MUSIC_LIB_DIR, UI_ASSETS_DIR):
        d.mkdir(parents=True, exist_ok=True)
    tmp_str = str(TMP_DIR)
    os.environ["TEMP"] = tmp_str
    os.environ["TMP"] = tmp_str
    os.environ["TMPDIR"] = tmp_str
    tempfile.tempdir = tmp_str


enforce_e_drive_temp()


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


def discover_steam_root() -> Path | None:
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam") as k:
            steam_path, _ = winreg.QueryValueEx(k, "InstallPath")
            p = Path(steam_path)
            if p.exists():
                return p
    except Exception:
        pass
    for c in (Path(r"E:\steam"), Path(r"D:\steam"), Path(r"C:\Program Files (x86)\Steam")):
        if c.exists():
            return c
    return None


def discover_cs2_root() -> Path | None:
    """Locate Counter-Strike 2 installation root directory."""
    candidates = [
        Path(r"E:\steam\steamapps\common\Counter-Strike Global Offensive"),
        Path(r"D:\steam\steamapps\common\Counter-Strike Global Offensive"),
        Path(r"C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive"),
    ]
    sp = discover_steam_root()
    if sp:
        candidates.insert(0, sp / "steamapps" / "common" / "Counter-Strike Global Offensive")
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

    for c in candidates:
        if (c / "game" / "bin" / "win64" / "cs2.exe").exists():
            return c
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
    if steam_root:
        if active_uid > 0:
            cand = steam_root / "userdata" / str(active_uid) / "730" / "local" / "cfg" / "cs2_video.txt"
            if cand.exists():
                video_txt = cand
        if video_txt is None:
            all_txts = list((steam_root / "userdata").glob("*/730/local/cfg/cs2_video.txt"))
            if all_txts:
                video_txt = max(all_txts, key=lambda p: p.stat().st_mtime)

    width, height, aspect_mode = 1920, 1080, 1
    cfg_files: list[Path] = []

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

    aspect_label = {0: "4:3", 1: "16:9", 2: "16:10"}.get(aspect_mode, f"{width}:{height}")
    return {
        "width": width,
        "height": height,
        "aspect_mode": aspect_mode,
        "aspect_label": aspect_label,
        "video_txt": video_txt,
        "cfg_files": cfg_files,
    }


def discover_platform_demo_dirs(cs2_root: Path | None = None) -> dict[str, Path | None]:
    """Locate Steam Official Matchmaking (replays), 5E Arena, and Perfect World Arena demo directories."""
    appdata = Path(os.environ.get("APPDATA", r"C:\Users\Greedi_Vic\AppData\Roaming"))
    localapp = Path(os.environ.get("LOCALAPPDATA", r"C:\Users\Greedi_Vic\AppData\Local"))

    c_root = cs2_root or discover_cs2_root()
    official_candidates = []
    if c_root:
        official_candidates.append(c_root / "game" / "csgo" / "replays")
        official_candidates.append(c_root / "game" / "csgo")

    five_e_candidates = [
        Path(r"E:\5edemo"),
        appdata / "5E对战平台" / "demo",
        Path(r"E:\5EDemocache"),
        Path(r"P:\5EDemocache"),
    ]
    pw_candidates = [
        appdata / "Wmpvp" / "demo",
        appdata / "Wmpvp" / "demos",
        appdata / "wmpvp",
        localapp / "Wmpvp" / "demos",
        localapp / "Wmpvp",
    ]
    for root in (appdata / "Wmpvp", localapp / "Wmpvp"):
        if root.exists():
            for sub in root.rglob("*demo*"):
                if sub.is_dir():
                    pw_candidates.insert(0, sub)

    official = next((p for p in official_candidates if p.exists()), None)
    five_e = next((p for p in five_e_candidates if p.exists()), None)
    pw = next((p for p in pw_candidates if p.exists()), None)
    return {"official": official, "5e": five_e, "pw": pw}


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
    return {"patch_str": patch_str, "patch_int": patch_int, "version_date": version_date}


DEFAULT_SETTINGS = {
    "cs2_root": str(discover_cs2_root() or r"E:\steam\steamapps\common\Counter-Strike Global Offensive"),
    "output_dir": str(OUTPUTS_DIR),
    "export_mode": "both",                      # "split" | "merge" | "both"
    "resolution_mode": "game_stretched_1080p",  # "game_stretched_1080p" | "game_native" | "force_1080p"
    "enable_enemy_pov": True,
    "enable_3d_cam": True,
    "slowmo_factor": 0.48,                      # 0.35 ~ 1.00
    "bgm_mode": "builtin",                      # "builtin" | "custom"
    "custom_bgm_path": "",
    "bgm_volume": 0.80,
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
    return cfg


def save_settings(cfg: dict):
    out_p = Path(cfg.get("output_dir", str(OUTPUTS_DIR)))
    if out_p.drive.upper() != "E:":
        cfg["output_dir"] = str(OUTPUTS_DIR)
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
    code_b = sum(
        p.stat().st_size
        for sub in (APP_ROOT / "core", APP_ROOT / "ui")
        if sub.exists()
        for p in sub.rglob("*")
        if p.is_file()
    )
    total_b = cache_b + out_b + music_b + tools_b + code_b
    e_usage = shutil.disk_usage("E:\\")
    return {
        "total_bytes": total_b,
        "cache_bytes": cache_b,
        "outputs_bytes": out_b,
        "tools_bytes": tools_b,
        "budget_bytes": MAX_BUDGET_BYTES,
        "remaining_budget_bytes": max(0, MAX_BUDGET_BYTES - total_b),
        "e_free_bytes": e_usage.free,
    }


def clean_temp_cache(keep_extracted_dem: bool = False):
    """Purge intermediate recordings, post-work files, pip cache, and temp files."""
    targets = [TAKES_DIR, POST_DIR, TMP_DIR, CACHE_DIR / "pip"]
    if not keep_extracted_dem:
        targets.append(EXTRACTED_DIR)
    for t in targets:
        if t.exists():
            shutil.rmtree(t, ignore_errors=True)
    enforce_e_drive_temp()
