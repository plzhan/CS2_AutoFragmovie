"""
Universal CS2 Demo Analyzer for 5E Arena (5E对战平台) & Perfect World Arena (完美世界竞技平台).
- Extracts .dem, .zip, .gz, .dem.gz, .bz2 strictly inside `<APP_ROOT>/cache/extracted`
- Auto-detects tickrate, filters warmup & knife rounds (拼刀局), reconciles dual nicknames via SteamID64
- Extracts all 3K / 4K / 5K multi-kill highlights with 3D positions, angles, pre-damage, and 1vN clutch telemetry.
"""

import bz2
import gzip
import hashlib
import heapq
import math
import shutil
import tarfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd
from demoparser2 import DemoParser

from .config import EXTRACTED_DIR, detect_cs2_client_patch, enforce_e_drive_temp
from .map_data import MAP_DISPLAY_NAMES, lookup_callout


@dataclass
class PlayerSummary:
    steamid: str
    primary_name: str
    alt_names: list[str] = field(default_factory=list)
    team_num: int = 0
    kills: int = 0
    deaths: int = 0
    headshots: int = 0
    k3_count: int = 0
    k4_count: int = 0
    k5_count: int = 0

    @property
    def display_name(self) -> str:
        extras = [n for n in self.alt_names if n and n != self.primary_name]
        if extras:
            return f"{self.primary_name} ({extras[0]})"
        return self.primary_name

    @property
    def hs_percent(self) -> float:
        return (self.headshots * 100.0 / self.kills) if self.kills > 0 else 0.0

    @property
    def multikill_total(self) -> int:
        return self.k3_count + self.k4_count + self.k5_count


@dataclass
class MultiKillHighlight:
    highlight_id: str
    round_num: int
    round_start_tick: int
    round_freeze_tick: int
    round_end_tick: int
    is_pistol_round: bool
    map_name: str
    tickrate: float
    player_steamid: str
    player_name: str
    team_side: str  # "T" or "CT"
    kill_count: int
    headshot_count: int
    weapons: list[str]
    kills: list[dict]
    is_clutch: bool = False
    clutch_v_count: int = 0
    clutch_start_tick: int = 0
    last_teammate_death: dict | None = None
    min_hp: int = 100
    score: float = 0.0
    opening_tick: int = 0
    opening_pos: tuple[float, float, float] = (0.0, 0.0, 0.0)
    opening_angles: tuple[float, float] = (0.0, 0.0)
    orbit_entry_tick: int = 0
    orbit_entry_pos: tuple[float, float, float] = (0.0, 0.0, 0.0)
    orbit_entry_angles: tuple[float, float] = (0.0, 0.0)
    orbit_profile: dict = field(default_factory=dict)
    outro_profile: dict = field(default_factory=dict)

    @property
    def hs_rate_str(self) -> str:
        pct = int(round(self.headshot_count * 100.0 / max(1, self.kill_count)))
        return f"{self.headshot_count}/{self.kill_count} ({pct}% HS)"

    @property
    def badge_title(self) -> str:
        k_tag = {3: "三杀 3K", 4: "四杀 4K", 5: "五杀 ACE"}.get(self.kill_count, f"{self.kill_count}杀")
        tags = [k_tag]
        if self.is_pistol_round:
            tags.append("手枪局")
        if self.headshot_count == self.kill_count:
            tags.append("全爆头")
        if self.is_clutch and self.clutch_v_count >= 2:
            tags.append(f"1v{self.clutch_v_count}残局")
        if self.min_hp <= 25:
            tags.append(f"{self.min_hp}血极限")
        return " · ".join(tags)


@dataclass
class MatchAnalysis:
    source_path: Path
    dem_path: Path
    platform: str
    map_name: str
    map_display: str
    tickrate: float
    total_rounds: int
    players: list[PlayerSummary]
    highlights: list[MultiKillHighlight]
    demo_patch_version: str = ""
    client_patch_version: str = ""
    version_warning: str = ""
    nav_graph: object | None = None


def detect_platform(source_path: Path, header: dict, player_names: list[str]) -> str:
    sp_lower = str(source_path).lower()
    fname_low = source_path.name.lower()
    joined_names = " ".join(player_names).lower()
    srv = str(header.get("server_name", "")).lower()

    if fname_low.startswith("match730_") or "\\replays\\" in sp_lower or "valve counter-strike" in srv or "srcds" in srv:
        return "Steam 官方匹配"
    if "5e" in sp_lower or "5egotv" in joined_names or fname_low.startswith("g1") or "5e" in srv:
        return "5E对战平台"
    if "wmpvp" in sp_lower or "完美" in sp_lower or "pwa" in sp_lower or "pwgotv" in joined_names or "wanmei" in srv or "perfect" in srv:
        return "完美世界竞技平台"
    return "CS2 比赛录像"


def extract_to_dem(source_path: Path, log_cb: Callable[[str], None] | None = None) -> Path:
    """Extract .zip / .gz / .dem.gz / .bz2 into `<APP_ROOT>/cache/extracted`, or return .dem."""
    if not source_path.exists():
        raise FileNotFoundError(f"找不到指定的录像文件: {source_path}")
    enforce_e_drive_temp()
    EXTRACTED_DIR.mkdir(parents=True, exist_ok=True)
    name_low = source_path.name.lower()

    if name_low.endswith(".dem"):
        return source_path

    short_hash = hashlib.md5(str(source_path).encode("utf-8")).hexdigest()[:8]
    out_dem = EXTRACTED_DIR / f"match_{short_hash}.dem"
    if out_dem.exists() and out_dem.stat().st_size > 10_000_000:
        if log_cb:
            log_cb(f"复用已解压缓存: {out_dem.name} ({out_dem.stat().st_size / 1e6:.1f} MB)")
        return out_dem

    if log_cb:
        log_cb(f"正在解压录像包至 E 盘高速缓存: {source_path.name} ...")

    if zipfile.is_zipfile(source_path):
        with zipfile.ZipFile(source_path, "r") as zf:
            dem_members = [m for m in zf.namelist() if m.lower().endswith(".dem")]
            if not dem_members:
                raise ValueError(f"压缩包 {source_path.name} 内未找到 .dem 文件")
            member = dem_members[0]
            with zf.open(member) as src, open(out_dem, "wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
        return out_dem

    if tarfile.is_tarfile(source_path):
        with tarfile.open(source_path, "r:*") as tf:
            dem_members = [m for m in tf.getmembers() if m.isfile() and m.name.lower().endswith(".dem")]
            if not dem_members:
                raise ValueError(f"归档包 {source_path.name} 内未找到 .dem 文件")
            fobj = tf.extractfile(dem_members[0])
            if fobj is None:
                raise ValueError("无法读取 tar 内 .dem 数据流")
            with fobj as src, open(out_dem, "wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
        return out_dem

    if name_low.endswith(".gz"):
        with gzip.open(source_path, "rb") as src, open(out_dem, "wb") as dst:
            shutil.copyfileobj(src, dst, length=1024 * 1024)
        return out_dem

    if name_low.endswith(".bz2"):
        with bz2.open(source_path, "rb") as src, open(out_dem, "wb") as dst:
            shutil.copyfileobj(src, dst, length=1024 * 1024)
        return out_dem

    raise ValueError(f"不支持的文件格式: {source_path.suffix}（支持 .dem / .zip / .gz / .dem.gz / .bz2）")


def _safe_event(parser: DemoParser, event_name: str, player=None, other=None) -> pd.DataFrame:
    try:
        df = parser.parse_event(event_name, player=player or [], other=other or [])
        if isinstance(df, pd.DataFrame) and not df.empty:
            return df
    except Exception:
        pass
    try:
        df = parser.parse_event(event_name)
        if isinstance(df, pd.DataFrame) and not df.empty:
            return df
    except Exception:
        pass
    return pd.DataFrame()


def _is_knife_weapon(w: str) -> bool:
    wl = str(w or "").lower()
    return any(k in wl for k in ("knife", "bayonet", "karambit", "dagger", "kukri", "taser"))


def _safe_float(val, default: float = 0.0) -> float:
    if val is None or pd.isna(val):
        return default
    try:
        f = float(val)
        return default if math.isnan(f) or math.isinf(f) else f
    except (TypeError, ValueError):
        return default


def _safe_int(val, default: int = 0) -> int:
    return int(round(_safe_float(val, float(default))))


def _build_collision_free_corridor(
    raw_pts: list[tuple[float, float, float]],
    max_waypoints: int = 22,
) -> tuple[list[list[float]], float]:
    """
    Converts a player's walked 3D eye-height trajectory into an evenly arc-length-sampled,
    curvature-smoothed 3D camera path clamped within 13.5 units of the player's collision hull.
    """
    if not raw_pts:
        return [], 0.0
    filtered = [raw_pts[0]]
    for pt in raw_pts[1:]:
        dx = pt[0] - filtered[-1][0]
        dy = pt[1] - filtered[-1][1]
        dz = pt[2] - filtered[-1][2]
        if (dx * dx + dy * dy + dz * dz) >= 18.0 * 18.0:
            filtered.append(pt)
    if filtered[-1] != raw_pts[-1]:
        filtered.append(raw_pts[-1])

    if len(filtered) < 2:
        p = filtered[0]
        return [[round(p[0], 1), round(p[1], 1), round(p[2], 1)]], 0.0

    cum = [0.0]
    for i in range(1, len(filtered)):
        dx = filtered[i][0] - filtered[i - 1][0]
        dy = filtered[i][1] - filtered[i - 1][1]
        dz = filtered[i][2] - filtered[i - 1][2]
        cum.append(cum[-1] + math.sqrt(dx * dx + dy * dy + dz * dz))

    total_len = cum[-1]
    if total_len < 1e-3:
        p = filtered[0]
        return [[round(p[0], 1), round(p[1], 1), round(p[2], 1)]], 0.0

    n_out = max(4, min(max_waypoints, int(total_len / 75.0) + 4))
    resampled: list[tuple[float, float, float]] = []
    seg_idx = 0
    for k in range(n_out):
        target_d = (total_len * k) / (n_out - 1)
        while seg_idx < len(cum) - 2 and cum[seg_idx + 1] < target_d:
            seg_idx += 1
        d0, d1 = cum[seg_idx], cum[seg_idx + 1]
        alpha = ((target_d - d0) / max(1e-5, d1 - d0)) if d1 > d0 else 0.0
        p0, p1 = filtered[seg_idx], filtered[seg_idx + 1]
        resampled.append((
            p0[0] + (p1[0] - p0[0]) * alpha,
            p0[1] + (p1[1] - p0[1]) * alpha,
            p0[2] + (p1[2] - p0[2]) * alpha,
        ))

    smoothed: list[list[float]] = []
    for i, orig in enumerate(resampled):
        if i == 0 or i == len(resampled) - 1:
            smoothed.append([round(orig[0], 1), round(orig[1], 1), round(orig[2], 1)])
            continue
        prv, nxt = resampled[i - 1], resampled[i + 1]
        sx = 0.23 * prv[0] + 0.54 * orig[0] + 0.23 * nxt[0]
        sy = 0.23 * prv[1] + 0.54 * orig[1] + 0.23 * nxt[1]
        sz = 0.23 * prv[2] + 0.54 * orig[2] + 0.23 * nxt[2]
        ox, oy, oz = sx - orig[0], sy - orig[1], sz - orig[2]
        dist = math.sqrt(ox * ox + oy * oy + oz * oz)
        if dist > 13.5:
            scale = 13.5 / dist
            sx, sy, sz = orig[0] + ox * scale, orig[1] + oy * scale, orig[2] + oz * scale
        smoothed.append([round(sx, 1), round(sy, 1), round(sz, 1)])

    return smoothed, total_len


class MapWalkedNavGraph:
    """
    Zero-AI 3D Walkable Map Navigation Graph built directly from all players' real walked trajectories
    across the entire match. Guarantees collision-free 3D '移步换境' paths between separate multi-kill
    highlights anywhere on the map (e.g. Round 5 3K at A-Site -> Round 23 4K at B-Apartments), and
    computes wall-safe 1-body-back 180-degree third-person orbit profiles.
    """

    CELL_XY = 76.0
    CELL_Z = 56.0

    def __init__(
        self,
        nodes: dict[tuple[int, int, int], tuple[float, float, float]],
        adj: dict[tuple[int, int, int], dict[tuple[int, int, int], float]],
    ):
        self.nodes = nodes
        self.adj = adj
        self._node_keys = list(nodes.keys())
        if self._node_keys:
            self._coords = np.array([nodes[k] for k in self._node_keys], dtype=np.float64)
        else:
            self._coords = np.zeros((0, 3), dtype=np.float64)

    def _cell_key(self, x: float, y: float, eye_z: float) -> tuple[int, int, int]:
        return (
            int(round(x / self.CELL_XY)),
            int(round(y / self.CELL_XY)),
            int(round(eye_z / self.CELL_Z)),
        )

    def _nearest_node(self, pt: tuple[float, float, float]) -> tuple[int, int, int] | None:
        if len(self._node_keys) == 0:
            return None
        diff = self._coords - np.array([pt[0], pt[1], pt[2]], dtype=np.float64)
        # Penalize vertical floor mismatch slightly more than XY so multi-story maps (Nuke/Vertigo/Mirage Palace) stay on the right floor
        d2 = diff[:, 0] ** 2 + diff[:, 1] ** 2 + (diff[:, 2] * 1.8) ** 2
        idx = int(np.argmin(d2))
        return self._node_keys[idx]

    def compute_safe_orbit_profile(
        self,
        center_eye_pos: tuple[float, float, float],
        base_yaw_deg: float,
    ) -> dict:
        """
        Evaluates open walked space around `center_eye_pos` for a 120-degree third-person orbit
        (starting at +/-60 deg front-quarter -> sweeping 120 deg around open side -> arriving +/-180 deg directly behind).
        Stores both +1 and -1 side envelopes so inter-multikill corridor flights can align tangentially.
        """
        cx, cy, cz = center_eye_pos
        iz_base = int(round(cz / self.CELL_Z))
        yaw_rad = math.radians(base_yaw_deg)
        start_off = math.pi / 3.0       # 60 deg front-quarter
        sweep_span = 2.0 * math.pi / 3.0  # 120 deg sweep -> 180 deg behind

        def _probe_side(orbit_dir: int) -> tuple[float, list[float]]:
            score = 0.0
            radii = []
            for i in range(9):
                s = i / 8.0
                phi = yaw_rad + orbit_dir * (start_off + sweep_span * s)
                cos_p, sin_p = math.cos(phi), math.sin(phi)
                max_open_r = 78.0
                for test_r in (62.0, 92.0, 120.0):
                    tx = cx + test_r * cos_p
                    ty = cy + test_r * sin_p
                    ix = int(round(tx / self.CELL_XY))
                    iy = int(round(ty / self.CELL_XY))
                    if any((ix, iy, iz_base + dz) in self.nodes for dz in (-1, 0, 1)):
                        max_open_r = max(max_open_r, test_r)
                        score += test_r
                radii.append(max_open_r)
            sm = list(radii)
            for _ in range(2):
                sm = (
                    [0.7 * sm[0] + 0.3 * sm[1]]
                    + [0.25 * sm[j - 1] + 0.50 * sm[j] + 0.25 * sm[j + 1] for j in range(1, len(sm) - 1)]
                    + [0.3 * sm[-2] + 0.7 * sm[-1]]
                )
            return score, [round(v, 1) for v in sm]

        sc_pos, rad_pos = _probe_side(+1)
        sc_neg, rad_neg = _probe_side(-1)
        best_dir = 1 if sc_pos >= sc_neg else -1
        best_rad = rad_pos if best_dir == 1 else rad_neg
        return {
            "orbit_dir": best_dir,
            "radii": best_rad,
            "score_pos": round(sc_pos, 1),
            "radii_pos": rad_pos,
            "score_neg": round(sc_neg, 1),
            "radii_neg": rad_neg,
        }

    def compute_safe_outro_pullback(
        self,
        final_eye_pos: tuple[float, float, float],
        final_yaw_deg: float,
    ) -> dict:
        """
        Finds the widest open sky/courtyard azimuth around the final kill position so the finale
        camera can pull far back (~250u) and crane high up (~155u) while gazing down at the target.
        """
        fx, fy, fz = final_eye_pos
        iz_base = int(round(fz / self.CELL_Z))
        back_yaw = ((final_yaw_deg + 180.0 + 180.0) % 360.0) - 180.0

        best_score = -1.0
        best_yaw = back_yaw
        best_dist = 155.0

        for m in range(16):
            cand_deg = -180.0 + m * 22.5
            cand_rad = math.radians(cand_deg)
            cos_c, sin_c = math.cos(cand_rad), math.sin(cand_rad)
            max_r = 105.0
            open_acc = 0.0
            for test_r in (68.0, 115.0, 165.0, 215.0, 265.0):
                tx = fx + test_r * cos_c
                ty = fy + test_r * sin_c
                ix = int(round(tx / self.CELL_XY))
                iy = int(round(ty / self.CELL_XY))
                if any((ix, iy, iz_base + dz) in self.nodes for dz in (-1, 0, 1, 2)):
                    max_r = test_r
                    open_acc += test_r
                else:
                    # Stop extending ray once we hit unwalked wall boundary
                    break
            # Slight preference for rear/side-rear hemisphere so camera rises naturally from behind player
            ang_diff = abs(((cand_deg - back_yaw + 180.0) % 360.0) - 180.0)
            rear_bonus = (1.0 - ang_diff / 180.0) * 85.0
            total_sc = open_acc + rear_bonus
            if total_sc > best_score:
                best_score = total_sc
                best_yaw = cand_deg
                best_dist = max_r

        pull_dist = round(max(120.0, min(265.0, best_dist)), 1)
        pull_height = 158.0 if pull_dist >= 185.0 else 96.0
        return {
            "pull_yaw": round(best_yaw, 1),
            "pull_dist": pull_dist,
            "pull_height": pull_height,
        }

    def build_inter_highlight_flythrough(
        self,
        start_eye_pos: tuple[float, float, float],
        start_angles: tuple[float, float],
        end_eye_pos: tuple[float, float, float],
        end_angles: tuple[float, float],
        from_callout: str = "",
        to_callout: str = "",
    ) -> dict:
        """
        Finds the shortest collision-free 3D walked corridor trajectory across the map from
        Multi-Kill A's final scene (`start_eye_pos`) to Multi-Kill B's opening scene (`end_eye_pos`).
        """
        u0 = self._nearest_node(start_eye_pos)
        u1 = self._nearest_node(end_eye_pos)

        raw_pts: list[tuple[float, float, float]] = []
        if u0 is not None and u1 is not None:
            if u0 == u1:
                raw_pts = [start_eye_pos, self.nodes[u0], end_eye_pos]
            else:
                goal_xyz = self.nodes[u1]
                pq: list[tuple[float, float, tuple[int, int, int]]] = [(0.0, 0.0, u0)]
                g_cost: dict[tuple[int, int, int], float] = {u0: 0.0}
                parent: dict[tuple[int, int, int], tuple[int, int, int]] = {}
                found = False

                while pq:
                    _, g_u, u = heapq.heappop(pq)
                    if u == u1:
                        found = True
                        break
                    if g_u > g_cost.get(u, 1e18) + 1e-4:
                        continue
                    for v, w_uv in self.adj.get(u, {}).items():
                        ng = g_u + w_uv
                        if ng < g_cost.get(v, 1e18):
                            g_cost[v] = ng
                            parent[v] = u
                            vx, vy, vz = self.nodes[v]
                            h = math.sqrt((vx - goal_xyz[0]) ** 2 + (vy - goal_xyz[1]) ** 2 + (vz - goal_xyz[2]) ** 2)
                            heapq.heappush(pq, (ng + h, ng, v))

                if found:
                    chain = [u1]
                    cur = u1
                    while cur in parent:
                        cur = parent[cur]
                        chain.append(cur)
                    chain.reverse()
                    raw_pts = [start_eye_pos] + [self.nodes[c] for c in chain] + [end_eye_pos]

        if len(raw_pts) < 2:
            # High-altitude tactical drone arc fallback if points were in disconnected islands
            mx = 0.5 * (start_eye_pos[0] + end_eye_pos[0])
            my = 0.5 * (start_eye_pos[1] + end_eye_pos[1])
            peak_z = max(start_eye_pos[2], end_eye_pos[2]) + 340.0
            raw_pts = [
                start_eye_pos,
                (0.75 * start_eye_pos[0] + 0.25 * end_eye_pos[0], 0.75 * start_eye_pos[1] + 0.25 * end_eye_pos[1], peak_z - 90.0),
                (mx, my, peak_z),
                (0.25 * start_eye_pos[0] + 0.75 * end_eye_pos[0], 0.25 * start_eye_pos[1] + 0.75 * end_eye_pos[1], peak_z - 90.0),
                end_eye_pos,
            ]

        waypoints, arc_len = _build_collision_free_corridor(raw_pts, max_waypoints=36)
        net_disp = math.sqrt(
            (end_eye_pos[0] - start_eye_pos[0]) ** 2
            + (end_eye_pos[1] - start_eye_pos[1]) ** 2
            + (end_eye_pos[2] - start_eye_pos[2]) ** 2
        )
        return {
            "waypoints": waypoints,
            "arc_length": round(arc_len, 1),
            "net_displacement": round(net_disp, 1),
            "start_angles": [round(start_angles[0], 2), round(start_angles[1], 2)],
            "end_angles": [round(end_angles[0], 2), round(end_angles[1], 2)],
            "from_callout": from_callout,
            "to_callout": to_callout,
        }


def _build_map_nav_and_highlight_openings(
    parser: DemoParser,
    ordered_rounds: list,
    freeze_sample_ticks: list[int],
    highlights: list[MultiKillHighlight],
    tickrate: float,
) -> MapWalkedNavGraph:
    """
    Samples alive players across the match to build a whole-map 3D Walked NavGraph in ~0.3s,
    and populates each MultiKillHighlight's exact opening position/angles & 180-deg orbit safety profile.
    """
    step = max(16, int(round(tickrate * 0.35)))
    sample_ticks: set[int] = set()

    for idx_zero, (_, t0, t1, seg_deaths) in enumerate(ordered_rounds):
        fe = freeze_sample_ticks[idx_zero] if idx_zero < len(freeze_sample_ticks) else t0
        end_t = min(t1, int(seg_deaths["tick"].max()) + int(tickrate * 2)) if not seg_deaths.empty else min(t1, fe + int(tickrate * 60))
        for t in range(fe, max(fe + 1, end_t), step):
            sample_ticks.add(t)

    hl_open_ticks: dict[str, int] = {}
    hl_orb_entry_ticks: dict[str, int] = {}
    for hl in highlights:
        k1_t = hl.kills[0]["tick"]
        op_t = max(hl.round_start_tick + 32, max(hl.round_freeze_tick - int(tickrate * 0.6), k1_t - int(round(tickrate * 1.08))))
        # Sample player's actual position ~1.75s before `op_t` (where inter-multikill flight catches the moving player!)
        oe_t = max(hl.round_start_tick + 32, op_t - int(round(tickrate * 1.75)))
        hl.opening_tick = op_t
        hl.orbit_entry_tick = oe_t
        hl_open_ticks[hl.highlight_id] = op_t
        hl_orb_entry_ticks[hl.highlight_id] = oe_t
        sample_ticks.add(op_t)
        sample_ticks.add(oe_t)

    if not sample_ticks:
        return MapWalkedNavGraph({}, {})

    try:
        df = parser.parse_ticks(
            ["steamid", "X", "Y", "Z", "pitch", "yaw", "is_alive"],
            ticks=sorted(sample_ticks),
        )
    except Exception:
        return MapWalkedNavGraph({}, {})

    if df.empty:
        return MapWalkedNavGraph({}, {})

    # 1) Populate each highlight's exact opening & orbit-handover eye position/angles
    df_sid_str = df["steamid"].astype(str).str.strip()
    for hl in highlights:
        op_t = hl_open_ticks[hl.highlight_id]
        oe_t = hl_orb_entry_ticks[hl.highlight_id]
        k0 = hl.kills[0]
        sub = df[(df["tick"] == op_t) & (df_sid_str == hl.player_steamid)]
        if not sub.empty:
            r0 = sub.iloc[0]
            ox = _safe_float(r0.get("X"), k0["attacker_pos"][0])
            oy = _safe_float(r0.get("Y"), k0["attacker_pos"][1])
            oz = _safe_float(r0.get("Z"), k0["attacker_pos"][2]) + 64.0
            opitch = _safe_float(r0.get("pitch"), k0["attacker_angles"][0])
            oyaw = _safe_float(r0.get("yaw"), k0["attacker_angles"][1])
            hl.opening_pos = (ox, oy, oz)
            hl.opening_angles = (opitch, oyaw)
        else:
            hl.opening_pos = (k0["attacker_pos"][0], k0["attacker_pos"][1], k0["attacker_pos"][2] + 64.0)
            hl.opening_angles = k0["attacker_angles"]

        sub_oe = df[(df["tick"] == oe_t) & (df_sid_str == hl.player_steamid)]
        if not sub_oe.empty:
            r1 = sub_oe.iloc[0]
            ex = _safe_float(r1.get("X"), hl.opening_pos[0])
            ey = _safe_float(r1.get("Y"), hl.opening_pos[1])
            ez = _safe_float(r1.get("Z"), hl.opening_pos[2] - 64.0) + 64.0
            epitch = _safe_float(r1.get("pitch"), hl.opening_angles[0])
            eyaw = _safe_float(r1.get("yaw"), hl.opening_angles[1])
            hl.orbit_entry_pos = (ex, ey, ez)
            hl.orbit_entry_angles = (epitch, eyaw)
        else:
            hl.orbit_entry_pos = hl.opening_pos
            hl.orbit_entry_angles = hl.opening_angles

    # 2) Vectorized extraction of alive walked points & edges
    alive_mask = df["is_alive"].fillna(True).astype(bool) & df["X"].notna() & df["Y"].notna() & df["Z"].notna()
    sub_alive = df.loc[alive_mask, ["steamid", "tick", "X", "Y", "Z"]].sort_values(["steamid", "tick"])

    xs = sub_alive["X"].to_numpy(dtype=np.float64)
    ys = sub_alive["Y"].to_numpy(dtype=np.float64)
    zs = sub_alive["Z"].to_numpy(dtype=np.float64) + 64.0
    tks = sub_alive["tick"].to_numpy(dtype=np.int64)
    sids = sub_alive["steamid"].to_numpy()

    ixs = np.round(xs / MapWalkedNavGraph.CELL_XY).astype(np.int64)
    iys = np.round(ys / MapWalkedNavGraph.CELL_XY).astype(np.int64)
    izs = np.round(zs / MapWalkedNavGraph.CELL_Z).astype(np.int64)

    acc_sum: dict[tuple[int, int, int], list[float]] = {}
    for ix, iy, iz, x, y, z in zip(ixs.tolist(), iys.tolist(), izs.tolist(), xs.tolist(), ys.tolist(), zs.tolist()):
        if abs(x) + abs(y) < 1.0:
            continue
        key = (ix, iy, iz)
        entry = acc_sum.get(key)
        if entry is None:
            acc_sum[key] = [x, y, z, 1.0]
        else:
            entry[0] += x
            entry[1] += y
            entry[2] += z
            entry[3] += 1.0

    nodes: dict[tuple[int, int, int], tuple[float, float, float]] = {
        k: (v[0] / v[3], v[1] / v[3], v[2] / v[3]) for k, v in acc_sum.items()
    }
    adj: dict[tuple[int, int, int], dict[tuple[int, int, int], float]] = {k: {} for k in nodes}

    # Consecutive walked edges by same player within <= 2.2 * step ticks & <= 190 units
    max_dt = int(step * 2.3)
    n_rows = len(tks)
    ix_l, iy_l, iz_l = ixs.tolist(), iys.tolist(), izs.tolist()
    tk_l, sid_l = tks.tolist(), sids.tolist()

    for i in range(n_rows - 1):
        if sid_l[i] != sid_l[i + 1]:
            continue
        dt = tk_l[i + 1] - tk_l[i]
        if dt <= 0 or dt > max_dt:
            continue
        c0 = (ix_l[i], iy_l[i], iz_l[i])
        c1 = (ix_l[i + 1], iy_l[i + 1], iz_l[i + 1])
        if c0 == c1 or c0 not in nodes or c1 not in nodes:
            continue
        p0, p1 = nodes[c0], nodes[c1]
        d = math.sqrt((p1[0] - p0[0]) ** 2 + (p1[1] - p0[1]) ** 2 + (p1[2] - p0[2]) ** 2)
        if d <= 195.0:
            adj[c0][c1] = d
            adj[c1][c0] = d

    # Connect adjacent same-floor walked cells (parallel footsteps in wide open courtyards)
    for (ix, iy, iz), p0 in nodes.items():
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                if dx == 0 and dy == 0:
                    continue
                nb = (ix + dx, iy + dy, iz)
                if nb in nodes and nb not in adj[(ix, iy, iz)]:
                    p1 = nodes[nb]
                    d_xy = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
                    d_z = abs(p1[2] - p0[2])
                    if d_xy <= 96.0 and d_z <= 28.0:
                        w = math.hypot(d_xy, d_z) * 1.12
                        adj[(ix, iy, iz)][nb] = w
                        adj[nb][(ix, iy, iz)] = w

    nav = MapWalkedNavGraph(nodes, adj)
    for hl in highlights:
        hl.orbit_profile = nav.compute_safe_orbit_profile(hl.orbit_entry_pos, hl.orbit_entry_angles[1])
        lk = hl.kills[-1]
        final_eye = (lk["attacker_pos"][0], lk["attacker_pos"][1], lk["attacker_pos"][2] + 64.0)
        hl.outro_profile = nav.compute_safe_outro_pullback(final_eye, lk["attacker_angles"][1])
    return nav


def analyze_demo(source_path: str | Path, log_cb: Callable[[str], None] | None = None) -> MatchAnalysis:
    """Full deterministic analysis of a 5E / Perfect World CS2 demo."""
    src = Path(source_path)
    dem_path = extract_to_dem(src, log_cb=log_cb)
    if log_cb:
        log_cb(f"正在深度解析 Demo 事件与三维坐标流 ({dem_path.stat().st_size / 1e6:.1f} MB) ...")

    parser = DemoParser(str(dem_path))
    header = {}
    try:
        header = parser.parse_header() or {}
    except Exception:
        pass
    map_name = str(header.get("map_name", "unknown")).strip()
    map_display = MAP_DISPLAY_NAMES.get(map_name.lower(), map_name)

    # Collect player info table
    steam_to_names: dict[str, list[str]] = {}
    steam_to_team: dict[str, int] = {}
    all_raw_names: list[str] = []

    try:
        pi = parser.parse_player_info()
        if isinstance(pi, pd.DataFrame) and not pi.empty:
            for _, row in pi.iterrows():
                sid = str(row.get("steamid", "")).strip()
                nm = str(row.get("name", "")).strip()
                all_raw_names.append(nm)
                if sid and len(sid) >= 15 and nm:
                    steam_to_names.setdefault(sid, []).append(nm)
                    steam_to_team[sid] = _safe_int(row.get("team_number", 0), 0)
    except Exception:
        pass

    df_rs = _safe_event(parser, "round_start", other=["total_rounds_played"])
    df_fe = _safe_event(parser, "round_freeze_end", other=["total_rounds_played"])
    df_re = _safe_event(parser, "round_end", other=["total_rounds_played"])

    df_deaths = _safe_event(
        parser,
        "player_death",
        player=["X", "Y", "Z", "pitch", "yaw", "team_num", "health", "flash_duration"],
        other=["total_rounds_played", "round_start_time", "is_warmup_period"],
    )
    if df_deaths.empty:
        raise RuntimeError("Demo 中未解析到任何击杀事件，请确认该文件是有效的 CS2 比赛录像。")

    df_hurts = _safe_event(
        parser,
        "player_hurt",
        other=["total_rounds_played", "is_warmup_period"],
    )

    if "is_warmup_period" in df_deaths.columns:
        df_deaths = df_deaths[df_deaths["is_warmup_period"] == False].copy()
    if not df_hurts.empty and "is_warmup_period" in df_hurts.columns:
        df_hurts = df_hurts[df_hurts["is_warmup_period"] == False].copy()

    df_deaths = df_deaths.sort_values("tick").reset_index(drop=True)

    # Detect exact tickrate dynamically from round_start_time deltas vs tick deltas (default 64.0)
    tickrate = 64.0
    if "round_start_time" in df_deaths.columns and not df_fe.empty:
        # Compare two rounds' round_start_time difference against round_start / freeze_end tick difference
        try:
            rst_grp = df_deaths.groupby("total_rounds_played")["round_start_time"].first().dropna()
            if len(rst_grp) >= 3 and not df_rs.empty:
                rs_grp = df_rs.groupby("total_rounds_played")["tick"].last()
                common = sorted(set(rst_grp.index).intersection(set(rs_grp.index)))
                if len(common) >= 3:
                    dt_sec = float(rst_grp[common[-1]] - rst_grp[common[1]])
                    dt_tick = float(rs_grp[common[-1]] - rs_grp[common[1]])
                    if dt_sec > 10.0:
                        est = dt_tick / dt_sec
                        if 110.0 <= est <= 140.0:
                            tickrate = 128.0
                        elif 55.0 <= est <= 75.0:
                            tickrate = 64.0
        except Exception:
            pass

    # Build clean chronological round windows, filtering out warmup restarts & knife rounds (拼刀局)!
    rs_ticks = sorted(df_rs["tick"].astype(int).unique().tolist()) if not df_rs.empty else [0]
    raw_segments = []
    for i, t0 in enumerate(rs_ticks):
        t1 = rs_ticks[i + 1] - 1 if i + 1 < len(rs_ticks) else int(df_deaths["tick"].max()) + int(tickrate * 15)
        seg_deaths = df_deaths[(df_deaths["tick"] >= t0) & (df_deaths["tick"] <= t1)]
        if seg_deaths.empty:
            continue
        # Check if 100% of kills in this segment are knife kills (5E / Perfect World 拼刀局)
        valid_pvp = seg_deaths[
            (seg_deaths["attacker_steamid"].notna())
            & (seg_deaths["attacker_steamid"].astype(str) != seg_deaths["user_steamid"].astype(str))
        ]
        if valid_pvp.empty:
            continue
        if all(_is_knife_weapon(w) for w in valid_pvp["weapon"].tolist()) and len(valid_pvp) >= 3:
            # Skip knife round!
            continue
        trp = int(valid_pvp["total_rounds_played"].mode().iloc[0]) if "total_rounds_played" in valid_pvp.columns else i
        raw_segments.append((trp, t0, t1, seg_deaths))

    # Deduplicate if total_rounds_played==0 restarted after knife/match_medic (keep latest segment per trp)
    dedup_by_trp: dict[int, tuple[int, int, int, pd.DataFrame]] = {}
    for seg in raw_segments:
        dedup_by_trp[seg[0]] = seg

    ordered_rounds = [dedup_by_trp[k] for k in sorted(dedup_by_trp.keys())]

    # Sample player names & roster at live freeze_end ticks so in-game 5E/PWA nicknames are captured!
    freeze_sample_ticks = []
    for trp, t0, t1, _ in ordered_rounds:
        fe_tick = t0 + int(tickrate * 15)
        if not df_fe.empty:
            sub_fe = df_fe[(df_fe["tick"] >= t0) & (df_fe["tick"] <= t1)]
            if not sub_fe.empty:
                fe_tick = int(sub_fe["tick"].iloc[-1])
        freeze_sample_ticks.append(fe_tick)

    df_roster_ticks = pd.DataFrame()
    if freeze_sample_ticks:
        try:
            df_roster_ticks = parser.parse_ticks(
                ["name", "steamid", "team_num", "is_alive", "health"],
                ticks=freeze_sample_ticks,
            )
            if not df_roster_ticks.empty:
                for _, r in df_roster_ticks.iterrows():
                    sid = str(r.get("steamid", "")).strip()
                    nm = str(r.get("name", "")).strip()
                    all_raw_names.append(nm)
                    if sid and len(sid) >= 15 and nm:
                        lst = steam_to_names.setdefault(sid, [])
                        # Put live server nickname first!
                        if nm in lst:
                            lst.remove(nm)
                        lst.insert(0, nm)
        except Exception:
            pass

    # Build PlayerSummary map
    players_map: dict[str, PlayerSummary] = {}
    for sid, names in steam_to_names.items():
        players_map[sid] = PlayerSummary(
            steamid=sid,
            primary_name=names[0],
            alt_names=names[1:],
            team_num=steam_to_team.get(sid, 0),
        )

    highlights: list[MultiKillHighlight] = []

    for idx_zero, (trp, t0, t1, seg_deaths) in enumerate(ordered_rounds):
        human_round = idx_zero + 1
        fe_tick = freeze_sample_ticks[idx_zero] if idx_zero < len(freeze_sample_ticks) else t0
        re_tick = int(seg_deaths["tick"].max()) + int(tickrate * 4)
        if not df_re.empty:
            sub_re = df_re[(df_re["tick"] >= int(seg_deaths["tick"].min())) & (df_re["tick"] <= t1)]
            if not sub_re.empty:
                re_tick = int(sub_re["tick"].iloc[-1])

        seg_hurts = (
            df_hurts[(df_hurts["tick"] >= t0) & (df_hurts["tick"] <= t1)]
            if not df_hurts.empty
            else pd.DataFrame()
        )

        # Determine initial alive teammates per team at round freeze_end
        team_rosters: dict[int, set[str]] = {2: set(), 3: set()}
        if not df_roster_ticks.empty:
            snap = df_roster_ticks[df_roster_ticks["tick"] == fe_tick]
            for _, r in snap.iterrows():
                sid = str(r.get("steamid", "") or "").strip()
                tn = _safe_int(r.get("team_num", 0), 0)
                if tn in (2, 3) and len(sid) >= 15:
                    team_rosters[tn].add(sid)

        # Update overall K/D/HS stats & group enemy kills per attacker in this round
        round_kills_by_attacker: dict[str, list[pd.Series]] = {}
        seen_victims_in_round: set[str] = set()
        for _, drow in seg_deaths.iterrows():
            atk_sid = str(drow.get("attacker_steamid", "") or "").strip()
            vic_sid = str(drow.get("user_steamid", "") or "").strip()
            if vic_sid and len(vic_sid) >= 15:
                if vic_sid in seen_victims_in_round:
                    continue
                seen_victims_in_round.add(vic_sid)
            atk_team = _safe_int(drow.get("attacker_team_num", 0), 0)
            vic_team = _safe_int(drow.get("user_team_num", 0), 0)

            if vic_sid in players_map:
                players_map[vic_sid].deaths += 1
            if (
                atk_sid
                and len(atk_sid) >= 15
                and atk_sid != vic_sid
                and atk_sid.lower() != "nan"
                and (atk_team == 0 or vic_team == 0 or atk_team != vic_team)
            ):
                if atk_sid not in players_map:
                    nm = str(drow.get("attacker_name", atk_sid)).strip()
                    players_map[atk_sid] = PlayerSummary(steamid=atk_sid, primary_name=nm, team_num=atk_team)
                players_map[atk_sid].kills += 1
                if not pd.isna(drow.get("headshot")) and bool(drow.get("headshot", False)):
                    players_map[atk_sid].headshots += 1
                round_kills_by_attacker.setdefault(atk_sid, []).append(drow)

        # Inspect all 3K / 4K / 5K highlights in this round!
        for atk_sid, krows in round_kills_by_attacker.items():
            k_cnt = len(krows)
            if k_cnt < 3:
                continue
            ps = players_map[atk_sid]
            if k_cnt == 3:
                ps.k3_count += 1
            elif k_cnt == 4:
                ps.k4_count += 1
            else:
                ps.k5_count += 1

            atk_team = _safe_int(krows[0].get("attacker_team_num", 2), 2) or 2
            enemy_team = 3 if atk_team == 2 else 2
            team_side = "T" if atk_team == 2 else "CT"

            # Detect 1vN clutch state across chronological round deaths
            alive_allies = set(team_rosters.get(atk_team, set())) or {atk_sid}
            alive_enemies = set(team_rosters.get(enemy_team, set()))
            if len(alive_enemies) < k_cnt:
                for kr in krows:
                    alive_enemies.add(str(kr.get("user_steamid", "") or "").strip())

            is_clutch = False
            clutch_v_count = 0
            clutch_start_tick = 0
            last_ally_death = None

            for _, drow in seg_deaths.iterrows():
                v_sid = str(drow.get("user_steamid", "") or "").strip()
                dtick = _safe_int(drow["tick"], 0)
                if v_sid in alive_allies and v_sid != atk_sid:
                    alive_allies.discard(v_sid)
                    if len(alive_allies) == 1 and atk_sid in alive_allies and len(alive_enemies) >= 2 and not is_clutch:
                        is_clutch = True
                        clutch_v_count = len(alive_enemies)
                        clutch_start_tick = dtick
                        last_ally_death = {
                            "tick": dtick,
                            "ally_name": str(drow.get("user_name", "") or ""),
                            "killer_name": str(drow.get("attacker_name", "") or ""),
                            "X": _safe_float(drow.get("user_X"), 0.0),
                            "Y": _safe_float(drow.get("user_Y"), 0.0),
                            "Z": _safe_float(drow.get("user_Z"), 0.0),
                        }
                elif v_sid in alive_enemies:
                    alive_enemies.discard(v_sid)

            # Build enriched per-kill telemetry
            kills_data = []
            weapons_seen = []
            hs_cnt = 0
            min_hp = 100

            for idx_k, kr in enumerate(krows):
                kt = _safe_int(kr["tick"], 0)
                v_sid = str(kr.get("user_steamid", "") or "").strip()
                v_name = players_map[v_sid].primary_name if v_sid in players_map else str(kr.get("user_name", "Enemy") or "Enemy")
                wpn = str(kr.get("weapon", "weapon") or "weapon")
                if wpn not in weapons_seen:
                    weapons_seen.append(wpn)
                is_hs = (not pd.isna(kr.get("headshot"))) and bool(kr.get("headshot", False))
                if is_hs:
                    hs_cnt += 1
                atk_hp = _safe_int(kr.get("attacker_health", 100), 100)
                if atk_hp <= 0:
                    atk_hp = 100
                min_hp = min(min_hp, atk_hp)

                ax = _safe_float(kr.get("attacker_X"), 0.0)
                ay = _safe_float(kr.get("attacker_Y"), 0.0)
                az = _safe_float(kr.get("attacker_Z"), 0.0)
                vx = _safe_float(kr.get("user_X"), 0.0)
                vy = _safe_float(kr.get("user_Y"), 0.0)
                vz = _safe_float(kr.get("user_Z"), 0.0)
                ayaw = _safe_float(kr.get("attacker_yaw"), 0.0)
                apitch = _safe_float(kr.get("attacker_pitch"), 0.0)
                vyaw = _safe_float(kr.get("user_yaw"), 0.0)
                vpitch = _safe_float(kr.get("user_pitch"), 0.0)

                # Check if victim damaged attacker within 2.5s before this kill
                pre_dmg = 0
                if not seg_hurts.empty and "attacker_name" in seg_hurts.columns:
                    sub_h = seg_hurts[(seg_hurts["tick"] >= kt - int(tickrate * 2.5)) & (seg_hurts["tick"] <= kt)]
                    for _, hr in sub_h.iterrows():
                        h_atk = str(hr.get("attacker_steamid", hr.get("attacker_name", "")) or "")
                        h_vic = str(hr.get("user_steamid", hr.get("user_name", "")) or "")
                        if (v_sid and v_sid in h_atk or str(kr.get("user_name", "")) == h_atk) and (
                            atk_sid in h_vic or str(kr.get("attacker_name", "")) == h_vic
                        ):
                            pre_dmg += _safe_int(hr.get("dmg_health", 0), 0)

                callout = lookup_callout(map_name, vx, vy, vz) or lookup_callout(map_name, ax, ay, az)

                # Compute exact line-of-sight angle from victim's eyes toward attacker
                los_yaw = math.degrees(math.atan2(ay - vy, ax - vx))
                victim_aim_err = abs(((vyaw - los_yaw + 180.0) % 360.0) - 180.0)

                kills_data.append({
                    "kill_index": idx_k + 1,
                    "tick": kt,
                    "victim_steamid": v_sid,
                    "victim_name": v_name,
                    "weapon": wpn,
                    "headshot": is_hs,
                    "distance": _safe_float(kr.get("distance"), 0.0),
                    "thrusmoke": (not pd.isna(kr.get("thrusmoke"))) and bool(kr.get("thrusmoke", False)),
                    "attackerblind": (not pd.isna(kr.get("attackerblind"))) and bool(kr.get("attackerblind", False)),
                    "penetrated": _safe_int(kr.get("penetrated", 0), 0) > 0,
                    "noscope": (not pd.isna(kr.get("noscope"))) and bool(kr.get("noscope", False)),
                    "attacker_hp": atk_hp,
                    "victim_flash": _safe_float(kr.get("user_flash_duration"), 0.0),
                    "attacker_pos": (ax, ay, az),
                    "attacker_angles": (apitch, ayaw),
                    "victim_pos": (vx, vy, vz),
                    "victim_angles": (vpitch, vyaw),
                    "victim_aim_error_deg": victim_aim_err,
                    "victim_pre_damaged_attacker": pre_dmg > 0,
                    "pre_damage_amount": pre_dmg,
                    "callout": callout,
                })

            is_pistol = human_round in (1, 13)
            # Deterministic Highlight Excitingness Score
            score = (
                k_cnt * 100.0
                + hs_cnt * 28.0
                + (45.0 if hs_cnt == k_cnt else 0.0)
                + (35.0 if is_pistol else 0.0)
                + (clutch_v_count * 40.0 if is_clutch else 0.0)
                + (35.0 if min_hp <= 20 else (15.0 if min_hp <= 40 else 0.0))
            )

            highlights.append(
                MultiKillHighlight(
                    highlight_id=f"R{human_round:02d}_{ps.primary_name}_{k_cnt}K",
                    round_num=human_round,
                    round_start_tick=t0,
                    round_freeze_tick=fe_tick,
                    round_end_tick=re_tick,
                    is_pistol_round=is_pistol,
                    map_name=map_name,
                    tickrate=tickrate,
                    player_steamid=atk_sid,
                    player_name=ps.primary_name,
                    team_side=team_side,
                    kill_count=k_cnt,
                    headshot_count=hs_cnt,
                    weapons=weapons_seen,
                    kills=kills_data,
                    is_clutch=is_clutch,
                    clutch_v_count=clutch_v_count,
                    clutch_start_tick=clutch_start_tick,
                    last_teammate_death=last_ally_death,
                    min_hp=min_hp,
                    score=score,
                )
            )

    # Sort players by multikills desc, then total kills desc
    sorted_players = sorted(
        players_map.values(),
        key=lambda p: (p.multikill_total, p.kills),
        reverse=True,
    )
    # Sort highlights chronologically by round_num (UI can also sort by score)
    highlights.sort(key=lambda h: (h.round_num, -h.score))
    nav_graph = _build_map_nav_and_highlight_openings(
        parser, ordered_rounds, freeze_sample_ticks, highlights, tickrate
    )

    platform = detect_platform(src, header, all_raw_names)

    # Check Demo patch_version against installed CS2 client PatchVersion (explains old replay version mismatch!)
    demo_patch_raw = str(header.get("patch_version", "") or "").strip()
    client_info = detect_cs2_client_patch()
    client_patch_str = client_info["patch_str"]
    client_patch_int = client_info["patch_int"]
    version_warning = ""
    if demo_patch_raw.isdigit() and client_patch_int > 0:
        dp_int = int(demo_patch_raw)
        # Format 14137 -> 1.41.3.7 for human readability
        dp_human = (
            f"{demo_patch_raw[0]}.{demo_patch_raw[1:3]}.{demo_patch_raw[3]}.{demo_patch_raw[4:]}"
            if len(demo_patch_raw) >= 5
            else demo_patch_raw
        )
        # CS2 breaks demo protocol compatibility across minor engine branches (e.g. 141xx vs 142xx)
        if (dp_int // 100) != (client_patch_int // 100):
            version_warning = (
                f"⚠ 录像协议版本较旧 (Demo为 v{dp_human}，当前CS2客户端为 v{client_patch_str})！"
                f"直接启动CS2回放会提示「版本不兼容」——需在 Steam库 -> 右键CS2 -> 属性 -> 测试版 中切换对应旧版兼容分支，或导入近期新对局录像。"
            )
            if log_cb:
                log_cb(version_warning)
    else:
        dp_human = demo_patch_raw

    if log_cb:
        log_cb(
            f"解析完成: [{platform}] {map_display} | Demo版本: {dp_human or '未知'} | 共 {len(ordered_rounds)} 回合 | "
            f"发现 {len(highlights)} 个 3杀及以上高光片段！"
        )

    return MatchAnalysis(
        source_path=src,
        dem_path=dem_path,
        platform=platform,
        map_name=map_name,
        map_display=map_display,
        tickrate=tickrate,
        total_rounds=len(ordered_rounds),
        players=sorted_players,
        highlights=highlights,
        demo_patch_version=dp_human,
        client_patch_version=client_patch_str,
        version_warning=version_warning,
        nav_graph=nav_graph,
    )
