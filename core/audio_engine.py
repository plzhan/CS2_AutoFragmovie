"""
Cinematic Audio & Automatic Beat-Sync Engine.
Supports:
  1) Built-in Procedural 130 BPM Dark Reese Bass + 808 Headshot Sub-Drops + Whooshes + 1vN Clutch Heartbeat
  2) Custom Local MP3 / WAV / FLAC / M4A BGM with Spectral-Flux Kick/Snare Onset Detection,
     High-Energy Drop Cue Selection, Per-Segment Beat-Snap Alignment, and Sidechain Gunshot Ducking.
"""

import math
import subprocess
import wave
from pathlib import Path

import imageio_ffmpeg
import numpy as np
from scipy import signal

from .config import hidden_subprocess_kwargs

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
SR = 48000


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as wf:
        ch = wf.getnchannels()
        n = wf.getnframes()
        raw = wf.readframes(n)
    arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if ch == 1:
        return np.stack([arr, arr], axis=1)
    return arr.reshape(-1, ch)[:, :2]


def write_wav(path: Path, data: np.ndarray):
    clean = np.nan_to_num(data, nan=0.0, posinf=0.0, neginf=0.0)
    clipped = np.clip(clean, -0.98, 0.98)
    pcm = (clipped * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(pcm.tobytes())


def decode_external_audio(audio_path: Path) -> np.ndarray:
    """Decode any MP3/WAV/FLAC/M4A/OGG into 48kHz stereo float32 via FFmpeg pipe (zero temp file, hidden window)."""
    res = subprocess.run(
        [
            FFMPEG, "-v", "error",
            "-i", str(audio_path),
            "-f", "f32le", "-ac", "2", "-ar", str(SR),
            "-",
        ],
        capture_output=True,
        **hidden_subprocess_kwargs(),
    )
    if res.returncode != 0 or len(res.stdout) < 4096:
        raise RuntimeError(f"无法解码音乐文件 {audio_path.name}: {res.stderr.decode('utf-8', 'ignore')[-400:]}")
    samples = np.frombuffer(res.stdout, dtype=np.float32)
    n_frames = len(samples) // 2
    return samples[: n_frames * 2].reshape(n_frames, 2)


def detect_music_beats(bgm_stereo: np.ndarray) -> tuple[np.ndarray, np.ndarray, float]:
    """
    Spectral-Flux Kick/Sub (35-170 Hz) + Snare/Transient (1.4-5.5 kHz) Beat & Onset Detector.
    Returns (beat_times_sec, onset_envelope, hop_sec).
    """
    mono = bgm_stereo.mean(axis=1).astype(np.float32)
    hop = 512
    nperseg = 2048
    hop_sec = hop / SR

    freqs, _, Zxx = signal.stft(mono, fs=SR, nperseg=nperseg, noverlap=nperseg - hop)
    mag = np.abs(Zxx)
    log_mag = np.log1p(12.0 * mag)
    flux = np.maximum(0.0, np.diff(log_mag, axis=1, prepend=log_mag[:, :1]))

    low_mask = (freqs >= 35.0) & (freqs <= 170.0)
    high_mask = (freqs >= 1400.0) & (freqs <= 5500.0)

    low_flux = flux[low_mask].mean(axis=0) if low_mask.any() else flux.mean(axis=0)
    high_flux = flux[high_mask].mean(axis=0) if high_mask.any() else np.zeros_like(low_flux)

    env = 1.65 * low_flux + 0.95 * high_flux
    # Smooth with a ~35ms Hann kernel
    win = np.hanning(5).astype(np.float32)
    win /= win.sum()
    env = np.convolve(env, win, mode="same")
    if env.max() > 1e-6:
        env = env / env.max()

    min_dist = max(1, int(0.28 / hop_sec))  # up to ~210 BPM
    prom = max(0.08, float(np.percentile(env, 68)) * 0.65)
    peaks, _ = signal.find_peaks(env, distance=min_dist, prominence=prom)
    beat_times = peaks.astype(np.float64) * hop_sec
    return beat_times, env, hop_sec


def find_optimal_bgm_start(
    bgm_stereo: np.ndarray,
    onset_env: np.ndarray,
    hop_sec: float,
    video_dur: float,
    impact_times: list[tuple[float, float]],
) -> float:
    """
    Finds the starting timestamp `bgm_offset` inside a full-length song so that:
      1) The clip plays across an energetic chorus/drop section of the song, AND
      2) Kill headshot impacts align maximally with actual drum beats/drops!
    """
    song_dur = len(bgm_stereo) / SR
    if song_dur <= video_dur + 1.0:
        return 0.0

    max_offset = song_dur - video_dur - 0.5
    n_env = len(onset_env)

    # Compute rolling average energy over video_dur window
    win_frames = max(1, int(video_dur / hop_sec))
    csum = np.cumsum(np.insert(onset_env, 0, 0.0))

    best_offset = 0.0
    best_score = -1e9

    # Step in 21ms increments across the song
    step_frames = 2
    max_frame = min(int(max_offset / hop_sec), n_env - win_frames - 1)
    if max_frame <= 1:
        return 0.0

    imp_offsets = [(int(round(t / hop_sec)), w) for t, w in impact_times]

    for f0 in range(0, max_frame, step_frames):
        avg_energy = float(csum[f0 + win_frames] - csum[f0]) / win_frames
        hit_score = 0.0
        for df_idx, weight in imp_offsets:
            idx = f0 + df_idx
            if 1 <= idx < n_env - 1:
                # Peak within +-21ms tolerance
                local_pk = float(onset_env[idx - 1 : idx + 2].max())
                hit_score += local_pk * weight
        total_score = hit_score + avg_energy * 2.2
        if total_score > best_score:
            best_score = total_score
            best_offset = f0 * hop_sec

    return best_offset


def snap_impacts_to_beats_extra_lead(
    beat_times_rel: np.ndarray,
    planned_impact_time: float,
    max_shift_sec: float = 0.24,
) -> float:
    """
    Given detected BGM beat timestamps relative to clip start, computes a small positive lead extension
    (0.0 .. max_shift_sec) to extend a segment's pre-kill walking intro so its headshot lands right on the next beat!
    """
    if len(beat_times_rel) == 0:
        return 0.0
    candidates = beat_times_rel[
        (beat_times_rel >= planned_impact_time - 0.03) & (beat_times_rel <= planned_impact_time + max_shift_sec)
    ]
    if len(candidates) == 0:
        return 0.0
    target_beat = float(candidates[0])
    return max(0.0, target_beat - planned_impact_time)


def analyze_bgm_overview(
    audio_path: Path,
    est_video_dur: float = 42.0,
    n_bars: int = 112,
) -> dict:
    """
    Rapidly analyzes a BGM file (~0.25s) to provide the UI Storyboard & Music Start-Cue timeline with:
      - `duration_sec`: exact song duration
      - `bpm`: detected tempo
      - `auto_drop_sec`: best chorus/drop cue point for continuous start-to-finish playback
      - `waveform`: `n_bars` normalized energy bars [0.08..1.0] combining RMS loudness & drum onset flux
      - `cues`: 3~4 clickable smart cue markers (`00:00 开头`, `🔥 智能副歌/高潮`, plus distinct drop surges).
    """
    stereo = decode_external_audio(audio_path)
    song_dur = max(0.1, len(stereo) / SR)
    beats, env, hop_sec = detect_music_beats(stereo)
    est_bpm = (60.0 / float(np.median(np.diff(beats)))) if len(beats) >= 8 else 128.0

    # Downsample combined RMS + onset envelope into `n_bars` crisp UI waveform bars
    mono = stereo.mean(axis=1).astype(np.float32)
    bars_count = max(32, int(n_bars))
    edges = np.linspace(0, len(mono), bars_count + 1, dtype=np.int64)
    rms_bars = np.zeros(bars_count, dtype=np.float32)
    for i in range(bars_count):
        s0, s1 = int(edges[i]), int(edges[i + 1])
        if s1 > s0:
            seg = mono[s0:s1]
            rms_bars[i] = float(np.sqrt(np.mean(seg * seg) + 1e-9))
    if rms_bars.max() > 1e-6:
        rms_bars /= rms_bars.max()

    env_idx = np.clip((np.linspace(0, len(env) - 1, bars_count)).astype(np.int64), 0, max(0, len(env) - 1))
    env_bars = env[env_idx] if len(env) > 0 else np.zeros(bars_count, dtype=np.float32)
    combo = 0.62 * rms_bars + 0.38 * env_bars
    if combo.max() > 1e-6:
        combo = combo / combo.max()
    waveform = [round(float(max(0.08, min(1.0, v))), 3) for v in combo]

    eff_win = min(max(10.0, float(est_video_dur)), max(8.0, song_dur * 0.55))
    synth_impacts = [(t, 1.0) for t in np.arange(1.6, eff_win, 2.4)]
    auto_sec = float(find_optimal_bgm_start(stereo, env, hop_sec, eff_win, synth_impacts))

    cues: list[dict] = [{"label": "⏮ 音乐开头 (00:00)", "sec": 0.0, "kind": "zero"}]
    if auto_sec >= 2.5:
        cues.append({"label": "🔥 智能副歌/高潮起点", "sec": round(auto_sec, 1), "kind": "auto"})

    # Detect up to 2 additional distinct energy-drop transitions across the track
    if song_dur >= 36.0 and len(env) > 40:
        w_after = max(2, int(8.0 / hop_sec))
        w_before = max(2, int(3.5 / hop_sec))
        max_f = max(0, len(env) - max(w_after, int(10.0 / hop_sec)))
        csum = np.cumsum(np.insert(env, 0, 0.0))
        candidates: list[tuple[float, float]] = []
        for f in range(w_before, max_f, max(1, int(0.5 / hop_sec))):
            e_after = float(csum[f + w_after] - csum[f]) / w_after
            e_before = float(csum[f] - csum[f - w_before]) / w_before
            surge = e_after * 1.35 + max(0.0, e_after - e_before) * 1.85
            candidates.append((surge, f * hop_sec))
        candidates.sort(key=lambda x: x[0], reverse=True)
        extra_idx = 1
        for _, c_sec in candidates:
            if all(abs(c_sec - ex["sec"]) >= 16.0 for ex in cues):
                cues.append({
                    "label": f"⚡ 高能爆发段 #{extra_idx}",
                    "sec": round(float(c_sec), 1),
                    "kind": "drop",
                })
                extra_idx += 1
                if extra_idx > 2:
                    break

    cues_sorted = [cues[0]] + sorted(cues[1:], key=lambda x: x["sec"])
    return {
        "name": audio_path.name,
        "path": str(audio_path),
        "duration_sec": round(song_dur, 2),
        "bpm": round(est_bpm, 1),
        "auto_drop_sec": round(auto_sec, 2),
        "waveform": waveform,
        "cues": cues_sorted,
    }


def synthesize_sfx_layer(
    n_total: int,
    impact_times: list[tuple[float, float]],
    whoosh_times: list[float],
    heartbeat_ranges: list[tuple[float, float]],
    climax_time: float | None,
    flythrough_ranges: list[tuple[float, float]] | None = None,
) -> np.ndarray:
    """Synthesizes frame-accurate 808 Sub-Drops, POV Whooshes, Clutch Heartbeats, and Climax Riser."""
    rng = np.random.default_rng(42)
    sfx = np.zeros((n_total, 2), dtype=np.float32)

    # 808 Sub-Bass Impact Drops on Headshots
    for imp_t, strength in impact_times:
        i0 = max(0, int(imp_t * SR))
        d_len = min(int(0.85 * SR), n_total - i0)
        if d_len > 200:
            dt = np.arange(d_len, dtype=np.float32) / SR
            f_drop = 34.0 + 78.0 * np.exp(-dt * 16.0)
            ph = np.cumsum(2.0 * np.pi * f_drop / SR)
            sub_wave = np.tanh(1.5 * np.sin(ph)) * np.exp(-dt * 3.6) * (0.38 * strength)
            click_n = min(int(0.055 * SR), d_len)
            ct = np.arange(click_n, dtype=np.float32) / SR
            click = rng.standard_normal(click_n).astype(np.float32) * np.exp(-ct * 75.0) * (0.18 * strength)
            sfx[i0 : i0 + d_len, 0] += sub_wave
            sfx[i0 : i0 + d_len, 1] += sub_wave
            sfx[i0 : i0 + click_n, 0] += click
            sfx[i0 : i0 + click_n, 1] += click

    # Stereo Sweep Whooshes on POV switches
    for wt in whoosh_times:
        w_dur = 0.24
        i0 = max(0, int((wt - w_dur * 0.65) * SR))
        w_len = min(int(w_dur * SR), n_total - i0)
        if w_len > 200:
            wt_arr = np.linspace(0.0, 1.0, w_len, dtype=np.float32)
            win = np.maximum(0.0, np.sin(np.pi * wt_arr)) ** 1.8
            noise_l = rng.standard_normal(w_len).astype(np.float32)
            noise_r = rng.standard_normal(w_len).astype(np.float32)
            sos_bp = signal.butter(2, [280.0, 3200.0], btype="bandpass", fs=SR, output="sos")
            wl = signal.sosfilt(sos_bp, noise_l) * win * np.linspace(0.3, 1.0, w_len, dtype=np.float32) * 0.15
            wr = signal.sosfilt(sos_bp, noise_r) * win * np.linspace(1.0, 0.3, w_len, dtype=np.float32) * 0.15
            sfx[i0 : i0 + w_len, 0] += wl
            sfx[i0 : i0 + w_len, 1] += wr

    # 1vN Low-HP Heartbeat
    for hb0, hb1 in heartbeat_ranges:
        cur = hb0
        while cur < hb1:
            for offset, pitch_hz, amp in ((0.0, 56.0, 0.33), (0.17, 68.0, 0.25)):
                i0 = int((cur + offset) * SR)
                hlen = min(int(0.14 * SR), n_total - i0)
                if i0 >= 0 and hlen > 100:
                    ht = np.arange(hlen, dtype=np.float32) / SR
                    thump = amp * np.sin(2 * np.pi * (pitch_hz + 28.0 * np.exp(-ht * 30.0)) * ht) * np.exp(-ht * 22.0)
                    sfx[i0 : i0 + hlen, 0] += thump
                    sfx[i0 : i0 + hlen, 1] += thump
            cur += 0.62

    # Spatial 3D Fly-Through ('移步换境') stereo wind-glide sweep
    if flythrough_ranges:
        sos_wind = signal.butter(2, [190.0, 1450.0], btype="bandpass", fs=SR, output="sos")
        for ft0, ft1 in flythrough_ranges:
            i0 = max(0, int(ft0 * SR))
            flen = min(int(max(0.2, ft1 - ft0) * SR), n_total - i0)
            if flen > 400:
                u = np.linspace(0.0, 1.0, flen, dtype=np.float32)
                bell = np.maximum(0.0, np.sin(np.pi * u)) ** 1.4
                nl = signal.sosfilt(sos_wind, rng.standard_normal(flen).astype(np.float32))
                nr = signal.sosfilt(sos_wind, rng.standard_normal(flen).astype(np.float32))
                # Subtle low-end Doppler turbine hum (95Hz -> 145Hz -> 95Hz)
                f_hum = 95.0 + 52.0 * bell
                hum = 0.08 * np.sin(np.cumsum(2.0 * np.pi * f_hum / SR)) * bell
                sfx[i0 : i0 + flen, 0] += nl * bell * 0.14 + hum
                sfx[i0 : i0 + flen, 1] += nr * bell * 0.14 + hum

    # Climax Riser before final kill
    if climax_time is not None and climax_time > 1.3:
        r_dur = 1.20
        ri0 = max(0, int((climax_time - r_dur) * SR))
        r_len = min(int(r_dur * SR), n_total - ri0)
        if r_len > 400:
            rt = np.linspace(0.0, 1.0, r_len, dtype=np.float32)
            f_rise = 140.0 * (4.0 ** rt)
            r_ph = np.cumsum(2.0 * np.pi * f_rise / SR)
            riser = 0.15 * (rt ** 2.2) * np.sin(r_ph)
            sfx[ri0 : ri0 + r_len, 0] += riser
            sfx[ri0 : ri0 + r_len, 1] += riser

    return sfx


def synthesize_builtin_bgm(
    n_total: int,
    total_dur: float,
    climax_time: float | None,
) -> np.ndarray:
    """Procedural 130 BPM Dark D-minor Esports Reese Bass & Tactical Drum Pulse."""
    rng = np.random.default_rng(7)
    t = np.arange(n_total, dtype=np.float32) / SR
    prog_freqs = [36.71, 29.14, 49.00, 27.50]
    bar_len = 60.0 / 130.0 * 4.0
    bar_idx = (t / bar_len).astype(np.int32) % len(prog_freqs)
    f_base = np.choose(bar_idx, prog_freqs)

    ph1 = np.cumsum(2.0 * np.pi * f_base / SR)
    ph2 = np.cumsum(2.0 * np.pi * (f_base * 1.007) / SR)
    ph3 = np.cumsum(2.0 * np.pi * (f_base * 0.993) / SR)
    reese_l = 0.55 * np.sin(ph1) + 0.30 * signal.sawtooth(ph2)
    reese_r = 0.55 * np.sin(ph1) + 0.30 * signal.sawtooth(ph3)
    sos_lp = signal.butter(4, 145.0, btype="lowpass", fs=SR, output="sos")
    reese_l = signal.sosfilt(sos_lp, reese_l)
    reese_r = signal.sosfilt(sos_lp, reese_r)

    pad_l = 0.24 * np.sin(2 * np.pi * 146.83 * t) + 0.19 * np.sin(2 * np.pi * 174.61 * t + 0.4) + 0.15 * np.sin(2 * np.pi * 220.0 * t + 1.1)
    pad_r = 0.24 * np.sin(2 * np.pi * 146.83 * t + 0.2) + 0.19 * np.sin(2 * np.pi * 174.61 * t + 0.9) + 0.15 * np.sin(2 * np.pi * 220.0 * t + 0.3)
    sos_pad = signal.butter(2, [120.0, 1400.0], btype="bandpass", fs=SR, output="sos")
    pad_l = signal.sosfilt(sos_pad, pad_l)
    pad_r = signal.sosfilt(sos_pad, pad_r)

    bgm = np.stack([0.15 * reese_l + 0.07 * pad_l, 0.15 * reese_r + 0.07 * pad_r], axis=1).astype(np.float32)

    beat_len = 60.0 / 130.0
    sos_hp = signal.butter(2, 6500.0, btype="highpass", fs=SR, output="sos")
    for b in range(int(total_dur / beat_len)):
        bt = b * beat_len
        if climax_time is not None and (climax_time - 1.30 <= bt <= climax_time - 0.05):
            continue
        i0 = int(bt * SR)
        k_len = min(int(0.18 * SR), n_total - i0)
        if k_len > 100:
            kt = np.arange(k_len, dtype=np.float32) / SR
            kf = 44.0 + 95.0 * np.exp(-kt * 38.0)
            kick = 0.18 * np.sin(np.cumsum(2.0 * np.pi * kf / SR)) * np.exp(-kt * 14.0)
            bgm[i0 : i0 + k_len, 0] += kick
            bgm[i0 : i0 + k_len, 1] += kick
        for sub in (0.5, 0.75) if b % 2 == 1 else (0.5,):
            hi0 = int((bt + sub * beat_len) * SR)
            h_len = min(int(0.045 * SR), n_total - hi0)
            if h_len > 40:
                ht = np.arange(h_len, dtype=np.float32) / SR
                hat = 0.035 * signal.sosfilt(sos_hp, rng.standard_normal(h_len).astype(np.float32)) * np.exp(-ht * 65.0)
                bgm[hi0 : hi0 + h_len, 0] += hat * 0.65
                bgm[hi0 : hi0 + h_len, 1] += hat * 0.35

    return bgm


def mix_master_soundtrack(
    total_dur: float,
    game_track: np.ndarray,
    impact_times: list[tuple[float, float]],
    whoosh_times: list[float],
    heartbeat_ranges: list[tuple[float, float]],
    climax_time: float | None,
    custom_bgm_stereo: np.ndarray | None = None,
    custom_bgm_offset_sec: float = 0.0,
    bgm_volume: float = 0.80,
    flythrough_ranges: list[tuple[float, float]] | None = None,
) -> np.ndarray:
    """Combines cleaned CS2 game audio + BGM (custom beat-aligned or built-in) + SFX with sidechain ducking."""
    n_total = len(game_track)

    if custom_bgm_stereo is not None and len(custom_bgm_stereo) > SR:
        # Loop or slice custom BGM starting at optimal beat-matched offset
        start_samp = max(0, int(custom_bgm_offset_sec * SR))
        bgm = np.zeros((n_total, 2), dtype=np.float32)
        pos = 0
        src_pos = start_samp
        while pos < n_total:
            if src_pos >= len(custom_bgm_stereo):
                src_pos = 0
            chunk = min(n_total - pos, len(custom_bgm_stereo) - src_pos)
            bgm[pos : pos + chunk] = custom_bgm_stereo[src_pos : src_pos + chunk]
            pos += chunk
            src_pos += chunk
        # Normalize custom BGM RMS so loud mastered MP3s don't drown out CS2 gunshots
        rms = float(np.sqrt((bgm ** 2).mean()) + 1e-6)
        bgm = bgm * (0.16 / rms) * float(bgm_volume)
        sfx_scale = 0.65
    else:
        bgm = synthesize_builtin_bgm(n_total, total_dur, climax_time) * float(bgm_volume / 0.80)
        sfx_scale = 1.0

    # Master BGM fade-in / fade-out + gunshot sidechain ducking
    env = np.ones(n_total, dtype=np.float32)
    fi = min(int(0.9 * SR), n_total)
    fo = min(int(1.8 * SR), n_total)
    env[:fi] *= np.linspace(0.15, 1.0, fi, dtype=np.float32)
    env[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)

    for imp_t, _ in impact_times:
        d0 = max(0, int((imp_t - 0.04) * SR))
        d1 = min(n_total, int((imp_t + 0.50) * SR))
        if d1 > d0:
            dt = np.linspace(0.0, 1.0, d1 - d0, dtype=np.float32)
            duck = 0.28 + 0.72 * (dt ** 1.5)
            env[d0:d1] = np.minimum(env[d0:d1], duck)

    if climax_time is not None and custom_bgm_stereo is None:
        pre_c0 = max(0, int((climax_time - 1.20) * SR))
        pre_c1 = min(n_total, int(climax_time * SR))
        if pre_c1 > pre_c0:
            env[pre_c0:pre_c1] *= np.linspace(0.65, 0.18, pre_c1 - pre_c0, dtype=np.float32)

    bgm *= env[:, None]

    sfx = (
        synthesize_sfx_layer(
            n_total,
            impact_times,
            whoosh_times,
            heartbeat_ranges,
            climax_time,
            flythrough_ranges=flythrough_ranges,
        )
        * sfx_scale
    )

    sos_game_hp = signal.butter(2, 45.0, btype="highpass", fs=SR, output="sos")
    clean_game = np.stack(
        [signal.sosfilt(sos_game_hp, game_track[:, 0]), signal.sosfilt(sos_game_hp, game_track[:, 1])],
        axis=1,
    )

    mixed = clean_game * 1.08 + bgm + sfx
    mixed = np.tanh(mixed * 1.10) * 0.94
    return mixed.astype(np.float32)
