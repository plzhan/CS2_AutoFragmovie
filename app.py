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

        # Verify bundled ffmpeg executes cleanly without external PATH & HLAE Win32 INI resolves Unicode/Chinese paths!
        ff_proc = subprocess.run([str(ff), "-version"], capture_output=True, text=True, timeout=10, **hidden_subprocess_kwargs())
        assert ff_proc.returncode == 0, f"Bundled ffmpeg failed: {ff_proc.stderr}"
        from core.hlae_runner import _win32_read_hlae_ffmpeg_ini, ensure_hlae_ffmpeg_binding

        bound_ff = ensure_hlae_ffmpeg_binding()
        assert bound_ff.exists(), f"HLAE FFmpeg binding missing: {bound_ff}"
        ini_check = _win32_read_hlae_ffmpeg_ini(HLAE_DIR / "ffmpeg" / "ffmpeg.ini")
        if (HLAE_DIR / "ffmpeg" / "ffmpeg.ini").exists():
            assert ini_check is not None and ini_check.exists(), f"Win32 GetPrivateProfileStringW failed on Chinese path: {ini_check}"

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


def _run_live_capture_verification(demo_arg: str) -> int:
    """Headless end-to-end verification of the frozen EXE inside a Chinese directory (`export_mode='merge'` + `bridge_01`)."""
    import traceback
    from core.config import OUTPUTS_DIR, clean_temp_cache, discover_cs2_root
    from core.demo_analyzer import analyze_demo
    from core.hlae_runner import run_hlae_batch_capture
    from core.strategy_engine import build_inter_multikill_bridges, build_round_edit_plan
    from core.styles import DirectorConfig
    from core.video_composer import compose_export_pipeline

    ok_file = APP_ROOT / "cache" / "tmp" / "live_verify_ok.txt"
    err_file = APP_ROOT / "cache" / "tmp" / "live_verify_err.txt"
    logs: list[str] = []

    def _log(msg: str):
        logs.append(str(msg))

    try:
        cs2_root = discover_cs2_root()
        assert cs2_root is not None, "CS2 root not found"
        res = analyze_demo(Path(demo_arg), log_cb=_log)
        plz_hls = [h for h in res.highlights if h.player_name == "plzhan"]
        chosen = [plz_hls[0], plz_hls[-1]] if len(plz_hls) >= 2 else res.highlights[:2]
        dcfg = DirectorConfig.from_style_template("mvp_blockbuster")
        mvp_hl = max(chosen, key=lambda h: h.score)

        plans = [
            build_round_edit_plan(
                hl=hl,
                prefix=f"r{hl.round_num:02d}_p{i + 1}",
                enable_enemy_pov=dcfg.enable_enemy_pov,
                enable_3d_cam=dcfg.has_any_3d_cam,
                slowmo_factor=dcfg.slowmo_factor,
                director_cfg=dcfg,
                nav_graph=res.nav_graph,
                is_match_mvp=(hl.highlight_id == mvp_hl.highlight_id),
            )
            for i, hl in enumerate(chosen)
        ]
        bridges = build_inter_multikill_bridges(
            nav_graph=res.nav_graph,
            plans=plans,
            enable_3d_cam=True,
            director_cfg=dcfg,
        )
        ticks = run_hlae_batch_capture(
            dem_path=res.dem_path,
            cs2_root=cs2_root,
            plans=plans,
            inter_bridges=bridges,
            capture_fps=60,
            resolution_mode="game_stretched_1080p",
            export_mode="merge",
            log_cb=_log,
        )
        outs = compose_export_pipeline(
            plans=plans,
            exact_start_ticks=ticks,
            output_dir=OUTPUTS_DIR,
            inter_bridges=bridges,
            export_mode="merge",
            capture_fps=60,
            resolution_mode="game_stretched_1080p",
            output_crf=16,
            bgm_mode="builtin",
            auto_clean=True,
            log_cb=_log,
        )
        assert outs and outs[0].exists() and outs[0].stat().st_size > 1_000_000, f"Output invalid: {outs}"
        summary = f"LIVE_CN_FROZEN_VERIFY_OK -> {outs[0]} ({outs[0].stat().st_size / 1048576:.2f} MB)"
        _log(summary)
        clean_temp_cache(keep_extracted_dem=False)
        ok_file.parent.mkdir(parents=True, exist_ok=True)
        ok_file.write_text("\n".join(logs) + "\n", encoding="utf-8")
        return 0
    except Exception:
        err_file.parent.mkdir(parents=True, exist_ok=True)
        err_file.write_text("\n".join(logs) + "\n\n" + traceback.format_exc(), encoding="utf-8")
        return 1


def main():
    if "--self-test" in sys.argv:
        raise SystemExit(_run_frozen_self_test())
    if "--verify-live-capture" in sys.argv:
        idx = sys.argv.index("--verify-live-capture")
        raise SystemExit(_run_live_capture_verification(sys.argv[idx + 1]))
    from ui.main_window import AutoFragmovieApp

    app = AutoFragmovieApp()
    app.mainloop()


if __name__ == "__main__":
    main()
