"""
Multi-Source Ultra-Fast Music Search, Instant Native Preview Player & Local Material Downloader.
- Concurrent multi-engine search:
  1) Domestic high-speed CDN music source (direct connection bypassing overseas proxy: ~0.3s search, ~0.12s preview)
  2) Hearthis.at API v2 global electronic / Phonk / DnB catalog (direct 192kbps MP3 streams, no API key)
  3) Audius Open API decentralized indie / electronic catalog (no API key)
- Plays / stops instant audio previews in background via Windows native winmm.dll MCI (zero extra popup window)
- Downloads full MP3s directly into `<APP_ROOT>/music_library/` as permanent local BGM material.
"""

from concurrent.futures import ThreadPoolExecutor, wait
import ctypes
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests

from .config import MUSIC_LIB_DIR, TMP_DIR, enforce_e_drive_temp

APP_TAG = "CS2AutoFragmovie"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

AUDIUS_BASE_URLS = [
    "https://api.audius.co/v1",
    "https://discoveryprovider.audius.co/v1",
]

# Persistent pooled HTTP sessions for zero-handshake-overhead search & instant preview
_CN_SESS = requests.Session()
_CN_SESS.trust_env = False  # Bypass local overseas VPN proxy (e.g. 127.0.0.1:7890) for domestic CDNs!
_CN_SESS.headers.update({"User-Agent": UA, "Referer": "https://music.163.com/"})

_GL_SESS = requests.Session()
_GL_SESS.headers.update({"User-Agent": UA})


@dataclass
class OnlineTrack:
    track_id: str
    title: str
    artist: str
    duration_sec: int
    genre: str
    source: str = "netease"       # "netease" | "hearthis" | "audius"
    stream_url: str = ""
    use_direct_conn: bool = True  # True = bypass system proxy for ultra-fast domestic CDN

    @property
    def duration_str(self) -> str:
        m = self.duration_sec // 60
        s = self.duration_sec % 60
        return f"{m:02d}:{s:02d}"

    @property
    def source_badge(self) -> str:
        if self.source == "netease":
            return "⚡极速"
        if self.source == "hearthis":
            return "🌍电音"
        return "🎵独立"

    @property
    def display_label(self) -> str:
        t = self.title[:30] + ("…" if len(self.title) > 30 else "")
        a = self.artist[:14] + ("…" if len(self.artist) > 14 else "")
        return f"[{self.duration_str}] {self.source_badge} {t} — {a}"


class WinmmAudioPreviewer:
    """Lightweight Windows native MCI MP3/WAV background audio previewer (no popup UI)."""

    ALIAS = "cs2_bgm_preview"

    def __init__(self):
        self._winmm = ctypes.windll.winmm
        self.is_playing = False
        self.current_file: Path | None = None

    def _mci(self, cmd: str) -> int:
        buf = ctypes.create_unicode_buffer(256)
        return int(self._winmm.mciSendStringW(cmd, buf, 255, 0))

    def stop(self):
        self._mci(f"stop {self.ALIAS}")
        self._mci(f"close {self.ALIAS}")
        self.is_playing = False

    def play_file(self, audio_path: Path, volume_0_to_1000: int = 750, start_sec: float = 0.0):
        self.stop()
        p_str = str(audio_path.resolve())
        rc = self._mci(f'open "{p_str}" type mpegvideo alias {self.ALIAS}')
        if rc != 0:
            rc = self._mci(f'open "{p_str}" alias {self.ALIAS}')
        if rc != 0:
            raise RuntimeError(f"Windows 音频设备无法打开试听文件 (MCI code={rc})")
        self._mci(f"set {self.ALIAS} time format milliseconds")
        self._mci(f"setaudio {self.ALIAS} volume to {max(0, min(1000, int(volume_0_to_1000)))}")
        start_ms = max(0, int(round(float(start_sec) * 1000.0)))
        if start_ms > 0:
            if self._mci(f"play {self.ALIAS} from {start_ms}") != 0:
                self._mci(f"play {self.ALIAS}")
        else:
            self._mci(f"play {self.ALIAS}")
        self.current_file = audio_path
        self.is_playing = True


def _search_netease(query: str, max_items: int = 22) -> list[OnlineTrack]:
    resp = _CN_SESS.post(
        "https://music.163.com/api/cloudsearch/pc",
        data={"s": query, "type": 1, "offset": 0, "limit": 36},
        timeout=3.5,
    )
    if resp.status_code != 200:
        return []
    songs = ((resp.json() or {}).get("result") or {}).get("songs") or []
    out: list[OnlineTrack] = []
    for s in songs:
        fee = int(s.get("fee") or 0)
        priv = s.get("privilege") or {}
        priv_fee = int(priv.get("fee") or fee)
        # Skip VIP-only / paid-album-only tracks (fee=1 or fee=4) so every listed track streams full MP3!
        if fee in (1, 4) or priv_fee in (1, 4):
            continue
        if priv.get("st", 0) < 0:
            continue
        dur = int(s.get("dt") or 0) // 1000
        if dur < 25 or dur > 480:
            continue
        sid = str(s.get("id") or "").strip()
        if not sid:
            continue
        title = str(s.get("name") or "Untitled").strip()
        artists = [str(a.get("name") or "").strip() for a in (s.get("ar") or []) if a.get("name")]
        artist = "/".join(artists[:2]) or "Unknown"
        out.append(
            OnlineTrack(
                track_id=f"ne_{sid}",
                title=title,
                artist=artist,
                duration_sec=dur,
                genre="FragBGM",
                source="netease",
                stream_url=f"https://music.163.com/song/media/outer/url?id={sid}.mp3",
                use_direct_conn=True,
            )
        )
        if len(out) >= max_items:
            break
    return out


def _search_hearthis(query: str, max_items: int = 12) -> list[OnlineTrack]:
    resp = _GL_SESS.get(
        "https://api-v2.hearthis.at/search/",
        params={"t": query, "type": "tracks", "page": 1, "count": 25},
        timeout=2.8,
    )
    if resp.status_code != 200:
        return []
    items = resp.json()
    if not isinstance(items, list):
        return []
    out: list[OnlineTrack] = []
    for it in items:
        dur = int(it.get("duration") or 0)
        # Exclude 1-hour DJ mixes; keep 25s~8min fragmovie-length tracks
        if dur < 25 or dur > 480:
            continue
        surl = str(it.get("stream_url") or it.get("download_url") or "").strip()
        tid = str(it.get("id") or "").strip()
        if not surl or not tid:
            continue
        title = str(it.get("title") or "Untitled").strip()
        artist = str((it.get("user") or {}).get("username") or "Unknown").strip()
        genre = str(it.get("genre") or "Electronic").strip()
        out.append(
            OnlineTrack(
                track_id=f"ht_{tid}",
                title=title,
                artist=artist,
                duration_sec=dur,
                genre=genre,
                source="hearthis",
                stream_url=surl,
                use_direct_conn=False,
            )
        )
        if len(out) >= max_items:
            break
    return out


def _search_audius(query: str, max_items: int = 10) -> list[OnlineTrack]:
    for base in AUDIUS_BASE_URLS:
        try:
            resp = _GL_SESS.get(
                f"{base}/tracks/search",
                params={"query": query, "app_name": APP_TAG},
                timeout=2.8,
            )
            if resp.status_code != 200:
                continue
            raw_list = (resp.json() or {}).get("data") or []
            out: list[OnlineTrack] = []
            for item in raw_list:
                if item.get("is_stream_gated"):
                    continue
                dur = int(item.get("duration") or 0)
                if dur < 25 or dur > 480:
                    continue
                tid = str(item.get("id") or "").strip()
                if not tid:
                    continue
                title = str(item.get("title") or "Untitled").strip()
                artist = str((item.get("user") or {}).get("name") or "Unknown").strip()
                genre = str(item.get("genre") or "Electronic").strip()
                out.append(
                    OnlineTrack(
                        track_id=f"au_{tid}",
                        title=title,
                        artist=artist,
                        duration_sec=dur,
                        genre=genre,
                        source="audius",
                        stream_url=f"{base}/tracks/{tid}/stream?app_name={APP_TAG}",
                        use_direct_conn=False,
                    )
                )
                if len(out) >= max_items:
                    break
            return out
        except Exception:
            continue
    return []


def search_online_tracks(query: str, limit: int = 32) -> list[OnlineTrack]:
    """
    Concurrently searches domestic high-speed CDN music + Hearthis.at EDM + Audius indie catalogs.
    Returns up to `limit` tracks quickly (~0.3s - 1.5s) without stalling on slow overseas nodes.
    """
    q = (query or "").strip() or "phonk"
    results_by_src: dict[str, list[OnlineTrack]] = {"netease": [], "hearthis": [], "audius": []}

    pool = ThreadPoolExecutor(max_workers=3)
    futs = {
        pool.submit(_search_netease, q, 22): "netease",
        pool.submit(_search_hearthis, q, 12): "hearthis",
        pool.submit(_search_audius, q, 10): "audius",
    }
    try:
        # Fast-path: wait up to 0.95s once started so domestic CDN results (~0.3s) return almost immediately
        # while still capturing fast global electronic results!
        done, not_done = wait(futs.keys(), timeout=0.95)
        for f in done:
            src = futs[f]
            try:
                results_by_src[src] = f.result() or []
            except Exception:
                pass

        if len(results_by_src["netease"]) < 6 and not_done:
            done2, _ = wait(not_done, timeout=2.8)
            for f in done2:
                src = futs[f]
                try:
                    results_by_src[src] = f.result() or []
                except Exception:
                    pass
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    merged: list[OnlineTrack] = []
    seen_keys: set[str] = set()
    for src in ("netease", "hearthis", "audius"):
        for tr in results_by_src[src]:
            norm_k = re.sub(r"\W+", "", f"{tr.title}_{tr.artist}".lower())
            if norm_k in seen_keys:
                continue
            seen_keys.add(norm_k)
            merged.append(tr)
            if len(merged) >= limit:
                return merged

    if not merged:
        raise RuntimeError("未检索到可用曲目，请尝试更换关键词（如 phonk / 战歌 / electronic / rock）或检查网络。")
    return merged


def _looks_like_valid_audio(first_bytes: bytes, content_type: str, final_url: str) -> bool:
    if "/404" in final_url:
        return False
    ct = (content_type or "").lower()
    if "text/html" in ct or "application/json" in ct:
        return False
    if first_bytes.startswith(b"ID3") or first_bytes.startswith(b"RIFF") or first_bytes.startswith(b"OggS") or first_bytes.startswith(b"fLaC"):
        return True
    if len(first_bytes) >= 2 and first_bytes[0] == 0xFF and (first_bytes[1] & 0xE0) == 0xE0:
        return True
    return "audio" in ct or "mpeg" in ct or "octet-stream" in ct


def download_online_track(
    track: OnlineTrack,
    save_to_library: bool = True,
    max_bytes: int | None = None,
    log_cb: Callable[[str], None] | None = None,
) -> Path:
    """
    Download an OnlineTrack MP3 to `<APP_ROOT>/music_library` (permanent material)
    or `<APP_ROOT>/cache/tmp` (instant preview clip when max_bytes is set).
    """
    enforce_e_drive_temp()
    safe_title = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", f"{track.title}_{track.artist}").strip("._ ")[:55]

    lib_existing = MUSIC_LIB_DIR / f"{safe_title}_{track.track_id}.mp3"
    if lib_existing.exists() and lib_existing.stat().st_size > 32768:
        return lib_existing

    if save_to_library:
        MUSIC_LIB_DIR.mkdir(parents=True, exist_ok=True)
        dest = lib_existing
    else:
        TMP_DIR.mkdir(parents=True, exist_ok=True)
        dest = TMP_DIR / f"preview_{track.track_id}.mp3"
        if dest.exists() and dest.stat().st_size > 32768:
            return dest

    sess = _CN_SESS if track.use_direct_conn else _GL_SESS
    candidate_urls = [track.stream_url] if track.stream_url else []
    if track.source == "audius":
        raw_id = track.track_id.removeprefix("au_")
        for base in AUDIUS_BASE_URLS:
            u = f"{base}/tracks/{raw_id}/stream?app_name={APP_TAG}"
            if u not in candidate_urls:
                candidate_urls.append(u)

    last_err = None
    for url in candidate_urls:
        try:
            with sess.get(
                url,
                stream=True,
                timeout=(4, 15),
                allow_redirects=True,
            ) as resp:
                if resp.status_code != 200:
                    last_err = f"HTTP {resp.status_code}"
                    continue

                it = resp.iter_content(chunk_size=65536)
                first_chunk = next(it, b"")
                if not first_chunk or not _looks_like_valid_audio(
                    first_chunk, resp.headers.get("Content-Type", ""), resp.url
                ):
                    last_err = "该曲目受版权限制无法直链播放，请换选列表中下一首"
                    continue

                part = dest.with_suffix(".part")
                written = 0
                with open(part, "wb") as f:
                    f.write(first_chunk)
                    written += len(first_chunk)
                    if max_bytes is None or written < max_bytes:
                        for chunk in it:
                            if not chunk:
                                continue
                            f.write(chunk)
                            written += len(chunk)
                            if max_bytes is not None and written >= max_bytes:
                                break

                if written < 16384:
                    part.unlink(missing_ok=True)
                    last_err = "音频流数据过短"
                    continue

                part.replace(dest)
                if log_cb:
                    mode_txt = "极速试听缓存" if max_bytes else "本地音乐素材"
                    log_cb(f"已完成{mode_txt}: {dest.name} ({written / (1024 ** 2):.2f} MB)")
                return dest
        except Exception as e:
            last_err = e

    raise RuntimeError(f"音乐获取失败: {last_err}")
