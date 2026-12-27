"""
Native-Aspect Cinematic Video Composer & Split/Merge Collection Exporter.
- Spawns FFmpeg strictly with CREATE_NO_WINDOW (zero flashing CMD windows under pythonw.exe!)
- Preserves game's native aspect ratio & resolution full-frame (e.g. 1280x960 4:3, zero crop, zero black bars!)
  or optional 4:3->16:9 full-screen stretch / 1080p mode
- Dynamically scales libass tactical HUD to match exact output resolution (PlayResX / PlayResY).
"""

import math
import re
import shutil
import subprocess
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable

import imageio_ffmpeg
import numpy as np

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
    clean_temp_cache,
    enforce_e_drive_temp,
    hidden_subprocess_kwargs,
)
from .strategy_engine import EditSegmentSpec, HlaeTakeSpec, RoundEditPlan

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
OUT_FPS = 60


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
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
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


def _render_subclip(
    work_dir: Path,
    seg: EditSegmentSpec,
    take_spec: HlaeTakeSpec,
    actual_take_start_tick: int,
    tickrate: float,
    capture_fps: int,
    resolution_mode: str = "game_native",
    extra_pre_sec: float = 0.0,
) -> dict:
    vid_path, wav_path = find_take_media(seg.take_name)
    in_w, in_h, vid_dur = probe_video_info(vid_path)

    tick_shift = actual_take_start_tick - take_spec.start_tick
    t_in = max(0.0, (seg.t_in_ticks_from_take_start - tick_shift) / tickrate - extra_pre_sec)
    t_out = max(t_in + 0.30, min(vid_dur, (seg.t_out_ticks_from_take_start - tick_shift) / tickrate))
    t_in = min(t_in, max(0.0, t_out - 0.28))

    impacts_abs = [
        max(t_in, min(t_out, (imp_t - tick_shift) / tickrate))
        for imp_t in seg.impact_ticks_from_take_start
    ]
    primary_imp_abs = impacts_abs[-1] if impacts_abs else None

    if seg.kind == "ENEMY":
        grade = "eq=contrast=1.06:saturation=0.94:brightness=-0.01,vignette=PI/5.2"
    elif seg.kind == "CAM_FLYTHROUGH":
        grade = "eq=contrast=1.09:saturation=1.16:brightness=-0.005,vignette=PI/4.6"
    elif seg.kind in ("CAM_INTRO", "CLUTCH_CAM"):
        grade = "eq=contrast=1.08:saturation=1.14:brightness=-0.008,vignette=PI/5.0"
    else:
        grade = "eq=contrast=1.06:saturation=1.15:brightness=-0.003,unsharp=5:5:0.40:5:5:0.0,vignette=PI/5.8"

    # Resolution & aspect filter: ZERO top/bottom crop, ZERO artificial black bars!
    if resolution_mode == "game_stretched_1080p":
        scale_vf = "scale=1920:1080:flags=lanczos,setsar=1:1"
        out_w, out_h = 1920, 1080
    else:
        out_w = (in_w // 2) * 2
        out_h = (in_h // 2) * 2
        if out_w != in_w or out_h != in_h:
            scale_vf = f"scale={out_w}:{out_h},setsar=1:1"
        else:
            scale_vf = "setsar=1:1"

    pieces = []
    if primary_imp_abs is not None and seg.slowmo_window is not None:
        pre_w, post_w, spd = seg.slowmo_window
        s0 = max(t_in, primary_imp_abs - pre_w)
        s1 = min(t_out, primary_imp_abs + post_w)
        if s1 - s0 >= 0.10 and abs(spd - 1.0) > 0.03:
            if s0 - t_in >= 0.08:
                pieces.append((t_in, s0, 1.0, False))
            pieces.append((s0, s1, spd, True))
            if t_out - s1 >= 0.08:
                pieces.append((s1, t_out, 1.0, False))

    if not pieces:
        pieces = [(t_in, t_out, 1.0, primary_imp_abs is not None)]

    part_vids = []
    part_wavs = []
    mapped_impacts = []
    acc_dur = 0.0

    for idx, (p0, p1, spd, do_flash) in enumerate(pieces):
        pv = work_dir / f"{seg.seg_id}_p{idx}.mp4"
        pa = work_dir / f"{seg.seg_id}_p{idx}.wav"

        for imp_a in impacts_abs:
            if p0 - 1e-3 <= imp_a <= p1 + 1e-3:
                mapped_impacts.append(acc_dur + max(0.0, (imp_a - p0) / spd))

        flash_expr = ""
        if do_flash and primary_imp_abs is not None:
            local_imp = max(0.0, (primary_imp_abs - p0) / spd)
            flash_expr = f",eq=brightness='0.13*exp(-14*max(0,t-{local_imp:.3f}))':eval=frame"

        if abs(spd - 1.0) < 1e-3 and capture_fps >= 100:
            vf = (
                f"trim=start={p0:.4f}:end={p1:.4f},setpts=PTS-STARTPTS,"
                f"tmix=frames=2:weights='1 1',fps={OUT_FPS},"
                f"{scale_vf},{grade}{flash_expr},format=yuv420p"
            )
        elif abs(spd - 1.0) >= 1e-3 and capture_fps < 100:
            # Smooth temporal frame-blending interpolation on camera motion while keeping AWP scope cuts crisp (scene=8.2)!
            vf = (
                f"trim=start={p0:.4f}:end={p1:.4f},setpts=(PTS-STARTPTS)/{spd:.4f},"
                f"framerate=fps={OUT_FPS}:interp_start=15:interp_end=240:scene=8.2,"
                f"{scale_vf},{grade}{flash_expr},format=yuv420p"
            )
        else:
            vf = (
                f"trim=start={p0:.4f}:end={p1:.4f},setpts=(PTS-STARTPTS)/{spd:.4f},fps={OUT_FPS},"
                f"{scale_vf},{grade}{flash_expr},format=yuv420p"
            )

        _run_ffmpeg(
            [
                FFMPEG, "-y", "-i", str(vid_path),
                "-vf", vf, "-an",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "14",
                str(pv),
            ],
            desc=f"subclip {seg.seg_id}_{idx}",
        )
        part_vids.append(pv)

        out_d = (p1 - p0) / spd
        if wav_path and wav_path.exists():
            if abs(spd - 1.0) < 1e-3:
                af = f"atrim=start={p0:.4f}:end={p1:.4f},asetpts=PTS-STARTPTS,aresample={SR},pan=stereo|c0=c0|c1=c1"
            else:
                af = (
                    f"atrim=start={p0:.4f}:end={p1:.4f},asetpts=PTS-STARTPTS,"
                    f"aresample={SR},asetrate={int(SR * spd)},aresample={SR},pan=stereo|c0=c0|c1=c1"
                )
            _run_ffmpeg([FFMPEG, "-y", "-i", str(wav_path), "-af", af, "-c:a", "pcm_s16le", str(pa)], desc="audio trim")
        else:
            write_wav(pa, np.zeros((max(1, int(out_d * SR)), 2), dtype=np.float32))
        part_wavs.append(pa)
        acc_dur += probe_duration(pv)

    out_vid = work_dir / f"{seg.seg_id}_v.mp4"
    out_wav = work_dir / f"{seg.seg_id}_a.wav"
    if len(part_vids) == 1:
        shutil.move(str(part_vids[0]), str(out_vid))
        shutil.move(str(part_wavs[0]), str(out_wav))
    else:
        vl = work_dir / f"{seg.seg_id}_vl.txt"
        vl.write_text("\n".join(f"file '{p.as_posix()}'" for p in part_vids), encoding="utf-8")
        _run_ffmpeg([FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", str(vl), "-c", "copy", str(out_vid)])
        al = work_dir / f"{seg.seg_id}_al.txt"
        al.write_text("\n".join(f"file '{p.as_posix()}'" for p in part_wavs), encoding="utf-8")
        _run_ffmpeg([FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", str(al), "-c:a", "pcm_s16le", str(out_wav)])

    dedup_imp = []
    for mi in sorted(mapped_impacts):
        if not dedup_imp or abs(mi - dedup_imp[-1]) > 0.08:
            dedup_imp.append(mi)

    return {
        "spec": seg,
        "video": out_vid,
        "audio": out_wav,
        "width": out_w,
        "height": out_h,
        "duration": probe_duration(out_vid),
        "impacts_rel": dedup_imp,
    }


def compose_single_round(
    plan: RoundEditPlan,
    exact_start_ticks: dict[str, int],
    out_mp4: Path,
    capture_fps: int = 120,
    resolution_mode: str = "game_native",
    output_crf: int = 16,
    custom_bgm_bundle: dict | None = None,
    bgm_volume: float = 0.80,
    log_cb: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Composes a single 3K/4K/5K round into a finished native-aspect 60fps MP4."""
    hl = plan.highlight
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
            if s.impact_ticks_from_take_start:
                imp_rel_est = (s.impact_ticks_from_take_start[-1] - s.t_in_ticks_from_take_start) / hl.tickrate
                w = 1.5 if s.kind == "PLAYER_FINALE" else (1.1 if s.kind == "PLAYER" else 0.7)
                est_impacts.append((est_t + max(0.05, imp_rel_est), w))
            est_t += raw_d - s.transition_dur

        bgm_offset = find_optimal_bgm_start(
            custom_bgm_bundle["stereo"],
            custom_bgm_bundle["env"],
            custom_bgm_bundle["hop_sec"],
            est_t,
            est_impacts,
        )
        rel_beats = custom_bgm_bundle["beats"] - bgm_offset
        if log_cb:
            log_cb(f"  ♪ 已锁定外部 BGM 高能副歌起点 {bgm_offset:.2f}s，正在对齐爆头帧与鼓点...")

    rendered = []
    t_cursor = 0.0
    for idx, seg in enumerate(plan.segments):
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("用户已取消剪辑合成。")
        tspec = take_map[seg.take_name]
        act_start = exact_start_ticks.get(seg.take_name, tspec.start_tick)

        extra_lead = 0.0
        if len(rel_beats) > 0 and idx > 0 and seg.kind in ("PLAYER", "PLAYER_FINALE") and seg.impact_ticks_from_take_start:
            nom_imp = (seg.impact_ticks_from_take_start[-1] - seg.t_in_ticks_from_take_start) / hl.tickrate
            if seg.slowmo_window:
                pw, _, spd = seg.slowmo_window
                nom_imp = max(0.0, nom_imp - pw) + pw / spd
            extra_lead = snap_impacts_to_beats_extra_lead(rel_beats, t_cursor + nom_imp, max_shift_sec=0.22)

        rc = _render_subclip(
            r_work,
            seg,
            tspec,
            act_start,
            hl.tickrate,
            capture_fps,
            resolution_mode=resolution_mode,
            extra_pre_sec=extra_lead,
        )
        rendered.append(rc)
        if idx < len(plan.segments) - 1:
            t_cursor += rc["duration"] - seg.transition_dur

    play_w = rendered[0]["width"]
    play_h = rendered[0]["height"]

    cur_vid = rendered[0]["video"]
    cur_dur = rendered[0]["duration"]
    timeline = []
    t_cur = 0.0

    for idx, rc in enumerate(rendered):
        seg: EditSegmentSpec = rc["spec"]
        s_start = t_cur
        s_end = s_start + rc["duration"]
        timeline.append({
            "rc": rc,
            "spec": seg,
            "start": s_start,
            "end": s_end,
            "impacts": [s_start + ir for ir in rc["impacts_rel"]],
            "tdur_out": seg.transition_dur if idx < len(rendered) - 1 else 0.0,
        })
        if idx < len(rendered) - 1:
            t_cur = s_end - seg.transition_dur

    for idx in range(1, len(rendered)):
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("用户已取消剪辑合成。")
        prev_seg: EditSegmentSpec = rendered[idx - 1]["spec"]
        trans = prev_seg.transition_out or "fade"
        tdur = max(0.06, prev_seg.transition_dur)
        offset = max(0.05, cur_dur - tdur)
        merged_v = r_work / f"chain_{idx:02d}.mp4"
        vf = f"[0:v][1:v]xfade=transition={trans}:duration={tdur:.4f}:offset={offset:.4f},format=yuv420p[v]"
        _run_ffmpeg(
            [
                FFMPEG, "-y",
                "-i", str(cur_vid),
                "-i", str(rendered[idx]["video"]),
                "-filter_complex", vf,
                "-map", "[v]",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "14",
                str(merged_v),
            ],
            desc=f"xfade {idx}",
        )
        cur_vid = merged_v
        cur_dur = probe_duration(cur_vid)

    total_dur = cur_dur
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

        st = item["start"] + 0.06
        en = item["end"] - 0.08
        if seg.kind == "CAM_INTRO":
            ass_events.append({"start": st, "end": en, "style": "PovCam", "text": r"{\fad(180,150)}" + seg.pov_title})
            if seg.hero_title:
                ass_events.append({
                    "start": item["start"] + 0.18,
                    "end": en,
                    "style": "HeroTitle",
                    "layer": 2,
                    "text": r"{\fad(240,200)}" + seg.hero_title,
                })
            if seg.hero_sub:
                ass_events.append({
                    "start": item["start"] + 0.30,
                    "end": en,
                    "style": "HeroSub",
                    "layer": 2,
                    "text": r"{\fad(260,200)}" + seg.hero_sub,
                })
        elif seg.kind in ("CLUTCH_CAM", "CAM_FLYTHROUGH"):
            ass_events.append({"start": st, "end": en, "style": "PovCam", "text": r"{\fad(140,140)}" + seg.pov_title})
            if seg.danger_alert:
                ass_events.append({
                    "start": item["start"] + 0.18,
                    "end": en,
                    "style": "DangerAlert",
                    "layer": 3,
                    "text": r"{\fad(150,170)}" + seg.danger_alert,
                })
        elif seg.kind == "ENEMY":
            ass_events.append({"start": st, "end": en, "style": "PovEnemy", "text": r"{\fad(110,110)}" + seg.pov_title})
            ass_events.append({
                "start": st,
                "end": en,
                "style": "PovEnemyTag",
                "text": r"{\fad(110,110)}⚠ ENEMY POV  " + seg.pov_sub,
            })
        else:
            ass_events.append({"start": st, "end": en, "style": "PovPlayer", "text": r"{\fad(110,110)}" + seg.pov_title})
            ass_events.append({
                "start": st,
                "end": en,
                "style": "PovPlayerTag",
                "text": r"{\fad(110,110)}★ PLAYER POV  " + seg.pov_sub,
            })
            imp_anchor = item["impacts"][-1] if item["impacts"] else (item["start"] + 0.5)
            if seg.kill_banner:
                ass_events.append({
                    "start": imp_anchor,
                    "end": max(imp_anchor + 0.80, en),
                    "style": "HeroSub" if seg.kind == "PLAYER_FINALE" else "KillStamp",
                    "layer": 3,
                    "text": r"{\fad(40,200)\fscx128\fscy128\t(0,95,\fscx100\fscy100)}" + seg.kill_banner,
                })
            if seg.hero_title:
                ass_events.append({
                    "start": imp_anchor + 0.42 if seg.kind == "PLAYER_FINALE" else st,
                    "end": total_dur - 0.12 if seg.kind == "PLAYER_FINALE" else min(en, st + 1.8),
                    "style": "HeroTitle",
                    "layer": 3,
                    "text": r"{\fad(200,380)}" + seg.hero_title,
                })

    game_master = game_master[: int(total_dur * SR)]

    if custom_bgm_bundle is not None:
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
    final_vf = (
        f"ass='{ass_esc}',"
        f"fade=t=in:st=0:d=0.42,"
        f"fade=t=out:st={max(0.0, total_dur - 0.80):.3f}:d=0.80,"
        f"format=yuv420p"
    )

    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    _run_ffmpeg(
        [
            FFMPEG, "-y",
            "-i", str(cur_vid),
            "-i", str(master_wav),
            "-vf", final_vf,
            "-map", "0:v:0",
            "-map", "1:a:0",
            "-c:v", "libx264", "-preset", "medium", "-crf", str(int(output_crf)), "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "320k", "-ar", str(SR),
            "-movflags", "+faststart",
            "-shortest",
            str(out_mp4),
        ],
        desc=f"encode {out_mp4.name}",
    )
    return out_mp4


def merge_round_mp4s(round_mp4s: list[Path], merged_out: Path) -> Path:
    """Seamlessly merges multiple finished round MP4s into one master collection MP4."""
    if len(round_mp4s) == 1:
        shutil.copy2(round_mp4s[0], merged_out)
        return merged_out

    concat_txt = POST_DIR / "collection_concat.txt"
    POST_DIR.mkdir(parents=True, exist_ok=True)
    concat_txt.write_text("\n".join(f"file '{p.as_posix()}'" for p in round_mp4s), encoding="utf-8")
    _run_ffmpeg(
        [
            FFMPEG, "-y",
            "-f", "concat", "-safe", "0",
            "-i", str(concat_txt),
            "-c", "copy",
            "-movflags", "+faststart",
            str(merged_out),
        ],
        desc="merge collection MP4",
    )
    return merged_out


def compose_export_pipeline(
    plans: list[RoundEditPlan],
    exact_start_ticks: dict[str, int],
    output_dir: Path,
    export_mode: str = "both",
    capture_fps: int = 120,
    resolution_mode: str = "game_native",
    output_crf: int = 16,
    bgm_mode: str = "builtin",
    custom_bgm_path: str = "",
    bgm_volume: float = 0.80,
    auto_clean: bool = True,
    log_cb: Callable[[str], None] | None = None,
    progress_cb: Callable[[float, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> list[Path]:
    """Full post-production orchestrator supporting native game resolution and split/merge export modes."""
    enforce_e_drive_temp()
    if output_dir.drive.upper() != "E:":
        output_dir = OUTPUTS_DIR
    output_dir.mkdir(parents=True, exist_ok=True)

    custom_bgm_bundle = None
    if bgm_mode == "custom" and custom_bgm_path and Path(custom_bgm_path).exists():
        bgm_p = Path(custom_bgm_path)
        if log_cb:
            log_cb(f"正在分析外部音乐鼓点与能量包络: {bgm_p.name} ...")
        stereo = decode_external_audio(bgm_p)
        beats, env, hop_sec = detect_music_beats(stereo)
        est_bpm = (60.0 / float(np.median(np.diff(beats)))) if len(beats) >= 8 else 128.0
        if log_cb:
            log_cb(f"音乐鼓点解析成功: 检出 {len(beats)} 个重拍节点（估算节奏 ~{est_bpm:.0f} BPM）")
        custom_bgm_bundle = {"stereo": stereo, "beats": beats, "env": env, "hop_sec": hop_sec}

    ts_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_name = lambda s: re.sub(r'[<>:"/\\|?*]+', "_", s).strip("_")

    per_round_files: list[Path] = []
    n_plans = len(plans)

    for idx, plan in enumerate(plans):
        hl = plan.highlight
        if log_cb:
            log_cb(f"[{idx + 1}/{n_plans}] 正在剪辑合成: 第 {hl.round_num} 回合 · {hl.player_name} ({hl.badge_title}) ...")
        if progress_cb:
            progress_cb(idx / max(1, n_plans), f"正在剪辑第 {hl.round_num} 回合 ({idx + 1}/{n_plans})")

        fname = f"{hl.map_name}_R{hl.round_num:02d}_{safe_name(hl.player_name)}_{hl.kill_count}K_{ts_tag}.mp4"
        target_path = (POST_DIR if (export_mode == "merge" and n_plans > 1) else output_dir) / fname

        out_f = compose_single_round(
            plan=plan,
            exact_start_ticks=exact_start_ticks,
            out_mp4=target_path,
            capture_fps=capture_fps,
            resolution_mode=resolution_mode,
            output_crf=output_crf,
            custom_bgm_bundle=custom_bgm_bundle,
            bgm_volume=bgm_volume,
            log_cb=log_cb,
            cancel_event=cancel_event,
        )
        per_round_files.append(out_f)

    final_outputs: list[Path] = []
    if export_mode in ("split", "both") or (export_mode == "merge" and n_plans == 1):
        final_outputs.extend(per_round_files)

    if export_mode in ("merge", "both") and n_plans > 1:
        players_set = {p.highlight.player_name for p in plans}
        who_tag = safe_name(next(iter(players_set))) if len(players_set) == 1 else "全场多玩家"
        map_tag = plans[0].highlight.map_name
        merged_name = f"{map_tag}_{who_tag}_3K+高光合集_共{n_plans}段_{ts_tag}.mp4"
        merged_path = output_dir / merged_name
        if log_cb:
            log_cb(f"正在无缝合并 {n_plans} 段高光为完整总集锦: {merged_name} ...")
        merge_round_mp4s(per_round_files, merged_path)
        final_outputs.append(merged_path)

    if progress_cb:
        progress_cb(1.0, "成片压制完成！")

    if auto_clean:
        if log_cb:
            log_cb("正在自动清理 E 盘中间录制素材与合成缓存（保持 5GB 空间配额清爽）...")
        clean_temp_cache(keep_extracted_dem=True)

    return final_outputs
