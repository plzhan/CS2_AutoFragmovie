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

        # Verify HTML5 GPU Web Studio server, static bundle, and 7 Style Templates inside frozen EXE!
        assert len(ORDERED_STYLE_IDS) == 7 and all(s in STYLE_TEMPLATES for s in ORDERED_STYLE_IDS)
        _ = DirectorConfig.from_style_template("allstar_director_cut")

        import json as _json
        import threading as _th
        import urllib.request as _ureq
        from ui.web_studio import WEB_ASSETS_DIR, StudioStateController, create_studio_http_server

        for web_fn in ("index.html", "styles.css", "app.js"):
            assert (WEB_ASSETS_DIR / web_fn).exists(), f"Missing bundled web asset: {WEB_ASSETS_DIR / web_fn}"

        ctrl = StudioStateController(session_token="selftest_tok_v21")
        httpd = create_studio_http_server(ctrl)
        port = httpd.server_address[1]
        st_thread = _th.Thread(target=httpd.serve_forever, daemon=True)
        st_thread.start()
        try:
            for asset_p in ("/", "/styles.css", "/app.js", "/favicon.ico", "/assets/cs2_bg.jpg"):
                with _ureq.urlopen(f"http://127.0.0.1:{port}{asset_p}", timeout=5) as resp:
                    assert resp.status == 200 and len(resp.read()) > 100, f"Asset {asset_p} failed"
            req_boot = _ureq.Request(
                f"http://127.0.0.1:{port}/api/bootstrap",
                headers={"X-Studio-Token": "selftest_tok_v21"},
            )
            with _ureq.urlopen(req_boot, timeout=5) as resp:
                boot_data = _json.loads(resp.read().decode("utf-8"))
                assert boot_data["ok"] and len(boot_data["styles"]) == 7, "Bootstrap check failed"
                assert len(boot_data.get("inter_node_modes") or []) == 3, "Missing inter_node_modes in bootstrap"
                assert len(boot_data.get("hud_corners") or []) == 3, "Missing hud_corners in bootstrap"
                assert "pw" in (boot_data.get("rank_platform_tiers") or {}), "Missing rank_platform_tiers in bootstrap"
        finally:
            httpd.shutdown()
            httpd.server_close()

        from core.audio_engine import analyze_bgm_overview  # noqa: F401
        from core.styles import resolve_effective_rank_badge  # noqa: F401
        from core.video_composer import build_master_collection_plan  # noqa: F401

        out_log.write_text(
            f"PASS\n"
            f"IS_FROZEN={IS_FROZEN}\n"
            f"UI_ENGINE=HTML5_GPU_STUDIO_v2.2.1\n"
            f"APP_ROOT={APP_ROOT}\n"
            f"POLARS={pl.__version__}\n"
            f"STYLES_VERIFIED={len(ORDERED_STYLE_IDS)}\n"
            f"OPENSSL={ssl_ver}\n"
            f"FFMPEG={ff}\n"
            f"BG={bg.exists()} | ICO={ico.exists()} | HLAE={hlae.exists()} | WEB_UI=True\n"
            f"DEMO_PARSE={demo_info}\n",
            encoding="utf-8",
        )
        return 0
    except Exception:
        err_log.write_text(traceback.format_exc(), encoding="utf-8")
        return 1


def _run_live_capture_verification(demo_arg: str) -> int:
    """
    Headless end-to-end v2.1 verification of the frozen EXE inside a Chinese directory:
    Tests 1K Pre-Aim Entry Breakthrough (`enemy_pov_mode='force'`) + Multi-Kill (`enemy_pov_mode='off'`)
    with `export_mode='both'` (standalone 1K MP4 + standalone Multi-Kill MP4 + 3D Bridge Merged MP4).
    """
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
        plz_1k_pre = [h for h in res.highlights if h.player_name == "plzhan" and h.kill_count == 1 and h.is_preaim_or_entry]
        if not plz_1k_pre:
            plz_1k_pre = [h for h in res.highlights if h.kill_count == 1 and h.is_preaim_or_entry]
        plz_2k_or_multi = [h for h in res.highlights if h.player_name == "plzhan" and h.kill_count >= 2 and h.is_preaim_or_entry]
        if not plz_2k_or_multi:
            plz_2k_or_multi = [h for h in res.highlights if h.player_name == "plzhan" and h.kill_count >= 3]

        node_a = plz_1k_pre[0]
        node_b = next((h for h in plz_2k_or_multi if h.round_num != node_a.round_num), res.highlights[-1])
        chosen = sorted([node_a, node_b], key=lambda h: (h.round_num, h.kills[0]["tick"]))

        dcfg = DirectorConfig.from_style_template("classic_tactical")
        mvp_hl = max(chosen, key=lambda h: h.score)

        plans = []
        for i, hl in enumerate(chosen):
            # Explicitly test per-card Victim POV force on the 1K pre-aim node and off on the second node!
            ep_mode = "force" if hl.kill_count == 1 else "off"
            pl = build_round_edit_plan(
                hl=hl,
                prefix=f"v21_r{hl.round_num:02d}_p{i + 1}",
                enable_enemy_pov=(ep_mode != "off"),
                enable_3d_cam=dcfg.has_any_3d_cam,
                slowmo_factor=dcfg.slowmo_factor,
                director_cfg=dcfg,
                nav_graph=res.nav_graph,
                is_match_mvp=(hl.highlight_id == mvp_hl.highlight_id),
                enemy_pov_mode=ep_mode,
            )
            if ep_mode == "force":
                assert any(s.kind == "ENEMY" for s in pl.segments), f"Forced Victim POV missing on {hl.highlight_id}"
            else:
                assert not any(s.kind == "ENEMY" for s in pl.segments), f"Disabled Victim POV leaked on {hl.highlight_id}"
            plans.append(pl)
            _log(f"PLAN [{i + 1}] {hl.highlight_id} ({hl.badge_title}) ep_mode={ep_mode} segs={[s.kind for s in pl.segments]}")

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
            export_mode="both",
            log_cb=_log,
        )
        outs = compose_export_pipeline(
            plans=plans,
            exact_start_ticks=ticks,
            output_dir=OUTPUTS_DIR,
            inter_bridges=bridges,
            export_mode="both",
            capture_fps=60,
            resolution_mode="game_stretched_1080p",
            output_crf=16,
            bgm_mode="builtin",
            auto_clean=True,
            log_cb=_log,
        )
        assert len(outs) == 3 and all(p.exists() and p.stat().st_size > 500_000 for p in outs), f"Outputs invalid: {outs}"
        for p in outs:
            _log(f"LIVE_V21_OUT -> {p} ({p.stat().st_size / 1048576:.2f} MB)")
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
    if "--legacy-tk" in sys.argv:
        from ui.main_window import AutoFragmovieApp

        app = AutoFragmovieApp()
        app.mainloop()
        return

    from ui.web_studio import launch_html5_director_studio

    launch_html5_director_studio()


if __name__ == "__main__":
    main()
