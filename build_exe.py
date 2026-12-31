"""
One-Click Green Portable EXE Package Builder for CS2 AutoFragmovie Studio.
Builds:
  1) Multi-resolution CS2 tactical application icon (`ui/assets/cs2_icon.ico`)
  2) Standalone `--onedir --noconsole` Windows application (`release/CS2高光自动剪辑器/CS2高光自动剪辑器.exe`)
     bundling Python, CustomTkinter, demoparser2 + pyarrow, numpy/scipy/pandas, and imageio-ffmpeg
  3) Portable HLAE runtime (`tools/hlae/`) + quick-start readme inside the portable folder
  4) Ready-to-distribute GitHub Release archive (`release/CS2高光自动剪辑器_绿色便携版.zip`).

Usage:
    python build_exe.py
"""

import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
CACHE_TMP = ROOT / "cache" / "tmp"
WORK_DIR = ROOT / "cache" / "pyinstaller_build_v2"
RELEASE_ROOT = ROOT / "release"
APP_NAME = "CS2高光自动剪辑器_v2多风格导演版"
DIST_APP_DIR = RELEASE_ROOT / APP_NAME
ZIP_OUT_PATH = RELEASE_ROOT / f"{APP_NAME}_绿色便携包.zip"
ICON_PATH = ROOT / "ui" / "assets" / "cs2_icon.ico"


def generate_cs2_tactical_icon(ico_path: Path):
    """Draws a crisp multi-resolution CS2 Amber-Gold & Cyan Tactical Crosshair Emblem (.ico)."""
    ico_path.parent.mkdir(parents=True, exist_ok=True)
    S = 512  # Supersample at 512x512 then lanczos-downsample for razor-sharp anti-aliasing
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # Rounded dark tactical slate shield background
    pad = 24
    d.rounded_rectangle([pad, pad, S - pad, S - pad], radius=96, fill=(10, 15, 25, 255), outline=(200, 138, 20, 255), width=14)
    d.rounded_rectangle([pad + 22, pad + 22, S - pad - 22, S - pad - 22], radius=76, outline=(28, 44, 68, 255), width=4)

    cx, cy = S // 2, S // 2 - 18
    r_outer = 132
    r_inner = 82

    # Cyan radar ring + Amber outer tactical arc ticks
    d.ellipse([cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer], outline=(255, 184, 0, 235), width=14)
    d.ellipse([cx - r_inner, cy - r_inner, cx + r_inner, cy + r_inner], outline=(0, 194, 255, 235), width=10)

    # CS2 Sniper / Tactical Crosshair lines with center gap
    gap = 34
    ext = 166
    line_col = (255, 184, 0, 255)
    d.line([(cx - ext, cy), (cx - gap, cy)], fill=line_col, width=14)
    d.line([(cx + gap, cy), (cx + ext, cy)], fill=line_col, width=14)
    d.line([(cx, cy - ext), (cx, cy - gap)], fill=line_col, width=14)
    d.line([(cx, cy + gap), (cx, cy + ext)], fill=line_col, width=14)

    # Cyan center headshot dot
    dot_r = 13
    d.ellipse([cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r], fill=(0, 194, 255, 255))

    # Bottom 'CS2' bold badge
    font = None
    for fn in ("arialbd.ttf", "msyhbd.ttc", "segoeuib.ttf"):
        try:
            font = ImageFont.truetype(fn, 92)
            break
        except Exception:
            continue
    label = "CS2"
    if font:
        bbox = d.textbbox((0, 0), label, font=font)
        tw = bbox[2] - bbox[0]
        d.rounded_rectangle([cx - tw // 2 - 28, 366, cx + tw // 2 + 28, 456], radius=18, fill=(255, 184, 0, 255))
        d.text((cx - tw // 2, 358), label, fill=(9, 13, 20, 255), font=font)

    base_256 = img.resize((256, 256), Image.Resampling.LANCZOS)
    base_256.save(
        ico_path,
        format="ICO",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)],
    )
    print(f"[1/5] Generated CS2 tactical icon: {ico_path} ({ico_path.stat().st_size} bytes)")


def run_pyinstaller():
    CACHE_TMP.mkdir(parents=True, exist_ok=True)
    os.environ["TEMP"] = str(CACHE_TMP)
    os.environ["TMP"] = str(CACHE_TMP)
    os.environ["PYINSTALLER_CONFIG_DIR"] = str(WORK_DIR / "pyi_cache")

    # Ensure Conda environment binary directories (Library\bin for ffi.dll, tcl86t.dll, tk86t.dll,
    # libssl-3-x64.dll, libcrypto-3-x64.dll, liblzma.dll, LIBBZ2.dll, libexpat.dll, sqlite3.dll)
    # are always visible to PyInstaller even when python.exe is invoked without `conda activate`.
    py_prefix = Path(sys.prefix).resolve()
    extra_dll_dirs = [
        py_prefix,
        py_prefix / "Library" / "mingw-w64" / "bin",
        py_prefix / "Library" / "usr" / "bin",
        py_prefix / "Library" / "bin",
        py_prefix / "Scripts",
        py_prefix / "bin",
        py_prefix / "DLLs",
    ]
    existing_dll_dirs = [str(p) for p in extra_dll_dirs if p.exists()]
    os.environ["PATH"] = os.pathsep.join(existing_dll_dirs + [os.environ.get("PATH", "")])

    if WORK_DIR.exists():
        shutil.rmtree(WORK_DIR, ignore_errors=True)
    if DIST_APP_DIR.exists():
        shutil.rmtree(DIST_APP_DIR, ignore_errors=True)
    RELEASE_ROOT.mkdir(parents=True, exist_ok=True)

    excludes = [
        "matplotlib",
        "sklearn",
        "scikit-learn",
        "pytest",
        "pyarrow.tests",
        "polars.testing",
        "polars.testing.parametric",
        "IPython",
        "jupyter",
        "notebook",
        "PyQt5",
        "PyQt6",
        "PySide2",
        "PySide6",
        "tkinter.test",
    ]

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--noconsole",
        "--name",
        APP_NAME,
        "--icon",
        str(ICON_PATH),
        "--distpath",
        str(RELEASE_ROOT),
        "--workpath",
        str(WORK_DIR),
        "--specpath",
        str(WORK_DIR),
        "--add-data",
        f"{ROOT / 'ui' / 'assets'};ui/assets",
        "--add-data",
        f"{ROOT / 'ui' / 'web'};ui/web",
        "--collect-all",
        "customtkinter",
        "--collect-all",
        "demoparser2",
        "--collect-binaries",
        "imageio_ffmpeg",
        "--hidden-import",
        "pyarrow",
        "--collect-submodules",
        "pyarrow",
        "--collect-binaries",
        "pyarrow",
        "--hidden-import",
        "polars",
        "--collect-submodules",
        "polars",
        "--collect-binaries",
        "polars",
        "--copy-metadata",
        "polars",
        "--collect-all",
        "_polars_runtime_32",
        "--copy-metadata",
        "polars-runtime-32",
        "--hidden-import",
        "tqdm",
    ]
    for d in existing_dll_dirs:
        cmd.extend(["--paths", d])
    for ex in excludes:
        cmd.extend(["--exclude-module", ex])
    cmd.append(str(ROOT / "app.py"))

    print("[2/5] Running PyInstaller --onedir packaging (this takes ~1-2 minutes)...")
    t0 = time.time()
    res = subprocess.run(cmd, cwd=str(ROOT))
    if res.returncode != 0:
        raise SystemExit(f"PyInstaller failed with exit code {res.returncode}")
    print(f"      PyInstaller finished in {time.time() - t0:.1f}s -> {DIST_APP_DIR}")


def assemble_portable_extras():
    print("[3/5] Assembling portable HLAE runtime, folders & quick-start guide...")
    src_hlae = ROOT / "tools" / "hlae"
    dst_hlae = DIST_APP_DIR / "tools" / "hlae"
    if src_hlae.exists():
        shutil.copytree(src_hlae, dst_hlae, dirs_exist_ok=True)
        # Clean machine-specific generated files inside bundled HLAE so target machine auto-binds cleanly!
        auto_js = dst_hlae / "resources" / "AfxHookSource2" / "snippets" / "auto_director.js"
        if auto_js.exists():
            auto_js.unlink()
        ff_ini = dst_hlae / "ffmpeg" / "ffmpeg.ini"
        if ff_ini.exists():
            ff_ini.unlink()

    for sub in ("outputs", "music_library", "cache/tmp"):
        (DIST_APP_DIR / sub).mkdir(parents=True, exist_ok=True)

    readme_src = ROOT / "README.md"
    if readme_src.exists():
        shutil.copy2(readme_src, DIST_APP_DIR / "README.md")

    guide_txt = DIST_APP_DIR / "使用说明_双击EXE直接运行.txt"
    guide_txt.write_text(
        "==========================================================================\n"
        "  CS2 高光自动剪辑器 v2.1 (全节点预瞄突破 & 多风格导演工作台) · 绿色便携版\n"
        "==========================================================================\n\n"
        "【v2.1 核心升级亮点】\n"
        "1. 全档位击杀节点支持 (1K / 2K / 3K / 4K / 5K) + 「🎯 预瞄搜点突破」智能识别：\n"
        "   • 新增单杀 (1K) 与双杀 (2K) 节点解析，结合准星预置角、横拉搜点轨迹与首杀/TTK 物理判据，\n"
        "     自动识别「预瞄秒杀 / 搜点突破 / 首杀破点 / 一发秒头 / 1v1·1v2残局」，并自动延长预瞄搜点第一视角前摇！\n"
        "2. 卡片级「👁 必带受害者视角」独立勾选控制：\n"
        "   • 左侧每个高光节点卡片均可独立勾选是否强制要求穿插受害者第一视角（单杀 1K 亦可强制开启双视角对比），\n"
        "     勾选状态切换时卡片运镜预览实时刷新。\n"
        "3. HTML5 Direct3D 11 零卡顿丝滑桌面界面 & GOTV SteamID64 闭环精准锁人：\n"
        "   • 全新 HTML5 + CSS3 GPU 硬件合成独立桌面窗口，任意拖拽缩放 144Hz/240Hz 原生满帧 0 卡顿；\n"
        "   • 底层 C++ 观察者句柄 SteamID64 实时闭环校准 spec_player 槽位 + 前后端主角双重锁定，彻底杜绝串人；\n"
        "   • CS2 双趟顺时序快进内录 + 多核并发补帧 + NVIDIA/AMD/Intel 显卡硬编单图直出。\n"
        "4. 内置 7 大电影级剪辑风格模板（一键套用，镜头参数支持自由组合微调）。\n\n"
        "【开箱即用三步上手】\n"
        "1. 本绿色包已完整内置 Python 运行时、FFmpeg 编码器、便携版 HLAE 与 UI 资源，\n"
        "   支持解压至任意盘符或含中文目录使用（请保持文件夹完整，勿只单独拖出 .exe）。\n"
        "2. 确保 Steam 已登录且 CS2 当前未在运行，双击运行「CS2高光自动剪辑器_v2多风格导演版.exe」。\n"
        "3. 载入录像 ➔ 勾选高光卡片及受害者视角 ➔ 右侧挑选风格模板 ➔ 点击「开始全屏拉伸内录与剪辑」！\n",
        encoding="utf-8-sig",
    )

    # Clean intermediate PyInstaller build cache right away
    if WORK_DIR.exists():
        shutil.rmtree(WORK_DIR, ignore_errors=True)


def verify_standalone_exe():
    """
    Runs the built frozen EXE with a completely stripped Windows PATH (zero Python/Conda/FFmpeg on PATH)
    to prove 100% standalone portability on any clean player PC, then wipes temporary test traces.
    """
    exe_path = DIST_APP_DIR / f"{APP_NAME}.exe"
    if not exe_path.exists():
        raise SystemExit(f"Built EXE not found: {exe_path}")

    internal_dir = DIST_APP_DIR / "_internal"
    required_dlls = [
        "ffi.dll",
        "tcl86t.dll",
        "tk86t.dll",
        "libssl-3-x64.dll",
        "libcrypto-3-x64.dll",
    ]
    missing_dlls = [dll for dll in required_dlls if not list(internal_dir.rglob(dll))]
    if missing_dlls:
        raise SystemExit(f"CRITICAL: Missing bundled runtime DLLs inside _internal: {missing_dlls}")

    # Optionally locate a sample .dem on disk to verify Rust demoparser2 -> pyarrow FFI inside frozen EXE
    sample_dem = None
    for candidate_dir in (ROOT / "cache" / "extracted", Path(r"E:\5edemo")):
        if candidate_dir.exists():
            dems = sorted(candidate_dir.glob("*.dem"))
            if dems:
                sample_dem = dems[0]
                break

    sys_root = os.environ.get("SystemRoot", r"C:\Windows")
    dist_tmp = str(DIST_APP_DIR / "cache" / "tmp")
    clean_env = {
        "SYSTEMDRIVE": os.environ.get("SYSTEMDRIVE", "C:"),
        "SystemRoot": sys_root,
        "WINDIR": sys_root,
        "PATH": rf"{sys_root}\System32;{sys_root};{sys_root}\System32\Wbem",
        "PATHEXT": ".COM;.EXE;.BAT;.CMD;.VBS;.JS",
        "PROCESSOR_ARCHITECTURE": os.environ.get("PROCESSOR_ARCHITECTURE", "AMD64"),
        "NUMBER_OF_PROCESSORS": os.environ.get("NUMBER_OF_PROCESSORS", "8"),
        "TEMP": dist_tmp,
        "TMP": dist_tmp,
        "USERPROFILE": os.environ.get("USERPROFILE", dist_tmp),
        "APPDATA": os.environ.get("APPDATA", dist_tmp),
        "LOCALAPPDATA": os.environ.get("LOCALAPPDATA", dist_tmp),
    }
    test_cmd = [str(exe_path), "--self-test"]
    if sample_dem is not None:
        test_cmd.extend(["--test-demo", str(sample_dem)])

    print("[4/5] Verifying standalone EXE in clean stripped-PATH environment (no Python/Conda/FFmpeg)...")
    res = subprocess.run(test_cmd, cwd=str(DIST_APP_DIR), env=clean_env, capture_output=True, text=True, timeout=120)
    log_file = DIST_APP_DIR / "cache" / "tmp" / "self_test_ok.txt"
    if res.returncode != 0 or not log_file.exists():
        err_file = DIST_APP_DIR / "cache" / "tmp" / "self_test_err.txt"
        err_detail = err_file.read_text(encoding="utf-8", errors="replace") if err_file.exists() else (res.stderr or "(no error log)")
        raise SystemExit(f"Frozen EXE self-test FAILED (code={res.returncode}):\n{err_detail}")

    report = log_file.read_text(encoding="utf-8")
    for line in report.strip().splitlines():
        print(f"      [SELF-TEST] {line}")

    # Clean self-test cache, temporary HLAE ffmpeg.ini & ensure no personal settings.json exists before zipping
    shutil.rmtree(DIST_APP_DIR / "cache", ignore_errors=True)
    (DIST_APP_DIR / "cache" / "tmp").mkdir(parents=True, exist_ok=True)
    ff_ini_self_test = DIST_APP_DIR / "tools" / "hlae" / "ffmpeg" / "ffmpeg.ini"
    if ff_ini_self_test.exists():
        ff_ini_self_test.unlink()
    settings_json = DIST_APP_DIR / "settings.json"
    if settings_json.exists():
        settings_json.unlink()


def create_portable_zip():
    print(f"[5/5] Compressing green portable archive -> {ZIP_OUT_PATH} ...")
    if ZIP_OUT_PATH.exists():
        ZIP_OUT_PATH.unlink()
    t0 = time.time()
    all_files = [p for p in DIST_APP_DIR.rglob("*") if p.is_file()]
    with zipfile.ZipFile(ZIP_OUT_PATH, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for p in all_files:
            arcname = f"{APP_NAME}/{p.relative_to(DIST_APP_DIR).as_posix()}"
            zf.write(p, arcname)
    dir_mb = sum(p.stat().st_size for p in all_files) / (1024 ** 2)
    zip_mb = ZIP_OUT_PATH.stat().st_size / (1024 ** 2)
    print(
        f"DONE! Portable Folder: {DIST_APP_DIR} ({dir_mb:.1f} MB) | "
        f"Release ZIP: {ZIP_OUT_PATH} ({zip_mb:.1f} MB in {time.time() - t0:.1f}s)"
    )


if __name__ == "__main__":
    generate_cs2_tactical_icon(ICON_PATH)
    run_pyinstaller()
    assemble_portable_extras()
    verify_standalone_exe()
    create_portable_zip()
