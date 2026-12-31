"""
Native-Aspect Cinematic Video Composer & Split/Merge Collection Exporter.
- Spawns FFmpeg strictly with CREATE_NO_WINDOW (zero flashing CMD windows under pythonw.exe!)
- Preserves game's native aspect ratio & resolution full-frame (e.g. 1280x960 4:3, zero crop, zero black bars!)
  or optional 4:3->16:9 full-screen stretch / 1080p mode
- Dynamically scales libass tactical HUD to match exact output resolution (PlayResX / PlayResY).
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Callable

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .audio_engine import (
    SR,
    decode_external_audio,
    detect_music_beats,
    find_optimal_bgm_start,
    mix_master_soundtrack,
    read_wav,
    snap_impacts_to_beats_extra_lead,
    write_wav,
)
from .config import (
    OUTPUTS_DIR,
    POST_DIR,
    TAKES_DIR,
    TMP_DIR,
    clean_temp_cache,
    enforce_e_drive_temp,
    hidden_subprocess_kwargs,
)
from .demo_analyzer import MultiKillHighlight
from .strategy_engine import EditSegmentSpec, HlaeTakeSpec, InterHighlightBridgePlan, RoundEditPlan
from .styles import DirectorConfig, STYLE_TEMPLATES, get_segment_color_grade, resolve_effective_rank_badge

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
OUT_FPS = 60
MAX_SINGLE_GRAPH_SEGS = 20
_DETECTED_GPU_BACKEND: str | None = None
_GPU_PROBE_LOCK = threading.Lock()


def detect_best_h264_encoder(output_crf: int = 16) -> tuple[str, str, list[str]]:
    """
    Auto-detects available GPU hardware H.264 encoder (NVIDIA NVENC / AMD AMF / Intel QSV),
    falling back seamlessly to multi-core libx264 when no hardware encoder is accessible.
    Returns (backend_id, human_label, ffmpeg_video_codec_args).
    """
    global _DETECTED_GPU_BACKEND
    crf = max(12, min(28, int(output_crf)))

    with _GPU_PROBE_LOCK:
        if _DETECTED_GPU_BACKEND is None:
            TMP_DIR.mkdir(parents=True, exist_ok=True)
            probe_out = TMP_DIR / f"_gpu_enc_probe_{os.getpid()}.mp4"
            candidates = [
                ("h264_nvenc", ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "18", "-b:v", "0"]),
                ("h264_amf", ["-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp", "-qp_i", "18", "-qp_p", "18"]),
                ("h264_qsv", ["-c:v", "h264_qsv", "-global_quality", "18"]),
            ]
            chosen = "libx264"
            for enc_id, test_args in candidates:
                try:
                    r = subprocess.run(
                        [
                            FFMPEG, "-y",
                            "-f", "lavfi", "-i", "testsrc=size=256x256:rate=30:duration=0.2",
                            "-pix_fmt", "yuv420p",
                            *test_args,
                            str(probe_out),
                        ],
                        capture_output=True,
                        timeout=8,
                        **hidden_subprocess_kwargs(),
                    )
                    if r.returncode == 0 and probe_out.exists() and probe_out.stat().st_size > 200:
                        chosen = enc_id
                        break
                except Exception:
                    continue
            try:
                if probe_out.exists():
                    probe_out.unlink()
            except OSError:
                pass
            _DETECTED_GPU_BACKEND = chosen

    backend = _DETECTED_GPU_BACKEND or "libx264"
    if backend == "h264_nvenc":
        nv_cq = min(30, crf + 3)
        return (
            backend,
            "NVIDIA NVENC 显卡硬件加速",
            [
                "-c:v", "h264_nvenc",
                "-preset", "p4",
                "-rc", "vbr",
                "-cq", str(nv_cq),
                "-b:v", "0",
                "-maxrate", "45M",
                "-bufsize", "90M",
                "-pix_fmt", "yuv420p",
            ],
        )
    if backend == "h264_amf":
        amf_qpi = min(30, crf + 4)
        amf_qpp = min(32, crf + 6)
        return (
            backend,
            "AMD AMF 显卡硬件加速",
            [
                "-c:v", "h264_amf",
                "-quality", "balanced",
                "-rc", "cqp",
                "-qp_i", str(amf_qpi),
                "-qp_p", str(amf_qpp),
                "-pix_fmt", "yuv420p",
            ],
        )
    if backend == "h264_qsv":
        return (
            backend,
            "Intel QSV 硬件加速",
            ["-c:v", "h264_qsv", "-preset", "medium", "-global_quality", str(crf + 1), "-pix_fmt", "yuv420p"],
        )
    return (
        "libx264",
        "16线程多核 CPU x264 加速",
        ["-c:v", "libx264", "-preset", "faster", "-crf", str(crf), "-threads", "0", "-pix_fmt", "yuv420p"],
    )


def _run_ffmpeg(cmd: list[str], desc: str = ""):
    res = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        **hidden_subprocess_kwargs(),
    )
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg 处理失败 ({desc}):\n{res.stderr[-2000:]}")
    return res


def _run_ffmpeg_with_progress(
    cmd: list[str],
    total_dur_sec: float,
    progress_cb: Callable[[float, str], None] | None = None,
    task_label: str = "正在压制高清视频",
    cancel_event: threading.Event | None = None,
    desc: str = "",
):
    """
    Runs FFmpeg with `-progress pipe:1 -nostats` so long H.264/AAC encodes and merges stream
    real-time completion percentage and task names to the bottom GUI progress bar!
    """
    if progress_cb is None:
        return _run_ffmpeg(cmd, desc=desc)

    prog_cmd = [cmd[0], "-y", "-progress", "pipe:1", "-nostats"] + [
        a for a in cmd[1:] if a != "-y"
    ]
    proc = subprocess.Popen(
        prog_cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        **hidden_subprocess_kwargs(),
    )

    stderr_chunks: list[str] = []

    def _drain_stderr():
        try:
            if proc.stderr:
                for line in proc.stderr:
                    stderr_chunks.append(line)
                    if len(stderr_chunks) > 120:
                        stderr_chunks.pop(0)
        except Exception:
            pass

    err_t = threading.Thread(target=_drain_stderr, daemon=True)
    err_t.start()

    last_emit = 0.0
    denom_us = max(0.1, float(total_dur_sec)) * 1_000_000.0
    progress_cb(0.0, f"{task_label} (0%)")

    try:
        if proc.stdout:
            for raw_line in proc.stdout:
                if cancel_event and cancel_event.is_set():
                    proc.kill()
                    raise InterruptedError("用户已取消视频压制任务。")
                line = raw_line.strip()
                if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                    val_str = line.split("=", 1)[1].strip()
                    if val_str.lstrip("-").isdigit():
                        us = max(0, int(val_str))
                        frac = min(0.995, us / denom_us)
                        now = time.time()
                        if now - last_emit >= 0.14:
                            last_emit = now
                            progress_cb(frac, f"{task_label} ({frac * 100:.0f}%)")
                elif line == "progress=end":
                    progress_cb(1.0, f"{task_label} (100%)")
        rc = proc.wait()
        err_t.join(timeout=1.5)
        if rc != 0:
            err_tail = "".join(stderr_chunks)[-2000:]
            raise RuntimeError(f"FFmpeg 处理失败 ({desc}):\n{err_tail}")
    finally:
        if proc.poll() is None:
            proc.kill()


def probe_video_info(media_path: Path) -> tuple[int, int, float]:
    """Return (width, height, duration_sec) using hidden FFmpeg probe."""
    res = subprocess.run(
        [FFMPEG, "-i", str(media_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        **hidden_subprocess_kwargs(),
    )
    m_dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", res.stderr)
    if not m_dur:
        raise RuntimeError(f"无法读取媒体时长 {media_path.name}")
    dur = int(m_dur.group(1)) * 3600 + int(m_dur.group(2)) * 60 + float(m_dur.group(3))

    m_dim = re.search(r"Video:.*?\b(\d{3,5})x(\d{3,5})\b", res.stderr)
    w = int(m_dim.group(1)) if m_dim else 1920
    h = int(m_dim.group(2)) if m_dim else 1080
    return w, h, dur


def probe_duration(media_path: Path) -> float:
    return probe_video_info(media_path)[2]


def find_take_media(take_name: str) -> tuple[Path, Path | None]:
    folder = TAKES_DIR / take_name
    if not folder.exists():
        matches = sorted(TAKES_DIR.glob(f"{take_name}*"))
        if matches:
            folder = matches[0]
    vid = folder / "video.mp4"
    wav = folder / "audio.wav"
    if not vid.exists():
        mp4s = list(folder.rglob("*.mp4"))
        if mp4s:
            vid = mp4s[0]
    if not wav.exists():
        wavs = list(folder.rglob("*.wav"))
        if wavs:
            wav = wavs[0]
    if not vid.exists():
        raise FileNotFoundError(f"未找到机位录制素材: {take_name}")
    return vid, (wav if wav.exists() else None)


def _fmt_ass_ts(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60.0
    return f"{h}:{m:02d}:{s:05.2f}"


def _esc_ass_text(raw: str) -> str:
    return (
        str(raw or "")
        .replace(chr(92), "／")
        .replace("{", "［")
        .replace("}", "］")
        .strip()
    )


def _visual_text_units(s: str) -> float:
    total = 0.0
    for ch in str(s or ""):
        total += 1.72 if ord(ch) > 127 else 0.94
    return total


_RANK_TIER_ASS_STYLES: dict[str, dict[str, str]] = {
    "gold": {"fill": "&H00B8FF&", "border": "&H6CE2FF&", "txt": "&H100B06&", "sub": "&H2B1E10&", "icon": "★"},
    "red": {"fill": "&H3B2BF0&", "border": "&H7A70FF&", "txt": "&HFFFFFF&", "sub": "&HDCE2FF&", "icon": "❖"},
    "purple": {"fill": "&HD6268A&", "border": "&HFFA8E2&", "txt": "&HFFFFFF&", "sub": "&HF5DCFF&", "icon": "❖"},
    "cyan": {"fill": "&HC68402&", "border": "&HFFD038&", "txt": "&HFFFFFF&", "sub": "&HFFF0C8&", "icon": "❖"},
    "sky": {"fill": "&HA46803&", "border": "&HFFD278&", "txt": "&HFFFFFF&", "sub": "&HFFE8C8&", "icon": "◈"},
    "silver": {"fill": "&H665545&", "border": "&HD8C8B8&", "txt": "&HF8FAFC&", "sub": "&HE2E8F0&", "icon": "◈"},
}


def _build_broadcast_corner_ass_events(
    timeline: list[dict],
    total_dur: float,
    play_w: int,
    play_h: int,
    hud_corner: str = "bottom_right",
    rank_settings: dict | None = None,
) -> list[dict]:
    if hud_corner == "off" or not timeline:
        return []

    sc = play_h / 1080.0
    px = lambda v: max(1, int(round(v * sc)))
    cfg = rank_settings or {}
    events: list[dict] = []

    blocks: list[dict] = []
    for item in timeline:
        seg: EditSegmentSpec = item["spec"]
        if seg.kind == "MVP_SHOWCASE":
            continue
        r_num = int(getattr(seg, "round_num", 0) or 0)
        owner = str(getattr(seg, "owner_name", "") or "").strip()
        if r_num <= 0:
            continue
        if blocks and blocks[-1]["round_num"] == r_num and blocks[-1]["owner_name"] == owner:
            blocks[-1]["end"] = item["end"]
            blocks[-1]["show_full_hud"] = bool(blocks[-1]["show_full_hud"] or getattr(seg, "show_full_hud", False))
            blocks[-1]["items"].append(item)
        else:
            blocks.append({
                "round_num": r_num,
                "is_pistol": bool(getattr(seg, "is_pistol_round", False)),
                "owner_name": owner,
                "tier_tag": str(getattr(seg, "round_tier_tag", "") or ""),
                "auto_rank": str(getattr(seg, "player_auto_rank", "") or ""),
                "auto_rank_tier": str(getattr(seg, "player_auto_rank_tier", "") or ""),
                "show_full_hud": bool(getattr(seg, "show_full_hud", False)),
                "start": item["start"],
                "end": item["end"],
                "items": [item],
            })

    any_full_hud = any(bool(b.get("show_full_hud")) for b in blocks)
    card_h = px(66)
    slant = px(13)

    for b_idx, blk in enumerate(blocks):
        b_st = max(0.04, float(blk["start"]) + (0.04 if b_idx > 0 else 0.10))
        b_en = min(total_dur - 0.10, float(blk["end"]) - (0.35 if b_idx == len(blocks) - 1 else 0.04))
        if b_en - b_st < 0.25:
            continue

        rank_txt, rank_col_key = resolve_effective_rank_badge(
            cfg,
            auto_rank_text=blk["auto_rank"],
            auto_rank_tier=blk["auto_rank_tier"],
        )
        has_rank = bool(rank_txt)
        r_pal = _RANK_TIER_ASS_STYLES.get(rank_col_key or "cyan", _RANK_TIER_ASS_STYLES["cyan"])

        r_num = blk["round_num"]
        pistol_txt = " · 手枪局" if blk["is_pistol"] else ""
        round_plain = f"ROUND {r_num:02d}{pistol_txt}"
        owner_raw = blk["owner_name"] or "PLAYER"
        owner_short = (owner_raw[:14] + "…") if len(owner_raw) > 15 else owner_raw
        owner_esc = _esc_ass_text(owner_short)
        rank_esc = _esc_ass_text(rank_txt)

        if has_rank:
            crest_w = max(px(96), px(38 + _visual_text_units(rank_txt) * 14.5))
        else:
            crest_w = px(10)

        top_units = _visual_text_units(round_plain) + _visual_text_units(owner_short) + 3.2
        info_w = max(px(236), px(38 + top_units * 12.2))
        card_w = crest_w + info_w

        x0 = max(px(16), play_w - card_w - slant - px(28))
        if hud_corner == "top_right":
            y0 = px(24)
        elif any_full_hud:
            # When CS2 native Combat HUD is active on >=1 node, anchor the fixed corner badge in the clean
            # right-mid zone above CS2's bottom-right Weapon/Utility/Ammo stack & below top-right Killfeed!
            y0 = max(px(240), play_h - card_h - px(396))
        else:
            y0 = play_h - card_h - px(24)

        poly_card = f"m {slant} 0 l {card_w + slant} 0 l {card_w} {card_h} l 0 {card_h}"
        events.append({
            "layer": 0,
            "start": b_st,
            "end": b_en,
            "style": "HudVec",
            "text": (
                rf"{{\an7\pos({x0 + px(4)},{y0 + px(5)})\p1\c&H060402&\1a&H78&\bord0\shad0}}{poly_card}{{\p0}}"
            ),
        })
        events.append({
            "layer": 1,
            "start": b_st,
            "end": b_en,
            "style": "HudVec",
            "text": (
                rf"{{\an7\pos({x0},{y0})\p1\c&H1C1108&\1a&H28&\3c&H68482E&\3a&H20&\bord{max(1.0, round(1.4 * sc, 1))}\shad0}}"
                f"{poly_card}"
                r"{\p0}"
            ),
        })

        if has_rank:
            poly_crest = f"m {slant} 0 l {crest_w + slant} 0 l {crest_w} {card_h} l 0 {card_h}"
            events.append({
                "layer": 2,
                "start": b_st,
                "end": b_en,
                "style": "HudVec",
                "text": (
                    rf"{{\an7\pos({x0},{y0})\p1\c{r_pal['fill']}\1a&H0C&\3c{r_pal['border']}\bord{max(1.0, round(1.5 * sc, 1))}\shad0}}"
                    f"{poly_crest}"
                    r"{\p0}"
                ),
            })
            cx = x0 + (crest_w + slant) // 2
            events.append({
                "layer": 3,
                "start": b_st,
                "end": b_en,
                "style": "HudTxt",
                "text": (
                    rf"{{\an5\pos({cx + px(2)},{y0 + px(16)})\fs{px(10.5)}\c{r_pal['sub']}\bord0\shad0}}RANK · 段位"
                ),
            })
            r_fs = px(19.5) if _visual_text_units(rank_txt) <= 6.3 else px(16.5)
            events.append({
                "layer": 3,
                "start": b_st,
                "end": b_en,
                "style": "HudTxt",
                "text": (
                    rf"{{\an5\pos({cx - px(1)},{y0 + px(43)})\fs{r_fs}\c{r_pal['txt']}\bord0\shad0}}"
                    f"{r_pal['icon']} {rank_esc}"
                ),
            })
        else:
            poly_spine = f"m {slant} 0 l {slant + px(7)} 0 l {px(7)} {card_h} l 0 {card_h}"
            events.append({
                "layer": 2,
                "start": b_st,
                "end": b_en,
                "style": "HudVec",
                "text": rf"{{\an7\pos({x0},{y0})\p1\c&H00B8FF&\1a&H08&\bord0\shad0}}{poly_spine}{{\p0}}",
            })

        tx = x0 + crest_w + px(15)
        pistol_ass = rf"{{\c&H58D4FF&\fs{px(15.5)}}} · 手枪局" if blk["is_pistol"] else ""
        events.append({
            "layer": 3,
            "start": b_st,
            "end": b_en,
            "style": "HudTxt",
            "text": (
                rf"{{\an4\pos({tx + px(3)},{y0 + px(21)})\fs{px(20)}\bord{round(1.6 * sc, 1)}\shad{round(1.0 * sc, 1)}}}"
                rf"{{\c&H00C2FF&}}ROUND {r_num:02d}{pistol_ass}"
                rf"{{\c&H7A6450&}}  |  {{\c&HFFFFFF&}}{owner_esc}"
            ),
        })

        prev_r = blocks[b_idx - 1]["round_num"] if b_idx > 0 else -1
        if b_idx == 0 or r_num != prev_r:
            pop_end = min(b_en, b_st + 1.38)
            if pop_end - b_st >= 0.35:
                pop_w = px(214)
                pop_h = px(26)
                pop_sk = px(7)
                pop_x = x0 + card_w - pop_w + px(6)
                pop_y = (y0 - pop_h - px(6)) if hud_corner != "top_right" else (y0 + card_h + px(6))
                poly_pop = f"m {pop_sk} 0 l {pop_w + pop_sk} 0 l {pop_w} {pop_h} l 0 {pop_h}"
                pop_lbl = f"▶ 开篇回合 · 第 {r_num:02d} 回合" if b_idx == 0 else f"⚡ 切换回合 · 第 {r_num:02d} 回合"
                events.append({
                    "layer": 4,
                    "start": b_st,
                    "end": pop_end,
                    "style": "HudVec",
                    "text": (
                        rf"{{\an7\move({pop_x + px(24)},{pop_y},{pop_x},{pop_y},0,160)\fad(40,260)"
                        rf"\p1\c&H00B8FF&\1a&H0A&\3c&H78E6FF&\bord1\shad0}}{poly_pop}{{\p0}}"
                    ),
                })
                events.append({
                    "layer": 5,
                    "start": b_st,
                    "end": pop_end,
                    "style": "HudTxt",
                    "text": (
                        rf"{{\an5\move({pop_x + pop_w // 2 + px(27)},{pop_y + pop_h // 2},"
                        rf"{pop_x + pop_w // 2 + px(3)},{pop_y + pop_h // 2},0,160)\fad(40,260)"
                        rf"\fs{px(14.5)}\c&H100B06&\bord0\shad0}}{pop_lbl}"
                    ),
                })

        sub_spans: list[tuple[float, float, str, str]] = []
        for item in blk["items"]:
            seg_i: EditSegmentSpec = item["spec"]
            ist = max(b_st, float(item["start"]))
            ien = min(b_en, float(item["end"]))
            if ien - ist < 0.08:
                continue

            base_tier_esc = _esc_ass_text(getattr(seg_i, "round_tier_tag", "") or blk["tier_tag"] or "高光时刻")
            if seg_i.kind == "ENEMY":
                v_nm = _esc_ass_text((getattr(seg_i, "victim_name", "") or "对手")[:12])
                sub_spans.append((ist, ien, rf"{{\c&H5858FF&}}👁 敌方视角  ·  {v_nm}", "&H4236F4&"))
            elif seg_i.kind == "DUEL_3P":
                sub_spans.append((ist, ien, r"{\c&H3096FF&}⚔ 第三视角双人同框博弈", ""))
            elif seg_i.kind == "CAM_BRIDGE_ORBIT":
                sub_spans.append((ist, ien, rf"{{\c&HFFD455&}}🌐 {base_tier_esc}", ""))
            else:
                ffs = item.get("fast_forwards") or []
                cur_s = ist
                for ff0, ff1, ff_spd in ffs:
                    g0 = max(cur_s, min(ien, ff0))
                    g1 = max(g0, min(ien, ff1))
                    if g1 - g0 >= 0.16:
                        if g0 - cur_s >= 0.08:
                            sub_spans.append((cur_s, g0, rf"{{\c&HE2C886&}}◆ {base_tier_esc}", ""))
                        sub_spans.append((
                            g0,
                            g1,
                            rf"{{\c&H00E0FF&}}⏩ 同局转点快进  {ff_spd:.1f}x",
                            "&HFFE000&",
                        ))
                        cur_s = g1
                if ien - cur_s >= 0.08:
                    sub_spans.append((cur_s, ien, rf"{{\c&HE2C886&}}◆ {base_tier_esc}", ""))

        merged_subs: list[list] = []
        for s0, s1, stxt, bar_col in sub_spans:
            if merged_subs and merged_subs[-1][2] == stxt and abs(s0 - merged_subs[-1][1]) <= 0.12:
                merged_subs[-1][1] = s1
            else:
                merged_subs.append([s0, s1, stxt, bar_col])

        for s0, s1, stxt, bar_col in merged_subs:
            if s1 - s0 < 0.08:
                continue
            events.append({
                "layer": 3,
                "start": s0,
                "end": s1,
                "style": "HudTxt",
                "text": (
                    rf"{{\an4\pos({tx},{y0 + px(46)})\fs{px(15)}\bord{round(1.4 * sc, 1)}\shad{round(0.8 * sc, 1)}}}{stxt}"
                ),
            })
            if bar_col:
                bar_h = px(3)
                poly_bar = f"m 0 0 l {info_w} 0 l {info_w} {bar_h} l 0 {bar_h}"
                events.append({
                    "layer": 4,
                    "start": s0,
                    "end": s1,
                    "style": "HudVec",
                    "text": rf"{{\an7\pos({x0 + crest_w},{y0 + card_h - bar_h})\p1\c{bar_col}\1a&H10&\bord0\shad0}}{poly_bar}{{\p0}}",
                })

    return events


def write_ass_overlay(ass_path: Path, events: list[dict], total_dur: float, play_w: int, play_h: int):
    """Generates dynamic PlayResX/PlayResY ASS HUD proportionally scaled to native game resolution."""
    sc = play_h / 1080.0
    sz = lambda px: max(13, int(round(px * sc)))
    mg = lambda px: max(8, int(round(px * sc)))
    ol = lambda px: round(max(1.4, px * sc), 1)

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {play_w}
PlayResY: {play_h}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: HudVec,Microsoft YaHei,{sz(20)},&H00FFFFFF,&H00FFFFFF,&H00583C26,&H00000000,0,0,0,0,100,100,0,0,1,{ol(1.4)},0,7,0,0,0,1
Style: HudTxt,Microsoft YaHei,{sz(20)},&H00FFFFFF,&H0000FFFF,&H00120E0A,&H96000000,-1,0,0,0,100,100,0.8,0,1,{ol(1.6)},{ol(1.0)},7,0,0,0,1
Style: PovPlayer,Microsoft YaHei,{sz(27)},&H00FFFFFF,&H0000FFFF,&H0014100C,&HA8000000,-1,0,0,0,100,100,1.0,0,1,{ol(2.4)},{ol(1.4)},7,{mg(34)},{mg(34)},{mg(22)},1
Style: PovPlayerTag,Microsoft YaHei,{sz(19)},&H0055D4FF,&H0000FFFF,&H00101010,&HA8000000,-1,0,0,0,100,100,1.8,0,1,{ol(2.0)},{ol(1.2)},7,{mg(34)},{mg(34)},{mg(56)},1
Style: PovEnemy,Microsoft YaHei,{sz(27)},&H00E8E8FF,&H000000FF,&H00101024,&HA8000000,-1,0,0,0,100,100,1.0,0,1,{ol(2.4)},{ol(1.4)},7,{mg(34)},{mg(34)},{mg(22)},1
Style: PovEnemyTag,Microsoft YaHei,{sz(19)},&H005050FF,&H000000FF,&H00101020,&HA8000000,-1,0,0,0,100,100,1.8,0,1,{ol(2.0)},{ol(1.2)},7,{mg(34)},{mg(34)},{mg(56)},1
Style: PovCam,Microsoft YaHei,{sz(22)},&H00D8E8F8,&H00FFFFFF,&H00101010,&HA0000000,-1,0,0,0,100,100,2.2,0,1,{ol(2.2)},{ol(1.2)},7,{mg(34)},{mg(34)},{mg(26)},1
Style: KillStamp,Microsoft YaHei,{sz(31)},&H0066E0FF,&H00FFFFFF,&H00101218,&HB0000000,-1,0,0,0,100,100,1.8,0,1,{ol(3.0)},{ol(1.8)},2,{mg(32)},{mg(32)},{mg(32)},1
Style: DangerAlert,Microsoft YaHei,{sz(42)},&H004444FF,&H00FFFFFF,&H000C0C18,&HB8000000,-1,0,0,0,100,100,3.0,0,1,{ol(3.4)},{ol(2.0)},2,{mg(32)},{mg(32)},{mg(118)},1
Style: HeroTitle,Microsoft YaHei,{sz(52)},&H00FFFFFF,&H0066D9FF,&H00101216,&HB8000000,-1,0,0,0,100,100,2.8,0,1,{ol(3.8)},{ol(2.4)},2,{mg(32)},{mg(32)},{mg(112)},1
Style: HeroSub,Microsoft YaHei,{sz(25)},&H0066D9FF,&H00FFFFFF,&H00101216,&HB0000000,-1,0,0,0,100,100,2.0,0,1,{ol(2.6)},{ol(1.6)},2,{mg(32)},{mg(32)},{mg(34)},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header.strip()]
    for ev in events:
        s = _fmt_ass_ts(ev["start"])
        e = _fmt_ass_ts(min(total_dur, ev["end"]))
        lines.append(f"Dialogue: {ev.get('layer', 1)},{s},{e},{ev['style']},,0,0,0,,{ev['text']}")
    ass_path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")


def _load_font(size_px: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        ("msyhbd.ttc", "msyh.ttc", "segoeuib.ttf", "arialbd.ttf", "simhei.ttf")
        if bold
        else ("msyh.ttc", "segoeui.ttf", "arial.ttf", "simhei.ttf")
    )
    for fn in candidates:
        try:
            return ImageFont.truetype(fn, max(10, int(size_px)))
        except Exception:
            continue
    return ImageFont.load_default()


def _render_mvp_rear_plaque_png(plaque_path: Path, meta: dict, play_w: int, play_h: int) -> Path:
    """
    Renders a broadcast-grade 3D-perspective slanted holographic MVP info backplate into the RIGHT-REAR
    background zone (`x = 46%..94%`) behind the left-foreground low-angle upward-gaze protagonist (`x ~ 33%`).
    """
    img = Image.new("RGBA", (play_w, play_h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img, "RGBA")
    sc = play_h / 1080.0
    px = lambda v: int(round(v * sc))

    # Right-rear background anchor box (leaves x = 0..45% completely clear for left-foreground protagonist!)
    x0 = int(play_w * 0.465)
    x1 = int(play_w * 0.945)
    y0 = int(play_h * 0.165)
    card_w = max(320, x1 - x0)
    slant = px(26)  # 3D perspective italic shear

    def _skew_poly(left: int, top: int, right: int, bottom: int, sk: int = slant) -> list[tuple[int, int]]:
        return [(left + sk, top), (right + sk, top), (right, bottom), (left, bottom)]

    # Subtle ambient depth shadow behind rear glass card
    main_h = px(585)
    d.polygon(_skew_poly(x0 + px(10), y0 + px(12), x1 + px(10), y0 + main_h + px(12)), fill=(3, 6, 12, 115))
    # Main dark translucent tactical glass plate
    d.polygon(_skew_poly(x0, y0, x1, y0 + main_h), fill=(9, 15, 26, 178), outline=(200, 138, 20, 215))

    # Subtle internal holographic horizontal scanlines & corner reticles
    for sy in range(y0 + px(18), y0 + main_h - px(12), px(16)):
        prog = (sy - y0) / max(1, main_h)
        sx_shift = int(round(slant * (1.0 - prog)))
        d.line([(x0 + sx_shift + px(14), sy), (x1 + sx_shift - px(14), sy)], fill=(36, 56, 84, 38), width=1)

    # Left glowing Amber-Gold 3D perspective spine rail
    d.polygon(
        [(x0 + slant, y0), (x0 + slant + px(9), y0), (x0 + px(9), y0 + main_h), (x0, y0 + main_h)],
        fill=(255, 184, 0, 245),
    )

    f_rib = _load_font(px(23), bold=True)
    f_rating = _load_font(px(24), bold=True)
    hdr_txt = f"★ {meta.get('header_cn', '全场最佳  //  PLAY OF THE MATCH')}"
    hb = d.textbbox((0, 0), hdr_txt, font=f_rib)
    gold_tag_w = min(card_w - px(140), (hb[2] - hb[0]) + px(54))

    # 1) Top Gold Skewed Ribbon: "★ 全场最佳 // PLAY OF THE MATCH" + Rating Stamp
    rib_h = px(52)
    d.polygon(_skew_poly(x0 + px(16), y0 + px(16), x1 - px(18), y0 + px(16) + rib_h, sk=px(8)), fill=(22, 33, 52, 230))
    d.polygon(
        _skew_poly(x0 + px(16), y0 + px(16), x0 + px(16) + gold_tag_w, y0 + px(16) + rib_h, sk=px(8)),
        fill=(255, 184, 0, 245),
    )
    d.text((x0 + slant + px(28), y0 + px(25)), hdr_txt, font=f_rib, fill=(9, 13, 20, 255))

    rating_txt = f"评级 {meta.get('rating', 'SSS')}"
    rb = d.textbbox((0, 0), rating_txt, font=f_rating)
    rw = rb[2] - rb[0]
    d.text((x1 + slant - rw - px(34), y0 + px(24)), rating_txt, font=f_rating, fill=(0, 194, 255, 255))

    # 2) Giant Protagonist ID + Team Side Pill
    f_sub_cap = _load_font(px(16), bold=True)
    d.text(
        (x0 + slant + px(26), y0 + px(82)),
        "PROTAGONIST  //  MVP PLAYER ID",
        font=f_sub_cap,
        fill=(148, 163, 184, 235),
    )

    player_name = str(meta.get("player_name", "PLAYER"))
    name_sz = px(68)
    f_name = _load_font(name_sz, bold=True)
    max_name_w = card_w - px(195)
    while name_sz > px(32):
        nb = d.textbbox((0, 0), player_name, font=f_name)
        if (nb[2] - nb[0]) <= max_name_w:
            break
        name_sz -= max(2, px(4))
        f_name = _load_font(name_sz, bold=True)

    ny = y0 + px(106)
    # Deep shadow + crisp white-gold hero typography
    d.text((x0 + slant + px(29), ny + px(4)), player_name, font=f_name, fill=(0, 0, 0, 210))
    d.text((x0 + slant + px(26), ny), player_name, font=f_name, fill=(255, 250, 235, 255))

    team_side = str(meta.get("team_side", "CT")).upper()
    team_cn = str(meta.get("team_cn", "CT · 反恐精英"))
    pill_col = (0, 194, 255, 235) if team_side == "CT" else (255, 184, 0, 235)
    f_team = _load_font(px(18), bold=True)
    tb = d.textbbox((0, 0), team_cn, font=f_team)
    tw = tb[2] - tb[0] + px(26)
    px_r = x1 + int(slant * 0.72) - px(26)
    d.rounded_rectangle([px_r - tw, ny + px(16), px_r, ny + px(52)], radius=px(7), fill=(14, 24, 39, 240), outline=pill_col, width=max(1, px(2)))
    d.text((px_r - tw + px(13), ny + px(22)), team_cn, font=f_team, fill=pill_col)

    # Divider laser line with tactical crosshair node
    div_y = y0 + px(202)
    d.line([(x0 + int(slant * 0.65) + px(24), div_y), (x1 + int(slant * 0.65) - px(24), div_y)], fill=(0, 194, 255, 190), width=max(1, px(2)))
    cx_dot = x0 + int(slant * 0.65) + px(34)
    d.ellipse([cx_dot - px(5), div_y - px(5), cx_dot + px(5), div_y + px(5)], fill=(255, 184, 0, 255))

    # 3) Four Rear-Side Structured Telemetry Cards (Weapon, Round Multi-Kill, Headshot/Clutch Stats, Map Zone)
    rows = [
        ("主战枪械  WEAPONRY", str(meta.get("weapons_label", "AK-47")), (255, 184, 0, 255), True),
        ("高光战绩  HIGHLIGHT", str(meta.get("round_label", "")), (241, 245, 249, 255), False),
        ("精准数据  COMBAT DATA", str(meta.get("stats_label", "")), (0, 212, 255, 255), False),
        ("交战战区  BATTLEFIELD", f"{meta.get('arena_label', '')}   ·   战力分 {meta.get('score', 500)}", (203, 213, 225, 245), False),
    ]

    f_row_k = _load_font(px(15), bold=True)
    f_row_v_big = _load_font(px(30), bold=True)
    f_row_v = _load_font(px(23), bold=True)

    cur_y = y0 + px(222)
    row_h = px(76)
    gap_y = px(12)

    for idx_r, (k_lbl, v_lbl, v_col, is_weapon_row) in enumerate(rows):
        h_use = px(84) if is_weapon_row else row_h
        frac_top = (cur_y - y0) / max(1, main_h)
        sx_row = int(round(slant * (1.0 - frac_top)))
        rx0 = x0 + sx_row + px(22)
        rx1 = x1 + sx_row - px(24)
        bg_fill = (20, 31, 49, 215) if is_weapon_row else (14, 22, 36, 195)
        b_col = (255, 184, 0, 200) if is_weapon_row else (38, 58, 88, 175)

        d.polygon(_skew_poly(rx0, cur_y, rx1, cur_y + h_use, sk=px(6)), fill=bg_fill, outline=b_col)
        # Left accent bar on each telemetry row
        bar_c = (255, 184, 0, 255) if is_weapon_row else (0, 194, 255, 220)
        d.polygon(
            [(rx0 + px(6), cur_y), (rx0 + px(12), cur_y), (rx0 + px(6), cur_y + h_use), (rx0, cur_y + h_use)],
            fill=bar_c,
        )

        d.text((rx0 + px(22), cur_y + px(8)), k_lbl, font=f_row_k, fill=(148, 163, 184, 230))
        use_f = f_row_v_big if is_weapon_row else f_row_v
        # Auto-trim or fit value text cleanly inside card width
        val_txt = v_lbl
        max_vw = (rx1 - rx0) - (px(120) if is_weapon_row else px(40))
        if d.textbbox((0, 0), val_txt, font=use_f)[2] > max_vw:
            use_f = _load_font(px(19), bold=True)
        d.text((rx0 + px(22), cur_y + (px(33) if is_weapon_row else px(32))), val_txt, font=use_f, fill=v_col)

        # Draw crisp vector tactical target reticle on the weapon row's right side
        if is_weapon_row:
            tcx = rx1 - px(48)
            tcy = cur_y + h_use // 2 + px(2)
            tr1, tr2 = px(22), px(11)
            d.ellipse([tcx - tr1, tcy - tr1, tcx + tr1, tcy + tr1], outline=(255, 184, 0, 210), width=max(1, px(2)))
            d.ellipse([tcx - tr2, tcy - tr2, tcx + tr2, tcy + tr2], outline=(0, 194, 255, 220), width=max(1, px(2)))
            d.line([(tcx - px(28), tcy), (tcx - px(14), tcy)], fill=(255, 184, 0, 230), width=max(1, px(2)))
            d.line([(tcx + px(14), tcy), (tcx + px(28), tcy)], fill=(255, 184, 0, 230), width=max(1, px(2)))
            d.line([(tcx, tcy - px(28)), (tcx, tcy - px(14))], fill=(255, 184, 0, 230), width=max(1, px(2)))
            d.line([(tcx, tcy + px(14)), (tcx, tcy + px(28))], fill=(255, 184, 0, 230), width=max(1, px(2)))
            d.ellipse([tcx - px(3), tcy - px(3), tcx + px(3), tcy + px(3)], fill=(0, 194, 255, 255))

        cur_y += h_use + gap_y

    plaque_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(plaque_path, format="PNG")
    return plaque_path


def _compute_subclip_pieces(
    seg: EditSegmentSpec,
    take_spec: HlaeTakeSpec,
    actual_take_start_tick: int,
    vid_dur: float,
    tickrate: float,
    extra_pre_sec: float = 0.0,
) -> tuple[float, float, list[float], float | None, list[tuple[float, float, float, float | None]]]:
    tick_shift = actual_take_start_tick - take_spec.start_tick
    t_in = max(0.0, (seg.t_in_ticks_from_take_start - tick_shift) / tickrate - extra_pre_sec)
    t_out = max(t_in + 0.30, min(vid_dur, (seg.t_out_ticks_from_take_start - tick_shift) / tickrate))
    t_in = min(t_in, max(0.0, t_out - 0.28))

    raw_imps = sorted(
        max(t_in, min(t_out, (imp_t - tick_shift) / tickrate))
        for imp_t in seg.impact_ticks_from_take_start
    )
    impacts_abs: list[float] = []
    for imp_v in raw_imps:
        if not impacts_abs or (imp_v - impacts_abs[-1]) >= 0.08:
            impacts_abs.append(imp_v)
    primary_imp_abs = impacts_abs[-1] if impacts_abs else None

    do_timewarp = bool(getattr(seg, "enable_timewarp_bridge", True)) and (seg.kind in ("PLAYER", "PLAYER_FINALE"))

    if seg.kind in ("PLAYER", "PLAYER_FINALE") and impacts_abs:
        raw_pieces: list[tuple[float, float, float, float | None]] = []

        def _append_piece(a0: float, a1: float, sp: float, fl_imp: float | None = None):
            if a1 - a0 <= 1e-3:
                return
            if (
                raw_pieces
                and fl_imp is None
                and raw_pieces[-1][3] is None
                and abs(raw_pieces[-1][2] - sp) < 1e-3
                and abs(a0 - raw_pieces[-1][1]) < 1e-3
            ):
                prev0, _, prev_sp, _ = raw_pieces[-1]
                raw_pieces[-1] = (prev0, a1, prev_sp, None)
            else:
                raw_pieces.append((a0, a1, sp, fl_imp))

        def _emit_gap(g0: float, g1: float):
            gap_d = g1 - g0
            if gap_d <= 1e-3:
                return
            if do_timewarp and gap_d >= 1.38:
                target_scr = min(2.15, max(0.95, 0.72 + 0.24 * math.sqrt(gap_d)))
                if gap_d >= 2.30:
                    ramp_raw = min(0.34, gap_d * 0.16)
                    ramp_spd = 1.95
                    mid_raw = gap_d - 2.0 * ramp_raw
                    rem_scr = max(0.55, target_scr - 2.0 * (ramp_raw / ramp_spd))
                    cruise_spd = round(min(8.5, max(2.25, mid_raw / rem_scr)), 2)
                    _append_piece(g0, g0 + ramp_raw, ramp_spd, None)
                    _append_piece(g0 + ramp_raw, g1 - ramp_raw, cruise_spd, None)
                    _append_piece(g1 - ramp_raw, g1, ramp_spd, None)
                else:
                    cruise_spd = round(min(6.0, max(2.05, gap_d / target_scr)), 2)
                    _append_piece(g0, g1, cruise_spd, None)
            else:
                _append_piece(g0, g1, 1.0, None)

        cur = t_in
        m_imp = len(impacts_abs)
        for j, imp_t in enumerate(impacts_abs):
            is_last_imp = j == (m_imp - 1)
            pre_1x_lead = 1.48 if j > 0 else 2.40
            want_1x_start = max(cur, imp_t - pre_1x_lead)
            if want_1x_start - cur >= 1.38:
                _emit_gap(cur, want_1x_start)
                cur = want_1x_start

            used_slowmo = False
            if seg.slowmo_window is not None:
                pre_w, post_w, base_spd = seg.slowmo_window
                if is_last_imp:
                    use_pre, use_post, use_spd = pre_w, post_w, base_spd
                elif (impacts_abs[j + 1] - imp_t) >= 0.85 and abs(base_spd - 1.0) > 0.04:
                    use_pre = pre_w * 0.85
                    use_post = post_w * 0.78
                    use_spd = min(0.92, base_spd + 0.12)
                else:
                    use_pre, use_post, use_spd = 0.0, 0.0, 1.0

                s0 = max(cur, imp_t - use_pre)
                max_s1 = t_out if is_last_imp else min(t_out, 0.5 * (imp_t + impacts_abs[j + 1]))
                s1 = min(max_s1, imp_t + use_post)
                if s1 - s0 >= 0.10 and abs(use_spd - 1.0) > 0.03:
                    if s0 - cur >= 0.05:
                        _append_piece(cur, s0, 1.0, None)
                    _append_piece(s0, s1, use_spd, imp_t)
                    cur = s1
                    used_slowmo = True

            if not used_slowmo:
                flash_end = min(t_out, max(cur + 0.08, imp_t + 0.24))
                if not is_last_imp:
                    flash_end = min(flash_end, 0.5 * (imp_t + impacts_abs[j + 1]))
                if flash_end - cur >= 0.04:
                    _append_piece(cur, flash_end, 1.0, imp_t)
                    cur = flash_end

            post_hold_lim = t_out if is_last_imp else min(t_out, impacts_abs[j + 1] - 0.10)
            hold_end = min(post_hold_lim, max(cur, imp_t + 0.78))
            if hold_end - cur >= 0.05:
                _append_piece(cur, hold_end, 1.0, None)
                cur = hold_end

        if t_out - cur >= 0.04:
            if do_timewarp and seg.kind != "PLAYER_FINALE" and (t_out - cur) >= 2.10:
                _emit_gap(cur, t_out - 0.24)
                _append_piece(t_out - 0.24, t_out, 1.0, None)
            else:
                _append_piece(cur, t_out, 1.0, None)

        if raw_pieces:
            return t_in, t_out, impacts_abs, primary_imp_abs, raw_pieces

    pieces: list[tuple[float, float, float, float | None]] = []
    if primary_imp_abs is not None and seg.slowmo_window is not None:
        pre_w, post_w, spd = seg.slowmo_window
        s0 = max(t_in, primary_imp_abs - pre_w)
        s1 = min(t_out, primary_imp_abs + post_w)
        if s1 - s0 >= 0.10 and abs(spd - 1.0) > 0.03:
            if s0 - t_in >= 0.08:
                pieces.append((t_in, s0, 1.0, None))
            pieces.append((s0, s1, spd, primary_imp_abs))
            if t_out - s1 >= 0.08:
                pieces.append((s1, t_out, 1.0, None))

    if not pieces:
        uni_spd = max(0.25, min(1.5, float(getattr(seg, "uniform_speed", 1.0))))
        pieces = [(t_in, t_out, uni_spd, primary_imp_abs)]
    return t_in, t_out, impacts_abs, primary_imp_abs, pieces


def _subclip_cache_key(
    seg: EditSegmentSpec,
    actual_take_start_tick: int,
    capture_fps: int,
    resolution_mode: str,
    extra_pre_sec: float,
) -> str:
    payload = {
        "v": "2.2.1",
        "take": seg.take_name,
        "act_st": int(actual_take_start_tick),
        "kind": seg.kind,
        "in": int(seg.t_in_ticks_from_take_start),
        "out": int(seg.t_out_ticks_from_take_start),
        "imp": list(seg.impact_ticks_from_take_start),
        "sw": list(seg.slowmo_window) if seg.slowmo_window else None,
        "uspd": round(float(getattr(seg, "uniform_speed", 1.0)), 3),
        "tw": bool(getattr(seg, "enable_timewarp_bridge", True)),
        "grade": getattr(seg, "color_grade_id", "classic_vivid"),
        "flash": round(float(getattr(seg, "impact_flash_boost", 0.13)), 3),
        "res": resolution_mode,
        "fps": int(capture_fps),
        "lead": round(float(extra_pre_sec), 2),
        "mvp": getattr(seg, "mvp_plaque_meta", None),
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:16]


def _render_subclip(
    work_dir: Path,
    seg: EditSegmentSpec,
    take_spec: HlaeTakeSpec,
    actual_take_start_tick: int,
    tickrate: float,
    capture_fps: int,
    resolution_mode: str = "game_native",
    extra_pre_sec: float = 0.0,
    media_info_override: tuple[Path, Path | None, int, int, float] | None = None,
    shared_cache: dict[str, dict] | None = None,
    cache_lock=None,
) -> dict:
    """
    Fused Single-Invocation Subclip Renderer:
    - Reuses already-rendered subclips from `shared_cache` across `split` and `merge` exports (0ms cache hit!)
    - Combines multi-piece bullet-time speed ramps + audio time-stretching into 1 single FFmpeg process
      using ultrafast CRF 13 intermediate intra-friendly encoding (8x fewer process spawns).
    """
    ckey = _subclip_cache_key(seg, actual_take_start_tick, capture_fps, resolution_mode, extra_pre_sec)
    if shared_cache is not None:
        if cache_lock is not None:
            with cache_lock:
                hit = shared_cache.get(ckey)
        else:
            hit = shared_cache.get(ckey)
        if hit is not None and hit["video"].exists() and hit["audio"].exists():
            return {**hit, "spec": seg}

    if media_info_override is not None:
        vid_path, wav_path, in_w, in_h, vid_dur = media_info_override
    else:
        vid_path, wav_path = find_take_media(seg.take_name)
        in_w, in_h, vid_dur = probe_video_info(vid_path)

    _, _, impacts_abs, primary_imp_abs, pieces = _compute_subclip_pieces(
        seg, take_spec, actual_take_start_tick, vid_dur, tickrate, extra_pre_sec=extra_pre_sec
    )

    grade = get_segment_color_grade(getattr(seg, "color_grade_id", "classic_vivid"), seg.kind)
    flash_amp = float(getattr(seg, "impact_flash_boost", 0.13))

    if resolution_mode == "game_stretched_1080p":
        scale_vf = "scale=1920:1080:flags=lanczos,setsar=1:1"
        out_w, out_h = 1920, 1080
    else:
        out_w = (in_w // 2) * 2
        out_h = (in_h // 2) * 2
        scale_vf = f"scale={out_w}:{out_h},setsar=1:1" if (out_w != in_w or out_h != in_h) else "setsar=1:1"

    target_dir = (POST_DIR / "_subclip_cache") if shared_cache is not None else work_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    file_stem = f"sc_{ckey}" if shared_cache is not None else seg.seg_id

    plaque_png: Path | None = None
    if seg.kind == "MVP_SHOWCASE" and getattr(seg, "mvp_plaque_meta", None):
        plaque_png = _render_mvp_rear_plaque_png(
            target_dir / f"{file_stem}_plaque.png",
            seg.mvp_plaque_meta,
            out_w,
            out_h,
        )

    mapped_impacts: list[float] = []
    raw_ff_spans: list[tuple[float, float, float]] = []
    acc_dur_est = 0.0
    vf_branches: list[str] = []
    af_branches: list[str] = []

    for p0, p1, spd, flash_imp_t in pieces:
        piece_out_dur = (p1 - p0) / spd
        for imp_a in impacts_abs:
            if p0 - 1e-3 <= imp_a <= p1 + 1e-3:
                mapped_impacts.append(acc_dur_est + max(0.0, (imp_a - p0) / spd))
        if spd >= 1.75:
            raw_ff_spans.append((acc_dur_est, acc_dur_est + piece_out_dur, float(spd)))
        acc_dur_est += piece_out_dur

        flash_expr = ""
        if flash_imp_t is not None:
            local_imp = max(0.0, (float(flash_imp_t) - p0) / spd)
            flash_expr = f",eq=brightness='{flash_amp:.3f}*exp(-14*max(0,t-{local_imp:.3f}))':eval=frame"

        if spd >= 1.75:
            vf_b = (
                f"trim=start={p0:.4f}:end={p1:.4f},setpts=(PTS-STARTPTS)/{spd:.4f},"
                f"tmix=frames=3:weights='1 2 1',fps={OUT_FPS},"
                f"{scale_vf},{grade}{flash_expr},format=yuv420p,settb=AVTB,setpts=PTS-STARTPTS"
            )
        elif abs(spd - 1.0) < 1e-3 and capture_fps >= 100:
            vf_b = (
                f"trim=start={p0:.4f}:end={p1:.4f},setpts=PTS-STARTPTS,"
                f"tmix=frames=2:weights='1 1',fps={OUT_FPS},"
                f"{scale_vf},{grade}{flash_expr},format=yuv420p,settb=AVTB,setpts=PTS-STARTPTS"
            )
        elif spd < 0.99 and capture_fps < 100:
            vf_b = (
                f"trim=start={p0:.4f}:end={p1:.4f},setpts=(PTS-STARTPTS)/{spd:.4f},"
                f"framerate=fps={OUT_FPS}:interp_start=15:interp_end=240:scene=8.2,"
                f"{scale_vf},{grade}{flash_expr},fps={OUT_FPS},format=yuv420p,settb=AVTB,setpts=PTS-STARTPTS"
            )
        else:
            vf_b = (
                f"trim=start={p0:.4f}:end={p1:.4f},setpts=(PTS-STARTPTS)/{spd:.4f},fps={OUT_FPS},"
                f"{scale_vf},{grade}{flash_expr},format=yuv420p,settb=AVTB,setpts=PTS-STARTPTS"
            )
        vf_branches.append(vf_b)

        if abs(spd - 1.0) < 1e-3:
            af_b = f"atrim=start={p0:.4f}:end={p1:.4f},asetpts=PTS-STARTPTS,aresample={SR},pan=stereo|c0=c0|c1=c1"
        elif spd > 1.05:
            rem_s = float(spd)
            at_parts: list[str] = []
            while rem_s > 2.0:
                at_parts.append("atempo=2.0")
                rem_s /= 2.0
            if abs(rem_s - 1.0) > 0.01:
                at_parts.append(f"atempo={max(0.5, rem_s):.4f}")
            at_chain = (",".join(at_parts) + ",") if at_parts else ""
            ff_vol = ",volume=0.28" if spd >= 1.75 else ""
            af_b = (
                f"atrim=start={p0:.4f}:end={p1:.4f},asetpts=PTS-STARTPTS,"
                f"aresample={SR},{at_chain}pan=stereo|c0=c0|c1=c1{ff_vol}"
            )
        else:
            af_b = (
                f"atrim=start={p0:.4f}:end={p1:.4f},asetpts=PTS-STARTPTS,"
                f"aresample={SR},asetrate={int(SR * spd)},aresample={SR},pan=stereo|c0=c0|c1=c1"
            )
        af_branches.append(af_b)

    out_vid = target_dir / f"{file_stem}_v.mp4"
    out_wav = target_dir / f"{file_stem}_a.wav"
    has_wav = bool(wav_path and wav_path.exists())
    k_pieces = len(pieces)

    cmd = [FFMPEG, "-y", "-i", str(vid_path)]
    fc_parts: list[str] = []

    if k_pieces == 1:
        if plaque_png is not None:
            cmd.extend(["-loop", "1", "-t", f"{acc_dur_est + 0.50:.3f}", "-i", str(plaque_png)])
            aud_idx = 2
            fo_st = max(0.55, acc_dur_est - 0.42)
            fc_parts.append(
                f"[0:v]{vf_branches[0]}[base];"
                f"[1:v]format=rgba,fade=t=in:st=0.14:d=0.38:alpha=1,fade=t=out:st={fo_st:.3f}:d=0.32:alpha=1[ov];"
                f"[base][ov]overlay=x='if(lt(t\\,0.48)\\,44*pow(1-t/0.48\\,2)\\,0)':y=0:shortest=1,format=yuv420p[vout]"
            )
        else:
            aud_idx = 1
            fc_parts.append(f"[0:v]{vf_branches[0]}[vout]")

        if has_wav:
            cmd.extend(["-i", str(wav_path)])
            fc_parts.append(f"[{aud_idx}:a]{af_branches[0]}[aout]")
    else:
        aud_idx = 1
        v_splits = "".join(f"[vs{i}]" for i in range(k_pieces))
        fc_parts.append(f"[0:v]split={k_pieces}{v_splits}")
        for i, vfb in enumerate(vf_branches):
            fc_parts.append(f"[vs{i}]{vfb}[vp{i}]")
        v_ins = "".join(f"[vp{i}]" for i in range(k_pieces))
        fc_parts.append(f"{v_ins}concat=n={k_pieces}:v=1:a=0[vout]")

        if has_wav:
            cmd.extend(["-i", str(wav_path)])
            a_splits = "".join(f"[as{i}]" for i in range(k_pieces))
            fc_parts.append(f"[{aud_idx}:a]asplit={k_pieces}{a_splits}")
            for i, afb in enumerate(af_branches):
                fc_parts.append(f"[as{i}]{afb}[ap{i}]")
            a_ins = "".join(f"[ap{i}]" for i in range(k_pieces))
            fc_parts.append(f"{a_ins}concat=n={k_pieces}:v=0:a=1[aout]")

    cmd.extend([
        "-filter_complex", ";".join(fc_parts),
        "-map", "[vout]",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "13", "-threads", "4",
        str(out_vid),
    ])
    if has_wav:
        cmd.extend(["-map", "[aout]", "-c:a", "pcm_s16le", str(out_wav)])

    _run_ffmpeg(cmd, desc=f"fused_subclip {seg.seg_id}")

    actual_dur = probe_duration(out_vid)
    if not has_wav:
        write_wav(out_wav, np.zeros((max(1, int(actual_dur * SR)), 2), dtype=np.float32))

    dedup_imp = []
    for mi in sorted(mapped_impacts):
        if not dedup_imp or abs(mi - dedup_imp[-1]) > 0.08:
            dedup_imp.append(mi)

    merged_ffs: list[tuple[float, float, float]] = []
    for f0, f1, fspd in raw_ff_spans:
        if merged_ffs and (f0 - merged_ffs[-1][1]) <= 0.06:
            p_f0, _, p_max = merged_ffs[-1]
            merged_ffs[-1] = (p_f0, f1, max(p_max, fspd))
        else:
            merged_ffs.append((f0, f1, fspd))

    result_core = {
        "video": out_vid,
        "audio": out_wav,
        "width": out_w,
        "height": out_h,
        "duration": actual_dur,
        "impacts_rel": dedup_imp,
        "fast_forwards_rel": merged_ffs,
    }
    if shared_cache is not None:
        if cache_lock is not None:
            with cache_lock:
                shared_cache[ckey] = result_core
        else:
            shared_cache[ckey] = result_core

    return {**result_core, "spec": seg}


_SEG_KIND_LABELS = {
    "MVP_SHOWCASE": "全场最佳低机位仰拍慢镜+后侧铭牌",
    "CAM_INTRO": "开场 120°弧线环绕入眼",
    "CAM_GLOBAL_DROP": "开场全局高空鸟瞰俯冲入眼",
    "CAM_OTS_INTRO": "开场越肩战术潜行推进",
    "CAM_GLOBAL_OVERVIEW": "交火全局战场态势俯瞰",
    "DUEL_3P": "对枪第三人称双人同框博弈",
    "CAM_BRIDGE_ORBIT": "跨多杀移步接120°弧线入眼",
    "CAM_OUTRO": "终章高空拉远凝视目标",
    "CAM_FLYTHROUGH": "跨多杀 3D 移步换境",
    "CLUTCH_CAM": "残局 3D 战术机位",
    "ENEMY": "敌方第一视角",
    "PLAYER": "主角第一视角",
    "PLAYER_FINALE": "主角终结击杀视角",
}

_TRANS_LABELS = {
    "fadewhite": "高能闪白冲击",
    "hblur": "水平动态模糊",
    "whip_blur_left": "左向动模急甩",
    "whip_blur_right": "右向动模急甩",
    "zoomin": "空间推进衔接",
    "fade": "平滑叠化",
}


def _build_xfade_filter_expr(
    clip_transitions: list[tuple[float, str, float]],
    out_label: str = "vxf",
) -> tuple[str, float]:
    """
    Constructs a single-pass unified FFmpeg `xfade` DAG across `M >= 2` video inputs `[0:v]..[M-1:v]`,
    decoding each clip ONCE and eliminating O(M^2) intermediate cascade re-encodes.
    `clip_transitions`: list of `(clip_duration_sec, transition_out_code, transition_out_dur_sec)`.
    """
    cur_lbl = "0:v"
    cur_len = float(clip_transitions[0][0])
    stages: list[str] = []
    m = len(clip_transitions)

    for k in range(1, m):
        raw_trans = clip_transitions[k - 1][1] or "fade"
        tdur = max(0.06, float(clip_transitions[k - 1][2]))
        offset = max(0.05, cur_len - tdur)
        dst = out_label if (k == m - 1) else f"vx{k}"

        if raw_trans in ("whip_blur_left", "whip_blur_right"):
            xf_name = "smoothleft" if raw_trans == "whip_blur_left" else "smoothright"
            b0 = max(0.0, offset - 0.02)
            b1 = offset + tdur + 0.02
            stages.append(
                f"[{cur_lbl}][{k}:v]xfade=transition={xf_name}:duration={tdur:.4f}:offset={offset:.4f},"
                f"boxblur=luma_radius=12:luma_power=2:chroma_radius=6:chroma_power=1:enable='between(t,{b0:.3f},{b1:.3f})'"
                f"[{dst}]"
            )
        else:
            stages.append(f"[{cur_lbl}][{k}:v]xfade=transition={raw_trans}:duration={tdur:.4f}:offset={offset:.4f}[{dst}]")

        cur_len = offset + float(clip_transitions[k][0])
        cur_lbl = dst

    return ";".join(stages), cur_len


def compose_single_round(
    plan: RoundEditPlan,
    exact_start_ticks: dict[str, int],
    out_mp4: Path,
    capture_fps: int = 120,
    resolution_mode: str = "game_native",
    output_crf: int = 16,
    custom_bgm_bundle: dict | None = None,
    bgm_volume: float = 0.80,
    bgm_start_mode: str = "auto",
    bgm_start_sec: float = 0.0,
    hud_corner: str = "bottom_right",
    rank_settings: dict | None = None,
    log_cb: Callable[[str], None] | None = None,
    sub_progress_cb: Callable[[float, str], None] | None = None,
    task_scope_label: str = "",
    cancel_event: threading.Event | None = None,
    shared_subclip_cache: dict[str, dict] | None = None,
    shared_probe_cache: dict[str, tuple[Path, Path | None, int, int, float]] | None = None,
) -> Path:
    """
    Turbo Multi-Core + GPU Single-Pass Round/Master Composer:
      1) Pre-probes unique takes & computes exact beat-snap lead extensions analytically (<0.2s)
      2) Dispatches all subclip trims/slow-mo interpolations concurrently across CPU worker threads (with shared cache!)
      3) Synthesizes beat-aligned master audio & ASS tactical HUD
      4) Executes ALL `xfade` transitions + ASS HUD + fade-to-black + audio muxing in ONE single GPU-accelerated pass!
    """
    hl = plan.highlight
    scope = f"{task_scope_label} · " if task_scope_label else ""
    r_work = POST_DIR / plan.highlight.highlight_id
    if r_work.exists():
        shutil.rmtree(r_work, ignore_errors=True)
    r_work.mkdir(parents=True, exist_ok=True)

    take_map = {t.take_name: t for t in plan.takes}

    rel_beats = np.array([], dtype=np.float64)
    bgm_offset = 0.0

    if custom_bgm_bundle is not None:
        est_t = 0.0
        est_impacts = []
        for s in plan.segments:
            raw_d = max(0.4, (s.t_out_ticks_from_take_start - s.t_in_ticks_from_take_start) / hl.tickrate)
            if s.slowmo_window:
                pw, qw, spd = s.slowmo_window
                raw_d += (pw + qw) * (1.0 / spd - 1.0)
            elif abs(float(getattr(s, "uniform_speed", 1.0)) - 1.0) > 0.03:
                raw_d = raw_d / max(0.25, float(s.uniform_speed))
            if s.impact_ticks_from_take_start:
                imp_rel_est = (s.impact_ticks_from_take_start[-1] - s.t_in_ticks_from_take_start) / hl.tickrate
                w = 1.5 if s.kind == "PLAYER_FINALE" else (1.1 if s.kind in ("PLAYER", "DUEL_3P") else 0.7)
                est_impacts.append((est_t + max(0.05, imp_rel_est), w))
            est_t += raw_d - s.transition_dur

        song_dur = max(0.5, len(custom_bgm_bundle["stereo"]) / SR)
        if bgm_start_mode == "from_zero":
            bgm_offset = 0.0
            cue_desc = "从音乐开头 00:00 完整起播"
        elif bgm_start_mode == "manual":
            bgm_offset = max(0.0, min(max(0.0, song_dur - 1.0), float(bgm_start_sec)))
            cue_desc = f"按用户指定起点 {bgm_offset:.2f}s 连贯起播"
        else:
            bgm_offset = find_optimal_bgm_start(
                custom_bgm_bundle["stereo"],
                custom_bgm_bundle["env"],
                custom_bgm_bundle["hop_sec"],
                est_t,
                est_impacts,
            )
            cue_desc = f"智能副歌/高潮起点 {bgm_offset:.2f}s 连贯起播"
        rel_beats = custom_bgm_bundle["beats"] - bgm_offset
        if log_cb:
            log_cb(f"  ♪ 全片配乐锁定（{cue_desc}，一气呵成不切歌），正在并发渲染分镜与鼓点对齐...")

    # 1) Pre-probe distinct take files in timeline playback order (cached across split & merge!)
    probe_map = shared_probe_cache if shared_probe_cache is not None else {}
    unique_tnames = list(dict.fromkeys(s.take_name for s in plan.segments if s.take_name not in probe_map))
    if unique_tnames:
        def _probe_one(tn: str):
            vp, wp = find_take_media(tn)
            iw, ih, vd = probe_video_info(vp)
            return tn, (vp, wp, iw, ih, vd)

        with ThreadPoolExecutor(max_workers=min(6, len(unique_tnames))) as p_pool:
            for tn, info_tup in p_pool.map(_probe_one, unique_tnames):
                probe_map[tn] = info_tup

    # 2) Compute exact analytical beat-snap `extra_lead` for every segment up front so all subclips run in parallel!
    n_segs = max(1, len(plan.segments))
    extra_leads: list[float] = [0.0] * len(plan.segments)
    t_cursor_est = 0.0
    for idx, seg in enumerate(plan.segments):
        tspec = take_map[seg.take_name]
        act_start = exact_start_ticks.get(seg.take_name, tspec.start_tick)
        _, _, _, _, vid_dur = probe_map[seg.take_name]

        lead = 0.0
        if len(rel_beats) > 0 and idx > 0 and seg.kind in ("PLAYER", "PLAYER_FINALE") and seg.impact_ticks_from_take_start:
            nom_imp = (seg.impact_ticks_from_take_start[-1] - seg.t_in_ticks_from_take_start) / hl.tickrate
            if seg.slowmo_window:
                pw, _, spd = seg.slowmo_window
                nom_imp = max(0.0, nom_imp - pw) + pw / spd
            lead = snap_impacts_to_beats_extra_lead(rel_beats, t_cursor_est + nom_imp, max_shift_sec=0.22)
        extra_leads[idx] = lead

        _, _, _, _, est_pieces = _compute_subclip_pieces(seg, tspec, act_start, vid_dur, hl.tickrate, extra_pre_sec=lead)
        est_seg_dur = sum((p1 - p0) / spd for p0, p1, spd, _ in est_pieces)
        if idx < len(plan.segments) - 1:
            t_cursor_est += est_seg_dur - seg.transition_dur

    # 3) Multi-Core Parallel Subclip Rendering Pool (with zero-cost cache hits!)
    max_workers = min(5, max(2, (os.cpu_count() or 8) // 3), n_segs)
    if sub_progress_cb:
        sub_progress_cb(0.03, f"{scope}正在 {max_workers} 路多核并发裁切与慢放补帧 (共 {n_segs} 段分镜)...")

    rendered: list[dict | None] = [None] * len(plan.segments)
    cache_lock = threading.Lock()
    done_counter = 0

    def _worker_subclip(idx_s: int):
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("用户已取消剪辑合成。")
        seg_s = plan.segments[idx_s]
        tspec_s = take_map[seg_s.take_name]
        act_st_s = exact_start_ticks.get(seg_s.take_name, tspec_s.start_tick)
        rc_s = _render_subclip(
            r_work,
            seg_s,
            tspec_s,
            act_st_s,
            hl.tickrate,
            capture_fps,
            resolution_mode=resolution_mode,
            extra_pre_sec=extra_leads[idx_s],
            media_info_override=probe_map[seg_s.take_name],
            shared_cache=shared_subclip_cache,
            cache_lock=cache_lock,
        )
        return idx_s, rc_s

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(_worker_subclip, i) for i in range(len(plan.segments))]
        for fut in as_completed(futures):
            if cancel_event and cancel_event.is_set():
                raise InterruptedError("用户已取消剪辑合成。")
            idx_done, rc_done = fut.result()
            rendered[idx_done] = rc_done
            done_counter += 1
            if sub_progress_cb:
                kind_cn = _SEG_KIND_LABELS.get(rc_done["spec"].kind, rc_done["spec"].kind)
                sub_progress_cb(
                    0.03 + 0.45 * (done_counter / n_segs),
                    f"{scope}多核并发补帧已完成 [{done_counter}/{n_segs}]: {kind_cn}",
                )

    rendered_clean: list[dict] = [r for r in rendered if r is not None]
    play_w = rendered_clean[0]["width"]
    play_h = rendered_clean[0]["height"]

    # 4) Build exact Master Timeline from rendered subclip durations (BEFORE running xfade!)
    timeline = []
    t_cur = 0.0
    for idx, rc in enumerate(rendered_clean):
        seg: EditSegmentSpec = rc["spec"]
        tdur = max(0.06, float(seg.transition_dur)) if (idx < len(rendered_clean) - 1 and seg.transition_dur > 0) else 0.0
        s_start = t_cur
        s_end = s_start + rc["duration"]
        timeline.append({
            "rc": rc,
            "spec": seg,
            "start": s_start,
            "end": s_end,
            "impacts": [s_start + ir for ir in rc["impacts_rel"]],
            "fast_forwards": [(s_start + f0, s_start + f1, fspd) for f0, f1, fspd in (rc.get("fast_forwards_rel") or [])],
            "tdur_out": tdur,
        })
        if idx < len(rendered_clean) - 1:
            t_cur = max(0.05, s_end - tdur)

    if sub_progress_cb:
        sub_progress_cb(0.50, f"{scope}正在对齐音乐鼓点、合成音效与侧链闪避混音...")
    total_dur = timeline[-1]["end"]
    n_samples = int(math.ceil(total_dur * SR)) + SR // 4
    game_master = np.zeros((n_samples, 2), dtype=np.float32)

    impact_times: list[tuple[float, float]] = []
    whoosh_times: list[float] = []
    heartbeat_ranges: list[tuple[float, float]] = []
    flythrough_ranges: list[tuple[float, float]] = []
    climax_time: float | None = None
    ass_events: list[dict] = []

    for idx, item in enumerate(timeline):
        seg: EditSegmentSpec = item["spec"]
        arr = read_wav(item["rc"]["audio"]).copy()
        if seg.kind == "CAM_FLYTHROUGH":
            arr *= 0.42
            flythrough_ranges.append((item["start"], item["end"]))
        elif seg.kind == "MVP_SHOWCASE":
            arr *= 0.46
            impact_times.append((item["start"] + 0.22, 0.95))
            flythrough_ranges.append((item["start"], min(item["end"], item["start"] + 1.4)))
        elif seg.kind in ("CAM_GLOBAL_DROP", "CAM_GLOBAL_OVERVIEW"):
            arr *= 0.50
            flythrough_ranges.append((item["start"], item["end"]))
        elif seg.kind == "CAM_BRIDGE_ORBIT":
            arr *= 0.52
            seg_span = item["end"] - item["start"]
            flythrough_ranges.append((item["start"], item["start"] + seg_span * 0.55))
        elif seg.kind == "CAM_OUTRO":
            arr *= 0.55
        i0 = max(0, int(item["start"] * SR))
        fi_s = timeline[idx - 1]["tdur_out"] if idx > 0 else 0.25
        fo_s = item["tdur_out"] if idx < len(timeline) - 1 else 1.15
        n_fi = min(len(arr), max(1, int(fi_s * SR)))
        n_fo = min(len(arr), max(1, int(fo_s * SR)))
        arr[:n_fi] *= np.linspace(0.0, 1.0, n_fi, dtype=np.float32)[:, None]
        arr[-n_fo:] *= np.linspace(1.0, 0.0, n_fo, dtype=np.float32)[:, None]
        i1 = min(n_samples, i0 + len(arr))
        if i1 > i0:
            game_master[i0:i1] += arr[: i1 - i0]

        if idx > 0:
            whoosh_times.append(item["start"])
        if seg.heartbeat:
            heartbeat_ranges.append((item["start"], item["end"]))

        for imp_g in item["impacts"]:
            if seg.kind == "PLAYER_FINALE":
                climax_time = imp_g
                impact_times.append((imp_g, 1.45))
            elif seg.kind == "ENEMY":
                impact_times.append((imp_g, 0.80))
            else:
                impact_times.append((imp_g, 1.15))

        for ff_g0, ff_g1, _ in item.get("fast_forwards") or []:
            if ff_g1 - ff_g0 >= 0.25:
                flythrough_ranges.append((ff_g0, ff_g1))

    ass_events = _build_broadcast_corner_ass_events(
        timeline=timeline,
        total_dur=total_dur,
        play_w=play_w,
        play_h=play_h,
        hud_corner=hud_corner,
        rank_settings=rank_settings,
    )

    game_master = game_master[: int(total_dur * SR)]

    if custom_bgm_bundle is not None and bgm_start_mode == "auto":
        bgm_offset = find_optimal_bgm_start(
            custom_bgm_bundle["stereo"],
            custom_bgm_bundle["env"],
            custom_bgm_bundle["hop_sec"],
            total_dur,
            impact_times,
        )

    master_audio = mix_master_soundtrack(
        total_dur=total_dur,
        game_track=game_master,
        impact_times=impact_times,
        whoosh_times=whoosh_times,
        heartbeat_ranges=heartbeat_ranges,
        climax_time=climax_time,
        custom_bgm_stereo=custom_bgm_bundle["stereo"] if custom_bgm_bundle else None,
        custom_bgm_offset_sec=bgm_offset,
        bgm_volume=bgm_volume,
        flythrough_ranges=flythrough_ranges,
    )
    master_wav = r_work / "master_mix.wav"
    write_wav(master_wav, master_audio)

    ass_path = r_work / "hud.ass"
    write_ass_overlay(ass_path, ass_events, total_dur, play_w=play_w, play_h=play_h)
    ass_esc = ass_path.as_posix().replace(":", r"\:")

    # 5) Unified Single-Pass `xfade` DAG + ASS HUD + Fade-to-Black + Hardware GPU H.264 Encode!
    #    (For huge reels with > MAX_SINGLE_GRAPH_SEGS segments, pre-folds in bounded 14-clip chunks first.)
    stage_clips: list[tuple[Path, float, str, float]] = [
        (
            rc["video"],
            float(rc["duration"]),
            (rc["spec"].transition_out or "fade"),
            timeline[i]["tdur_out"],
        )
        for i, rc in enumerate(rendered_clean)
    ]

    if len(stage_clips) > MAX_SINGLE_GRAPH_SEGS:
        chunk_sz = 14
        folded_clips: list[tuple[Path, float, str, float]] = []
        n_chunks = (len(stage_clips) + chunk_sz - 1) // chunk_sz
        for c_idx in range(n_chunks):
            grp = stage_clips[c_idx * chunk_sz : (c_idx + 1) * chunk_sz]
            if len(grp) == 1:
                folded_clips.append(grp[0])
                continue
            chunk_mp4 = r_work / f"xf_chunk_{c_idx:02d}.mp4"
            c_ins: list[str] = []
            for p_v, _, _, _ in grp:
                c_ins.extend(["-i", str(p_v)])
            c_expr, _ = _build_xfade_filter_expr([(d, tr_c, td_c) for _, d, tr_c, td_c in grp], out_label="vchunk")
            _run_ffmpeg_with_progress(
                [
                    FFMPEG, "-y",
                    *c_ins,
                    "-filter_complex", f"{c_expr};[vchunk]format=yuv420p[vc]",
                    "-map", "[vc]",
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "13", "-threads", "0",
                    str(chunk_mp4),
                ],
                total_dur_sec=sum(x[1] for x in grp),
                progress_cb=(
                    (lambda f, m, ci=c_idx: sub_progress_cb(0.54 + 0.16 * ((ci + f) / n_chunks), m))
                    if sub_progress_cb
                    else None
                ),
                task_label=f"{scope}正在高速预合并超长转场块 [{c_idx + 1}/{n_chunks}]",
                cancel_event=cancel_event,
                desc=f"xfade_chunk_{c_idx}",
            )
            folded_clips.append((chunk_mp4, probe_duration(chunk_mp4), grp[-1][2], grp[-1][3]))
        stage_clips = folded_clips
        final_prog_base = 0.70
    else:
        final_prog_base = 0.54

    fade_out_dur = 1.25
    black_hold_dur = 0.28
    fade_out_st = max(0.0, total_dur - fade_out_dur - black_hold_dur)
    post_tail_vf = (
        f"ass='{ass_esc}',"
        f"fade=t=in:st=0:d=0.42,"
        f"fade=t=out:st={fade_out_st:.3f}:d={fade_out_dur:.3f},"
        f"format=yuv420p"
    )

    enc_id, enc_label, enc_args = detect_best_h264_encoder(output_crf)
    if log_cb:
        log_cb(f"  ⚡ 启动单图无损转场直出管线 ({len(rendered_clean)} 段分镜 · {enc_label}) ...")

    out_mp4.parent.mkdir(parents=True, exist_ok=True)

    def _run_master_pass(video_codec_args: list[str], label_tag: str):
        if len(stage_clips) == 1:
            master_cmd = [
                FFMPEG, "-y",
                "-i", str(stage_clips[0][0]),
                "-i", str(master_wav),
                "-vf", post_tail_vf,
                "-map", "0:v:0",
                "-map", "1:a:0",
                *video_codec_args,
                "-c:a", "aac", "-b:a", "320k", "-ar", str(SR),
                "-movflags", "+faststart",
                "-shortest",
                str(out_mp4),
            ]
        else:
            m_ins: list[str] = []
            for p_v, _, _, _ in stage_clips:
                m_ins.extend(["-i", str(p_v)])
            m_ins.extend(["-i", str(master_wav)])
            aud_in_idx = len(stage_clips)
            xf_expr, _ = _build_xfade_filter_expr(
                [(d, tr_c, td_c) for _, d, tr_c, td_c in stage_clips],
                out_label="vxf",
            )
            full_fc = f"{xf_expr};[vxf]{post_tail_vf}[vfinal]"
            master_cmd = [
                FFMPEG, "-y",
                *m_ins,
                "-filter_complex", full_fc,
                "-map", "[vfinal]",
                "-map", f"{aud_in_idx}:a:0",
                *video_codec_args,
                "-c:a", "aac", "-b:a", "320k", "-ar", str(SR),
                "-movflags", "+faststart",
                "-shortest",
                str(out_mp4),
            ]

        _run_ffmpeg_with_progress(
            master_cmd,
            total_dur_sec=total_dur,
            progress_cb=(
                (lambda f, m: sub_progress_cb(final_prog_base + (1.0 - final_prog_base) * f, m))
                if sub_progress_cb
                else None
            ),
            task_label=f"{scope}单图转场+字幕直出 ({label_tag}) {out_mp4.name}",
            cancel_event=cancel_event,
            desc=f"master_encode {out_mp4.name}",
        )

    try:
        _run_master_pass(enc_args, enc_label)
    except RuntimeError:
        if enc_id == "libx264":
            raise
        if log_cb:
            log_cb("  [提示] 显卡硬编驱动繁忙，已自动无缝切换至多核 CPU x264 完成压制...")
        cpu_fallback = ["-c:v", "libx264", "-preset", "faster", "-crf", str(int(output_crf)), "-threads", "0", "-pix_fmt", "yuv420p"]
        _run_master_pass(cpu_fallback, "多核 CPU x264")

    return out_mp4


def merge_round_mp4s(
    round_mp4s: list[Path],
    merged_out: Path,
    progress_cb: Callable[[float, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Seamlessly merges multiple finished round MP4s into one master collection MP4."""
    if len(round_mp4s) == 1:
        shutil.copy2(round_mp4s[0], merged_out)
        if progress_cb:
            progress_cb(1.0, f"已完成总合集写出: {merged_out.name}")
        return merged_out

    est_dur = sum(probe_duration(p) for p in round_mp4s)
    concat_txt = POST_DIR / "collection_concat.txt"
    POST_DIR.mkdir(parents=True, exist_ok=True)
    concat_txt.write_text("\n".join(f"file '{p.as_posix()}'" for p in round_mp4s), encoding="utf-8")
    _run_ffmpeg_with_progress(
        [
            FFMPEG, "-y",
            "-f", "concat", "-safe", "0",
            "-i", str(concat_txt),
            "-c", "copy",
            "-movflags", "+faststart",
            str(merged_out),
        ],
        total_dur_sec=max(1.0, est_dur),
        progress_cb=progress_cb,
        task_label=f"正在无损封装合并总集锦 {merged_out.name}",
        cancel_event=cancel_event,
        desc="merge collection MP4",
    )
    return merged_out


def build_master_collection_plan(
    plans: list[RoundEditPlan],
    inter_bridges: list[InterHighlightBridgePlan] | None = None,
    inter_node_mode: str = "flash_cut",
) -> RoundEditPlan:
    """
    Combines multiple ordered RoundEditPlans (`plans[0] .. plans[N-1]` in exact user-arranged playback order)
    into ONE unbroken continuous timeline with unbroken start-to-finish soundtrack:
    - Opening (`idx == 0`): Plays optional `MVP_SHOWCASE` cold-open + Node #1's full opening camera intro;
    - Between Node `i` and Node `i+1`:
        * `flash_cut` (default): Tightens post-kill beat (`<= 0.94s`), skips redundant 3D intro spins on Node `i+1`,
          and fires a crisp `0.12s` exposure flash-cut (`fadewhite`) straight into Node `i+1`'s gunfight action!
        * `whip_cut`: Same zero-delay combat handover using a `0.12s` directional motion-blur whip-cut (`whip_blur_*`)!
        * `bridge_3d`: Unified single-take 3D corridor fly-through (`CAM_BRIDGE_ORBIT`) gliding into 120-deg orbit;
    - Finale (`idx == N-1`): Only the very last node plays `CAM_OUTRO` (aerial crane pullback -> fade to pure black).
    """
    bridges = list(inter_bridges or [])
    use_bridges = (inter_node_mode == "bridge_3d") and bool(bridges)
    bridge_step_map: dict[int, InterHighlightBridgePlan] = (
        {i + 1: br for i, br in enumerate(bridges)} if use_bridges else {}
    )

    all_takes: list[HlaeTakeSpec] = []
    master_segs: list[EditSegmentSpec] = []
    n_plans = len(plans)

    for pl in plans:
        all_takes.extend(pl.takes)

    # Prefer Node #1's own MVP_SHOWCASE if Node #1 carries one (so user's chosen #1 opening node opens the film!),
    # otherwise hoist the highest-scoring MVP_SHOWCASE among selected plans.
    chosen_mvp_pair: tuple[MultiKillHighlight, EditSegmentSpec] | None = None
    if plans:
        for s0 in plans[0].segments:
            if s0.kind == "MVP_SHOWCASE":
                chosen_mvp_pair = (plans[0].highlight, s0)
                break
    if chosen_mvp_pair is None:
        mvp_candidates: list[tuple[float, MultiKillHighlight, EditSegmentSpec]] = []
        for pl in plans:
            for s in pl.segments:
                if s.kind == "MVP_SHOWCASE":
                    mvp_candidates.append((pl.highlight.score, pl.highlight, s))
                    break
        if mvp_candidates:
            mvp_candidates.sort(key=lambda item: item[0], reverse=True)
            _, b_hl, b_seg = mvp_candidates[0]
            chosen_mvp_pair = (b_hl, b_seg)

    hoisted_mvp_present = False
    if chosen_mvp_pair is not None:
        best_hl, best_mvp_seg = chosen_mvp_pair
        updated_meta = dict(best_mvp_seg.mvp_plaque_meta or {})
        updated_meta["header_cn"] = "全场最佳  //  PLAY OF THE MATCH"
        cold_open_title = f"★ 全场最佳开篇特写 · {best_hl.player_name} (第 {best_hl.round_num} 回合 {best_hl.kill_count}杀高光)"
        master_segs.append(
            replace(
                best_mvp_seg,
                seg_id="mc_00_match_mvp_showcase",
                pov_title=cold_open_title,
                transition_out="zoomin",
                transition_dur=0.22,
                mvp_plaque_meta=updated_meta,
            )
        )
        hoisted_mvp_present = True

    standalone_intro_kinds = {"CAM_INTRO", "CAM_GLOBAL_DROP", "CAM_OTS_INTRO"}

    for idx, pl in enumerate(plans):
        is_last_plan = idx == (n_plans - 1)
        has_in_bridge = (idx > 0) and (idx in bridge_step_map)
        skip_secondary_3d_intro = idx > 0

        if has_in_bridge:
            br = bridge_step_map[idx]
            all_takes.append(br.take)
            if master_segs:
                prev_last = master_segs[-1]
                master_segs[-1] = replace(
                    prev_last,
                    transition_out="zoomin",
                    transition_dur=0.18,
                )
            master_segs.append(replace(br.segment, seg_id=f"mc_{br.segment.seg_id}"))
        elif idx > 0 and master_segs:
            prev_last = master_segs[-1]
            prev_tr = max(32.0, float(plans[idx - 1].highlight.tickrate))
            tight_out = prev_last.t_out_ticks_from_take_start
            if prev_last.impact_ticks_from_take_start:
                cap_ticks = prev_last.impact_ticks_from_take_start[-1] + int(round(0.94 * prev_tr))
                min_ticks = prev_last.t_in_ticks_from_take_start + int(round(0.55 * prev_tr))
                tight_out = min(tight_out, max(min_ticks, cap_ticks))

            same_round = plans[idx].highlight.round_num == plans[idx - 1].highlight.round_num
            if same_round:
                cut_code = "hblur"
                cut_dur = 0.12
            elif inter_node_mode == "whip_cut":
                cut_code = "whip_blur_left" if (idx % 2 == 1) else "whip_blur_right"
                cut_dur = 0.14
            else:
                cut_code = "fadewhite"
                cut_dur = 0.14

            master_segs[-1] = replace(
                prev_last,
                t_out_ticks_from_take_start=tight_out,
                transition_out=cut_code,
                transition_dur=cut_dur,
            )

        round_first_added = False
        for s in pl.segments:
            if s.kind == "MVP_SHOWCASE":
                continue
            if skip_secondary_3d_intro and s.kind in standalone_intro_kinds:
                continue
            if skip_secondary_3d_intro and s.kind == "CAM_GLOBAL_OVERVIEW" and s.seg_id.endswith("_global_est"):
                continue
            if (not is_last_plan) and s.kind == "CAM_OUTRO":
                continue

            seg_copy = replace(s, seg_id=f"mc_{idx:02d}_{s.seg_id}")
            if (not round_first_added) and (
                (idx == 0 and hoisted_mvp_present) or (idx > 0 and not has_in_bridge)
            ):
                hl_cur = pl.highlight
                pistol_s = "手枪局" if hl_cur.is_pistol_round else ""
                if seg_copy.kind != "PLAYER_FINALE":
                    seg_copy = replace(
                        seg_copy,
                        hero_title=f"{hl_cur.player_name}  ·  第 {hl_cur.round_num} 回合{pistol_s} · {hl_cur.badge_title}",
                    )
            master_segs.append(seg_copy)
            round_first_added = True

    base_hl = replace(plans[0].highlight, highlight_id=f"MASTER_COLLECTION_{len(plans)}")
    return RoundEditPlan(highlight=base_hl, takes=all_takes, segments=master_segs, style_id=plans[0].style_id)


_build_master_collection_plan = build_master_collection_plan


def compose_export_pipeline(
    plans: list[RoundEditPlan],
    exact_start_ticks: dict[str, int],
    output_dir: Path,
    inter_bridges: list[InterHighlightBridgePlan] | None = None,
    inter_node_mode: str = "flash_cut",
    export_mode: str = "both",
    capture_fps: int = 60,
    resolution_mode: str = "game_stretched_1080p",
    output_crf: int = 16,
    bgm_mode: str = "builtin",
    custom_bgm_path: str = "",
    bgm_volume: float = 0.80,
    bgm_start_mode: str = "auto",
    bgm_start_sec: float = 0.0,
    hud_corner: str = "bottom_right",
    rank_settings: dict | None = None,
    auto_clean: bool = True,
    log_cb: Callable[[str], None] | None = None,
    progress_cb: Callable[[float, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> list[Path]:
    """Full post-production orchestrator supporting standalone per-round MP4s and 3D '移步换境' merged collections."""
    enforce_e_drive_temp()
    output_dir.mkdir(parents=True, exist_ok=True)

    custom_bgm_bundle = None
    if bgm_mode == "custom" and custom_bgm_path and Path(custom_bgm_path).exists():
        bgm_p = Path(custom_bgm_path)
        if log_cb:
            log_cb(f"正在分析外部音乐鼓点与能量包络: {bgm_p.name} ...")
        if progress_cb:
            progress_cb(0.01, f"正在解析配乐鼓点与副歌能量包络: {bgm_p.name}")
        stereo = decode_external_audio(bgm_p)
        beats, env, hop_sec = detect_music_beats(stereo)
        est_bpm = (60.0 / float(np.median(np.diff(beats)))) if len(beats) >= 8 else 128.0
        if log_cb:
            log_cb(f"音乐鼓点解析成功: 检出 {len(beats)} 个重拍节点（估算节奏 ~{est_bpm:.0f} BPM）")
        custom_bgm_bundle = {"stereo": stereo, "beats": beats, "env": env, "hop_sec": hop_sec}

    ts_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_name = lambda s: re.sub(r'[<>:"/\\|?*]+', "_", s).strip("_")
    active_style_id = plans[0].style_id if plans else "classic_tactical"
    style_prof = STYLE_TEMPLATES.get(active_style_id, STYLE_TEMPLATES["classic_tactical"])
    style_file_tag = "" if active_style_id == "classic_tactical" else f"_{safe_name(style_prof.badge)}"

    per_round_files: list[Path] = []
    final_outputs: list[Path] = []
    n_plans = len(plans)
    bridges = inter_bridges or []

    # Shared subclip & media-probe caches avoid re-rendering identical slow-mo clips across `split` and `merge`!
    shared_subclip_cache: dict[str, dict] = {}
    shared_probe_cache: dict[str, tuple[Path, Path | None, int, int, float]] = {}
    subclip_cache_dir = POST_DIR / "_subclip_cache"
    if subclip_cache_dir.exists():
        shutil.rmtree(subclip_cache_dir, ignore_errors=True)

    _, enc_label, _ = detect_best_h264_encoder(output_crf)
    if log_cb:
        log_cb(f"⚡ 后期硬件加速管线就绪: {enc_label} + 多核并发补帧 + 单图无损转场直出")

    need_split_files = (export_mode in ("split", "both")) or (n_plans == 1)
    need_merged_collection = (export_mode in ("merge", "both")) and (n_plans > 1)

    split_span = 0.56 if (need_split_files and need_merged_collection) else (0.98 if need_split_files else 0.0)
    merge_base = split_span
    merge_span = 0.98 - merge_base

    if need_split_files:
        for idx, plan in enumerate(plans):
            hl = plan.highlight
            if log_cb:
                log_cb(f"[{idx + 1}/{n_plans}] 正在极速合成独立分片: 第 {hl.round_num} 回合 · {hl.player_name} ({hl.badge_title}) ...")
            r_start = (idx / max(1, n_plans)) * split_span
            r_width = (1.0 / max(1, n_plans)) * split_span
            scope_lbl = f"独立分片 [{idx + 1}/{n_plans} · R{hl.round_num} {hl.kill_count}K]"

            fname = f"{hl.map_name}_R{hl.round_num:02d}_{safe_name(hl.player_name)}_{hl.kill_count}K{style_file_tag}_{ts_tag}.mp4"
            target_path = output_dir / fname

            out_f = compose_single_round(
                plan=plan,
                exact_start_ticks=exact_start_ticks,
                out_mp4=target_path,
                capture_fps=capture_fps,
                resolution_mode=resolution_mode,
                output_crf=output_crf,
                custom_bgm_bundle=custom_bgm_bundle,
                bgm_volume=bgm_volume,
                bgm_start_mode=bgm_start_mode,
                bgm_start_sec=bgm_start_sec,
                hud_corner=hud_corner,
                rank_settings=rank_settings,
                log_cb=log_cb,
                sub_progress_cb=(
                    (lambda f, msg, rs=r_start, rw=r_width: progress_cb(rs + f * rw, msg))
                    if progress_cb
                    else None
                ),
                task_scope_label=scope_lbl,
                cancel_event=cancel_event,
                shared_subclip_cache=shared_subclip_cache,
                shared_probe_cache=shared_probe_cache,
            )
            per_round_files.append(out_f)
        final_outputs.extend(per_round_files)

    if need_merged_collection:
        players_set = {p.highlight.player_name for p in plans}
        who_tag = safe_name(next(iter(players_set))) if len(players_set) == 1 else "全场多玩家"
        map_tag = plans[0].highlight.map_name
        min_kc = min(p.highlight.kill_count for p in plans)
        max_kc = max(p.highlight.kill_count for p in plans)
        if min_kc >= 3:
            coll_tag = "3K+高光合集"
        elif max_kc <= 2 and all(p.highlight.is_preaim_or_entry for p in plans):
            coll_tag = "预瞄突破高光合集"
        else:
            coll_tag = "战术高光合集"
        merged_name = f"{map_tag}_{who_tag}_{coll_tag}_共{n_plans}段{style_file_tag}_{ts_tag}.mp4"
        merged_path = output_dir / merged_name

        master_plan = build_master_collection_plan(plans, bridges, inter_node_mode=inter_node_mode)
        cut_lbl = (
            f"{len(bridges)} 段 3D 移步换境"
            if (inter_node_mode == "bridge_3d" and bridges)
            else ("无闪白动模甩切" if inter_node_mode == "whip_cut" else "高能闪切无缝衔接")
        )
        if log_cb:
            log_cb(
                f"正在极速合成一镜连贯总成片 (按自定排片顺序共 {n_plans} 段 · {cut_lbl} · 全片音乐连贯不切歌): {merged_name} ..."
            )
        merge_scope = f"连贯总成片 [共{n_plans}段·{cut_lbl}]"
        compose_single_round(
            plan=master_plan,
            exact_start_ticks=exact_start_ticks,
            out_mp4=merged_path,
            capture_fps=capture_fps,
            resolution_mode=resolution_mode,
            output_crf=output_crf,
            custom_bgm_bundle=custom_bgm_bundle,
            bgm_volume=bgm_volume,
            bgm_start_mode=bgm_start_mode,
            bgm_start_sec=bgm_start_sec,
            hud_corner=hud_corner,
            rank_settings=rank_settings,
            log_cb=log_cb,
            sub_progress_cb=(
                (lambda f, msg, mb=merge_base, ms=merge_span: progress_cb(mb + f * ms, msg))
                if progress_cb
                else None
            ),
            task_scope_label=merge_scope,
            cancel_event=cancel_event,
            shared_subclip_cache=shared_subclip_cache,
            shared_probe_cache=shared_probe_cache,
        )
        final_outputs.append(merged_path)

    if auto_clean:
        if progress_cb:
            progress_cb(0.99, "正在清理工作区中间录制素材与临时合成缓存...")
        if log_cb:
            log_cb("正在自动清理工作区中间录制素材与合成缓存（保持 8GB 空间配额清爽）...")
        clean_temp_cache(keep_extracted_dem=True)

    if progress_cb:
        progress_cb(1.0, "成片压制与合并全部完成！")

    return final_outputs
