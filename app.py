"""
CS2 AutoFragmovie Desktop Launcher Entry Point.
Confines runtime temp/cache directories inside the local application folder before booting CustomTkinter GUI.
Supports both Python source launch (`python app.py`) and frozen portable EXE (`CS2高光自动剪辑器.exe`).
"""

import sys
from pathlib import Path

if not getattr(sys, "frozen", False):
    ROOT = Path(__file__).resolve().parent
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))

from core.config import APP_ROOT, HLAE_DIR, IS_FROZEN, UI_ASSETS_DIR, enforce_workspace_temp  # noqa: E402

enforce_workspace_temp()


def _run_frozen_self_test() -> int:
    import traceback

    out_log = APP_ROOT / "cache" / "tmp" / "self_test_ok.txt"
    err_log = APP_ROOT / "cache" / "tmp" / "self_test_err.txt"
    try:
        import bz2
        import ctypes
        import lzma
        import sqlite3
        import ssl
        import subprocess
        import imageio_ffmpeg
        import numpy as np
        import pandas as pd
        import polars as pl
        import pyarrow as pa
        import requests
        import tqdm
        from scipy import signal
        from demoparser2 import DemoParser
        from core.config import hidden_subprocess_kwargs
        from core.styles import ORDERED_STYLE_IDS, STYLE_TEMPLATES, DirectorConfig
        from ui.main_window import AutoFragmovieApp

        ff = Path(imageio_ffmpeg.get_ffmpeg_exe())
        bg = UI_ASSETS_DIR / "cs2_bg.jpg"
        ico = UI_ASSETS_DIR / "cs2_icon.ico"
        hlae = HLAE_DIR / "HLAE.exe"

        assert ff.exists(), f"Missing bundled ffmpeg: {ff}"
        assert bg.exists(), f"Missing bundled cs2_bg.jpg: {bg}"
        assert ico.exists(), f"Missing bundled cs2_icon.ico: {ico}"

        # Verify bundled ffmpeg executes cleanly without external PATH
        ff_proc = subprocess.run([str(ff), "-version"], capture_output=True, text=True, timeout=10, **hidden_subprocess_kwargs())
        assert ff_proc.returncode == 0, f"Bundled ffmpeg failed: {ff_proc.stderr}"

        # Verify OpenSSL, compression, pyarrow, pandas, and scipy.signal DSP filter
        ssl_ver = ssl.OPENSSL_VERSION
        _ = bz2.compress(b"cs2")
        _ = lzma.compress(b"cs2")
        _ = pa.array([1, 2, 3])
        _ = pd.DataFrame({"tick": [1, 2]})
        _ = pl.DataFrame({"tick": [1, 2], "x": [10.0, 20.0]}).to_pandas()
        sos = signal.butter(2, 100.0, btype="highpass", fs=48000, output="sos")
        _ = signal.sosfilt(sos, np.zeros(1024, dtype=np.float32))
        _ = (ctypes, sqlite3, requests, tqdm)

        demo_info = "skipped"
        if "--test-demo" in sys.argv:
            idx = sys.argv.index("--test-demo")
            if idx + 1 < len(sys.argv):
                dem_p = Path(sys.argv[idx + 1])
                if dem_p.exists():
                    from core.demo_analyzer import analyze_demo

                    res_a = analyze_demo(dem_p)
                    demo_info = f"{res_a.map_name} ({res_a.total_rounds} rounds, {len(res_a.highlights)} highlights, nav_nodes={len(res_a.nav_graph.nodes) if res_a.nav_graph else 0})"

        # Verify CustomTkinter GUI + 7 Style Templates + First-Run Setup Wizard inside frozen EXE
        assert len(ORDERED_STYLE_IDS) == 7 and all(s in STYLE_TEMPLATES for s in ORDERED_STYLE_IDS)
        _ = DirectorConfig.from_style_template("allstar_director_cut")
        app = AutoFragmovieApp()
        for sid in ORDERED_STYLE_IDS:
            app._on_select_style_template(sid, apply_preset_values=True)
        app._on_select_style_template("classic_tactical", apply_preset_values=True)
        app.update_idletasks()
        app.destroy()

        out_log.write_text(
            f"PASS\n"
            f"IS_FROZEN={IS_FROZEN}\n"
            f"APP_ROOT={APP_ROOT}\n"
            f"POLARS={pl.__version__}\n"
            f"STYLES_VERIFIED={len(ORDERED_STYLE_IDS)}\n"
            f"OPENSSL={ssl_ver}\n"
            f"FFMPEG={ff}\n"
            f"BG={bg.exists()} | ICO={ico.exists()} | HLAE={hlae.exists()}\n"
            f"DEMO_PARSE={demo_info}\n",
            encoding="utf-8",
        )
        return 0
    except Exception:
        err_log.write_text(traceback.format_exc(), encoding="utf-8")
        return 1


def main():
    if "--self-test" in sys.argv:
        raise SystemExit(_run_frozen_self_test())
    from ui.main_window import AutoFragmovieApp

    app = AutoFragmovieApp()
    app.mainloop()


if __name__ == "__main__":
    main()
