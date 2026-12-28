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
import time
from dataclasses import replace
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
from .strategy_engine import EditSegmentSpec, HlaeTakeSpec, InterHighlightBridgePlan, RoundEditPlan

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
    elif seg.kind in ("CAM_FLYTHROUGH", "CAM_BRIDGE_ORBIT"):
        grade = "eq=contrast=1.09:saturation=1.16:brightness=-0.005,vignette=PI/4.6"
    elif seg.kind in ("CAM_INTRO", "CLUTCH_CAM", "CAM_OUTRO"):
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


_SEG_KIND_LABELS = {
    "CAM_INTRO": "开场 120°弧线环绕入眼",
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
    sub_progress_cb: Callable[[float, str], None] | None = None,
    task_scope_label: str = "",
    cancel_event: threading.Event | None = None,
) -> Path:
    """Composes a single 3K/4K/5K round (or continuous multi-round master collection) into a 60fps MP4."""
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
    n_segs = max(1, len(plan.segments))
    for idx, seg in enumerate(plan.segments):
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("用户已取消剪辑合成。")
        kind_cn = _SEG_KIND_LABELS.get(seg.kind, seg.kind)
        if sub_progress_cb:
            sub_progress_cb(
                0.02 + 0.44 * (idx / n_segs),
                f"{scope}正在裁切与慢放补帧分镜 [{idx + 1}/{n_segs}]: {kind_cn}",
            )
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
        if sub_progress_cb:
            sub_progress_cb(
                0.02 + 0.44 * ((idx + 1) / n_segs),
                f"{scope}已完成分镜裁切 [{idx + 1}/{n_segs}]: {kind_cn}",
            )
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

    n_cuts = max(1, len(rendered) - 1)
    for idx in range(1, len(rendered)):
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("用户已取消剪辑合成。")
        prev_seg: EditSegmentSpec = rendered[idx - 1]["spec"]
        raw_trans = prev_seg.transition_out or "fade"
        trans_cn = _TRANS_LABELS.get(raw_trans, raw_trans)
        if sub_progress_cb:
            sub_progress_cb(
                0.46 + 0.28 * ((idx - 1) / n_cuts),
                f"{scope}正在合成转场衔接 [{idx}/{n_cuts}]: {trans_cn}",
            )
        tdur = max(0.06, prev_seg.transition_dur)
        offset = max(0.05, cur_dur - tdur)
        merged_v = r_work / f"chain_{idx:02d}.mp4"
        if raw_trans in ("whip_blur_left", "whip_blur_right"):
            xf_name = "smoothleft" if raw_trans == "whip_blur_left" else "smoothright"
            b0 = max(0.0, offset - 0.02)
            b1 = offset + tdur + 0.02
            vf = (
                f"[0:v][1:v]xfade=transition={xf_name}:duration={tdur:.4f}:offset={offset:.4f},"
                f"boxblur=luma_radius=12:luma_power=2:chroma_radius=6:chroma_power=1:enable='between(t,{b0:.3f},{b1:.3f})',"
                f"format=yuv420p[v]"
            )
        else:
            vf = f"[0:v][1:v]xfade=transition={raw_trans}:duration={tdur:.4f}:offset={offset:.4f},format=yuv420p[v]"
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
        if sub_progress_cb:
            sub_progress_cb(
                0.46 + 0.28 * (idx / n_cuts),
                f"{scope}已完成转场衔接 [{idx}/{n_cuts}]: {trans_cn}",
            )

    if sub_progress_cb:
        sub_progress_cb(0.75, f"{scope}正在对齐音乐鼓点、合成音效与侧链闪避混音...")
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
        elif seg.kind == "CAM_BRIDGE_ORBIT":
            seg_d = max(1.0, item["end"] - item["start"])
            mid_t = item["start"] + seg_d * 0.44
            ass_events.append({"start": st, "end": en, "style": "PovCam", "text": r"{\fad(160,160)}" + seg.pov_title})
            if seg.hero_title:
                ass_events.append({
                    "start": mid_t,
                    "end": en,
                    "style": "HeroTitle",
                    "layer": 2,
                    "text": r"{\fad(220,180)}" + seg.hero_title,
                })
            if seg.hero_sub:
                ass_events.append({
                    "start": mid_t + 0.12,
                    "end": en,
                    "style": "HeroSub",
                    "layer": 2,
                    "text": r"{\fad(220,180)}" + seg.hero_sub,
                })
        elif seg.kind == "CAM_OUTRO":
            # Fade subtitles out gently before the final fade-to-black closes the movie!
            sub_end = max(st + 0.6, item["end"] - 0.85)
            ass_events.append({"start": st, "end": sub_end, "style": "PovCam", "text": r"{\fad(180,350)}" + seg.pov_title})
            if seg.hero_title:
                ass_events.append({
                    "start": item["start"] + 0.12,
                    "end": sub_end,
                    "style": "HeroTitle",
                    "layer": 2,
                    "text": r"{\fad(200,420)}" + seg.hero_title,
                })
            if seg.hero_sub:
                ass_events.append({
                    "start": item["start"] + 0.22,
                    "end": sub_end,
                    "style": "HeroSub",
                    "layer": 2,
                    "text": r"{\fad(220,420)}" + seg.hero_sub,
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
                    "end": max(imp_anchor + 1.05, en) if seg.kind == "PLAYER_FINALE" else min(en, st + 1.8),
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

    if sub_progress_cb:
        sub_progress_cb(0.79, f"{scope}正在渲染 ASS 战术 HUD 字幕图层...")
    ass_path = r_work / "hud.ass"
    write_ass_overlay(ass_path, ass_events, total_dur, play_w=play_w, play_h=play_h)
    ass_esc = ass_path.as_posix().replace(":", r"\:")
    # Smoothly fade out to 100% pure black screen at the finale (holding 0.28s of pure #000000 black at tail!)
    fade_out_dur = 1.25
    black_hold_dur = 0.28
    fade_out_st = max(0.0, total_dur - fade_out_dur - black_hold_dur)
    final_vf = (
        f"ass='{ass_esc}',"
        f"fade=t=in:st=0:d=0.42,"
        f"fade=t=out:st={fade_out_st:.3f}:d={fade_out_dur:.3f},"
        f"format=yuv420p"
    )

    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    _run_ffmpeg_with_progress(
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
        total_dur_sec=total_dur,
        progress_cb=(lambda f, m: sub_progress_cb(0.80 + 0.20 * f, m)) if sub_progress_cb else None,
        task_label=f"{scope}正在压制高清成片 {out_mp4.name}",
        cancel_event=cancel_event,
        desc=f"encode {out_mp4.name}",
    )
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


def _build_master_collection_plan(
    plans: list[RoundEditPlan],
    inter_bridges: list[InterHighlightBridgePlan],
) -> RoundEditPlan:
    """
    Combines multiple multi-kill RoundEditPlans into one unbroken continuous timeline:
    - Round 1 opens with 120-deg Vertical-Arc Orbit -> 1st-Person POV;
    - Between Round i and Round i+1: unified single-take 'CAM_BRIDGE_ORBIT' REPLACES Round i+1's separate CAM_INTRO
      (zero double-orbit, zero flash cut — flies directly onto the moving target player's 120-deg arc into 1st-Person!);
    - Only the VERY LAST kill of the final round plays 'CAM_OUTRO' (aerial crane pullback gazing at target -> fade to black).
    """
    bridge_map = {br.to_highlight.highlight_id: br for br in inter_bridges}
    all_takes: list[HlaeTakeSpec] = []
    master_segs: list[EditSegmentSpec] = []
    n_plans = len(plans)

    for idx, pl in enumerate(plans):
        is_last_plan = idx == (n_plans - 1)
        has_in_bridge = (idx > 0) and (pl.highlight.highlight_id in bridge_map)
        all_takes.extend(pl.takes)

        if has_in_bridge:
            br = bridge_map[pl.highlight.highlight_id]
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
            master_segs[-1] = replace(master_segs[-1], transition_out="fadewhite", transition_dur=0.18)

        for s in pl.segments:
            # Replace standalone CAM_INTRO on rounds 2..N with the single-take CAM_BRIDGE_ORBIT above!
            if has_in_bridge and s.kind == "CAM_INTRO":
                continue
            # Only run the soaring aerial crane pullback + fade-to-black after the VERY LAST kill of the collection!
            if (not is_last_plan) and s.kind == "CAM_OUTRO":
                continue
            master_segs.append(replace(s, seg_id=f"mc_{idx:02d}_{s.seg_id}"))

    base_hl = replace(plans[0].highlight, highlight_id=f"MASTER_COLLECTION_{len(plans)}")
    return RoundEditPlan(highlight=base_hl, takes=all_takes, segments=master_segs)


def compose_export_pipeline(
    plans: list[RoundEditPlan],
    exact_start_ticks: dict[str, int],
    output_dir: Path,
    inter_bridges: list[InterHighlightBridgePlan] | None = None,
    export_mode: str = "both",
    capture_fps: int = 60,
    resolution_mode: str = "game_stretched_1080p",
    output_crf: int = 16,
    bgm_mode: str = "builtin",
    custom_bgm_path: str = "",
    bgm_volume: float = 0.80,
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

    per_round_files: list[Path] = []
    final_outputs: list[Path] = []
    n_plans = len(plans)
    bridges = inter_bridges or []

    need_split_files = (export_mode in ("split", "both")) or (n_plans == 1)
    need_merged_collection = (export_mode in ("merge", "both")) and (n_plans > 1)

    split_span = 0.52 if (need_split_files and need_merged_collection) else (0.98 if need_split_files else 0.0)
    merge_base = split_span
    merge_span = 0.98 - merge_base

    if need_split_files:
        for idx, plan in enumerate(plans):
            hl = plan.highlight
            if log_cb:
                log_cb(f"[{idx + 1}/{n_plans}] 正在剪辑独立分片: 第 {hl.round_num} 回合 · {hl.player_name} ({hl.badge_title}) ...")
            r_start = (idx / max(1, n_plans)) * split_span
            r_width = (1.0 / max(1, n_plans)) * split_span
            scope_lbl = f"独立分片 [{idx + 1}/{n_plans} · R{hl.round_num} {hl.kill_count}K]"

            fname = f"{hl.map_name}_R{hl.round_num:02d}_{safe_name(hl.player_name)}_{hl.kill_count}K_{ts_tag}.mp4"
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
                log_cb=log_cb,
                sub_progress_cb=(
                    (lambda f, msg, rs=r_start, rw=r_width: progress_cb(rs + f * rw, msg))
                    if progress_cb
                    else None
                ),
                task_scope_label=scope_lbl,
                cancel_event=cancel_event,
            )
            per_round_files.append(out_f)
        final_outputs.extend(per_round_files)

    if need_merged_collection:
        players_set = {p.highlight.player_name for p in plans}
        who_tag = safe_name(next(iter(players_set))) if len(players_set) == 1 else "全场多玩家"
        map_tag = plans[0].highlight.map_name
        merged_name = f"{map_tag}_{who_tag}_3K+高光合集_共{n_plans}段_{ts_tag}.mp4"
        merged_path = output_dir / merged_name

        if bridges:
            if log_cb:
                log_cb(f"正在合成跨多杀「3D移步换境」一镜连贯总集锦 ({len(bridges)} 段跨场景穿梭): {merged_name} ...")
            master_plan = _build_master_collection_plan(plans, bridges)
            merge_scope = f"合并总集锦 [共{n_plans}段+{len(bridges)}段移步换境]"
            compose_single_round(
                plan=master_plan,
                exact_start_ticks=exact_start_ticks,
                out_mp4=merged_path,
                capture_fps=capture_fps,
                resolution_mode=resolution_mode,
                output_crf=output_crf,
                custom_bgm_bundle=custom_bgm_bundle,
                bgm_volume=bgm_volume,
                log_cb=log_cb,
                sub_progress_cb=(
                    (lambda f, msg, mb=merge_base, ms=merge_span: progress_cb(mb + f * ms, msg))
                    if progress_cb
                    else None
                ),
                task_scope_label=merge_scope,
                cancel_event=cancel_event,
            )
        else:
            if not per_round_files:
                pre_span = merge_span * 0.90
                for idx, plan in enumerate(plans):
                    hl = plan.highlight
                    r_start = merge_base + (idx / max(1, n_plans)) * pre_span
                    r_width = (1.0 / max(1, n_plans)) * pre_span
                    tmp_f = POST_DIR / f"tmp_r{hl.round_num:02d}_{idx}.mp4"
                    per_round_files.append(
                        compose_single_round(
                            plan=plan,
                            exact_start_ticks=exact_start_ticks,
                            out_mp4=tmp_f,
                            capture_fps=capture_fps,
                            resolution_mode=resolution_mode,
                            output_crf=output_crf,
                            custom_bgm_bundle=custom_bgm_bundle,
                            bgm_volume=bgm_volume,
                            log_cb=log_cb,
                            sub_progress_cb=(
                                (lambda f, msg, rs=r_start, rw=r_width: progress_cb(rs + f * rw, msg))
                                if progress_cb
                                else None
                            ),
                            task_scope_label=f"合集分片预处理 [{idx + 1}/{n_plans} · R{hl.round_num}]",
                            cancel_event=cancel_event,
                        )
                    )
                concat_base = merge_base + pre_span
                concat_span = 0.98 - concat_base
            else:
                concat_base = merge_base
                concat_span = merge_span

            if log_cb:
                log_cb(f"正在合并 {n_plans} 段高光为完整总集锦: {merged_name} ...")
            merge_round_mp4s(
                per_round_files,
                merged_path,
                progress_cb=(
                    (lambda f, msg, cb=concat_base, cs=concat_span: progress_cb(cb + f * cs, msg))
                    if progress_cb
                    else None
                ),
                cancel_event=cancel_event,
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
