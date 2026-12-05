"""Координаты радаров карт CS2 для преобразования мировых (X, Y) в 2D-радар (0..1, 0..1).

Формула Valve Source 2 (overviews/*.txt, размер 1024×1024):
    u = (x - pos_x) / (scale * 1024)
    v = (pos_y - y) / (scale * 1024)
"""

import math
import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class MapMeta:
    name: str
    pos_x: float
    pos_y: float
    scale: float
    image: str | None = None
    lower_image: str | None = None
    lower_z: float | None = None
    callouts: tuple[tuple[str, float, float, str], ...] = ()
    # Упрощённые тактические зоны (x, y, w, h) в координатах 0..1 для запасного векторного радара
    zones: tuple[tuple[float, float, float, float, str], ...] = ()


MAPS: dict[str, MapMeta] = {
    "de_mirage": MapMeta(
        name="de_mirage",
        pos_x=-3230.0,
        pos_y=1713.0,
        scale=5.0,
        image="/assets/radars/de_mirage.png",
        callouts=(
            ("A Site", 0.54, 0.76, "site"),
            ("B Site", 0.23, 0.28, "site"),
            ("Mid", 0.52, 0.48, "area"),
            ("Window", 0.37, 0.45, "area"),
            ("Connector", 0.44, 0.62, "area"),
            ("Palace", 0.72, 0.85, "area"),
            ("A Ramp", 0.72, 0.68, "area"),
            ("B Apps", 0.42, 0.14, "area"),
            ("CT Spawn", 0.28, 0.70, "spawn"),
            ("T Spawn", 0.87, 0.36, "spawn"),
        ),
        zones=(
            (0.47, 0.68, 0.19, 0.19, "site"),
            (0.13, 0.16, 0.16, 0.18, "site"),
            (0.42, 0.36, 0.22, 0.22, "mid"),
            (0.18, 0.65, 0.16, 0.16, "ct"),
            (0.81, 0.27, 0.14, 0.20, "t"),
        ),
    ),
    "de_dust2": MapMeta(
        name="de_dust2",
        pos_x=-2476.0,
        pos_y=3239.0,
        scale=4.4,
        image="/assets/radars/de_dust2.png",
        callouts=(
            ("A Site", 0.80, 0.16, "site"),
            ("B Site", 0.21, 0.14, "site"),
            ("Mid", 0.47, 0.46, "area"),
            ("A Long", 0.82, 0.48, "area"),
            ("A Short", 0.62, 0.30, "area"),
            ("B Tunnels", 0.22, 0.55, "area"),
            ("CT Spawn", 0.62, 0.21, "spawn"),
            ("T Spawn", 0.39, 0.91, "spawn"),
        ),
        zones=(
            (0.70, 0.10, 0.17, 0.15, "site"),
            (0.11, 0.10, 0.16, 0.17, "site"),
            (0.39, 0.35, 0.16, 0.26, "mid"),
        ),
    ),
    "de_inferno": MapMeta(
        name="de_inferno",
        pos_x=-2087.0,
        pos_y=3870.0,
        scale=4.9,
        image="/assets/radars/de_inferno.png",
        callouts=(
            ("A Site", 0.81, 0.69, "site"),
            ("B Site", 0.49, 0.22, "site"),
            ("Banana", 0.46, 0.47, "area"),
            ("Mid", 0.50, 0.68, "area"),
            ("Apps", 0.76, 0.86, "area"),
            ("CT Spawn", 0.90, 0.35, "spawn"),
            ("T Spawn", 0.10, 0.67, "spawn"),
        ),
        zones=(
            (0.72, 0.58, 0.17, 0.18, "site"),
            (0.41, 0.14, 0.16, 0.17, "site"),
            (0.40, 0.38, 0.14, 0.20, "mid"),
        ),
    ),
    "de_nuke": MapMeta(
        name="de_nuke",
        pos_x=-3453.0,
        pos_y=2887.0,
        scale=7.0,
        image="/assets/radars/de_nuke.png",
        lower_image="/assets/radars/de_nuke_lower.png",
        lower_z=-495.0,
        callouts=(
            ("A Site", 0.58, 0.48, "site"),
            ("B Site (низ)", 0.58, 0.58, "site"),
            ("Outside", 0.57, 0.74, "area"),
            ("Ramp", 0.66, 0.36, "area"),
            ("Lobby", 0.44, 0.44, "area"),
            ("CT Spawn", 0.82, 0.45, "spawn"),
            ("T Spawn", 0.19, 0.54, "spawn"),
        ),
    ),
    "de_ancient": MapMeta(
        name="de_ancient",
        pos_x=-2953.0,
        pos_y=2164.0,
        scale=5.0,
        image="/assets/radars/de_ancient.png",
        callouts=(
            ("A Site", 0.31, 0.25, "site"),
            ("B Site", 0.80, 0.40, "site"),
            ("Mid", 0.53, 0.46, "area"),
            ("Donut", 0.37, 0.44, "area"),
            ("Cave", 0.66, 0.46, "area"),
            ("CT Spawn", 0.51, 0.17, "spawn"),
            ("T Spawn", 0.49, 0.87, "spawn"),
        ),
        zones=(
            (0.16, 0.20, 0.16, 0.18, "site"),
            (0.70, 0.36, 0.16, 0.18, "site"),
            (0.45, 0.36, 0.16, 0.22, "mid"),
        ),
    ),
    "de_anubis": MapMeta(
        name="de_anubis",
        pos_x=-2796.0,
        pos_y=3328.0,
        scale=5.22,
        image="/assets/radars/de_anubis.png",
        callouts=(
            ("A Site", 0.77, 0.30, "site"),
            ("B Site", 0.28, 0.44, "site"),
            ("Mid", 0.52, 0.45, "area"),
            ("Canal", 0.42, 0.60, "area"),
            ("CT Spawn", 0.61, 0.22, "spawn"),
            ("T Spawn", 0.58, 0.93, "spawn"),
        ),
    ),
    "de_overpass": MapMeta(
        name="de_overpass",
        pos_x=-4831.0,
        pos_y=1781.0,
        scale=5.2,
        image="/assets/radars/de_overpass.png",
        callouts=(
            ("A Site", 0.55, 0.23, "site"),
            ("B Site", 0.70, 0.31, "site"),
            ("Long", 0.28, 0.45, "area"),
            ("Monster", 0.75, 0.48, "area"),
            ("CT Spawn", 0.49, 0.20, "spawn"),
            ("T Spawn", 0.66, 0.93, "spawn"),
        ),
    ),
    "de_vertigo": MapMeta(
        name="de_vertigo",
        pos_x=-3168.0,
        pos_y=1762.0,
        scale=4.0,
        image="/assets/radars/de_vertigo.png",
        lower_image="/assets/radars/de_vertigo_lower.png",
        lower_z=11700.0,
        callouts=(
            ("A Site", 0.70, 0.58, "site"),
            ("B Site", 0.22, 0.22, "site"),
            ("Mid", 0.47, 0.36, "area"),
            ("CT Spawn", 0.54, 0.25, "spawn"),
            ("T Spawn", 0.20, 0.75, "spawn"),
        ),
    ),
    "de_train": MapMeta(
        name="de_train",
        pos_x=-2308.0,
        pos_y=2078.0,
        scale=4.082077,
        image="/assets/radars/de_train.png",
        lower_image="/assets/radars/de_train_lower.png",
        lower_z=-50.0,
        callouts=(
            ("A Site", 0.63, 0.49, "site"),
            ("B Site", 0.52, 0.76, "site"),
            ("Ivy", 0.65, 0.25, "area"),
            ("CT Spawn", 0.86, 0.77, "spawn"),
            ("T Spawn", 0.12, 0.25, "spawn"),
        ),
    ),
    "de_cache": MapMeta(
        name="de_cache",
        pos_x=-2000.0,
        pos_y=3250.0,
        scale=5.5,
        image="/assets/radars/de_cache.png",
        callouts=(
            ("A Site", 0.33, 0.26, "site"),
            ("B Site", 0.35, 0.79, "site"),
            ("Mid", 0.53, 0.51, "area"),
            ("CT Spawn", 0.10, 0.47, "spawn"),
            ("T Spawn", 0.89, 0.58, "spawn"),
        ),
    ),
}


def is_lower_level(map_name: str | None, z: float | None) -> bool:
    if z is None:
        return False
    meta = MAPS.get((map_name or "").lower())
    if meta is None or meta.lower_z is None:
        return False
    return z < meta.lower_z


def world_to_radar(
    map_name: str | None, x: float | None, y: float | None
) -> tuple[float, float] | None:
    if x is None or y is None:
        return None
    meta = MAPS.get((map_name or "").lower())
    if meta is None:
        # Запасная нормализация, если карта нестандартная
        u = max(0.02, min(0.98, (x + 3000.0) / 6000.0))
        v = max(0.02, min(0.98, (3000.0 - y) / 6000.0))
        return round(u, 4), round(v, 4)
    span = meta.scale * 1024.0
    u = max(0.01, min(0.99, (x - meta.pos_x) / span))
    v = max(0.01, min(0.99, (meta.pos_y - y) / span))
    return round(u, 4), round(v, 4)


def radar_meta_dict(map_name: str | None) -> dict[str, Any]:
    meta = MAPS.get((map_name or "").lower())
    if meta is None:
        return {
            "map_name": map_name or "unknown",
            "scale": 5.0,
            "image": None,
            "lower_image": None,
            "lower_z": None,
            "callouts": [],
            "zones": [],
        }
    return {
        "map_name": meta.name,
        "scale": meta.scale,
        "image": meta.image,
        "lower_image": meta.lower_image,
        "lower_z": meta.lower_z,
        "callouts": [
            {"label": label, "u": u, "v": v, "kind": kind} for label, u, v, kind in meta.callouts
        ],
        "zones": [
            {"x": x, "y": y, "w": w, "h": h, "kind": kind} for x, y, w, h, kind in meta.zones
        ],
    }


_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_PLACE_ALIASES: dict[str, str] = {
    "bombsitea": "A Site",
    "bombsiteb": "B Site",
    "asite": "A Site",
    "bsite": "B Site",
    "snipersnest": "Window",
    "ctspawn": "CT Spawn",
    "tspawn": "T Spawn",
    "topofmid": "Top Mid",
    "aramp": "A Ramp",
    "amain": "A Main",
    "bmain": "B Main",
    "along": "A Long",
    "longa": "A Long",
    "shorta": "A Short",
    "ashort": "A Short",
    "bshort": "B Short",
    "shortb": "B Short",
    "bapps": "B Apps",
    "btunnels": "B Tunnels",
}
_A_TOKENS = (
    "bombsitea",
    "asite",
    "a site",
    "palace",
    "aramp",
    "a ramp",
    "amain",
    "a main",
    "stairs",
    "jungle",
    "ticket",
    "tetris",
    "balcony",
    "pit",
    "along",
    "longa",
    "a long",
    "shorta",
    "ashort",
    "a short",
    "catwalk",
    "goose",
    "arch",
    "library",
    "graveyard",
    "quad",
    "forklift",
    "squeaky",
    "rafters",
    "hut",
    "lobby",
    "donut",
    "temple",
    "ivy",
    "bathroom",
    "toilets",
    "playground",
    "fountain",
    "bank",
    "truck",
)
_B_TOKENS = (
    "bombsiteb",
    "bsite",
    "b site",
    "bapps",
    "b apps",
    "apartments",
    "bmain",
    "b main",
    "market",
    "shop",
    "kitchen",
    "van",
    "bench",
    "shortb",
    "bshort",
    "b short",
    "btunnels",
    "tunnels",
    "banana",
    "coffin",
    "ruins",
    "church",
    "construction",
    "cave",
    "cheetah",
    "alley",
    "canal",
    "water",
    "monster",
    "toxic",
    "secret",
    "vents",
    "decon",
    "checkers",
    "sunroom",
    "popdog",
    "oil",
)
_MID_TOKENS = (
    "mid",
    "middle",
    "window",
    "snipersnest",
    "connector",
    "underpass",
    "outside",
    "yard",
    "garage",
    "highway",
    "whitebox",
    "bridge",
    "boost",
    "cat",
)


def is_spawn_place(raw: str | None) -> bool:
    if not raw:
        return False
    norm = raw.strip().lower().replace(" ", "").replace("_", "")
    return norm in {"ctspawn", "tspawn", "spawn"}


def format_place_name(raw: str | None) -> str:
    if not raw:
        return ""
    cleaned = raw.strip().replace("_", " ")
    compact = cleaned.lower().replace(" ", "")
    if compact in _PLACE_ALIASES:
        return _PLACE_ALIASES[compact]
    spaced = _CAMEL_RE.sub(" ", cleaned)
    return " ".join(spaced.split())


def nearest_callout_name(
    map_name: str | None, u: float | None, v: float | None, *, include_spawns: bool = False
) -> str | None:
    if u is None or v is None:
        return None
    meta = MAPS.get((map_name or "").lower())
    if meta is None or not meta.callouts:
        return None
    best_label: str | None = None
    best_dist = 999.0
    for label, cu, cv, kind in meta.callouts:
        if not include_spawns and kind == "spawn":
            continue
        d = math.hypot(u - cu, v - cv)
        if d < best_dist:
            best_dist = d
            best_label = label
    return best_label


def classify_macro_zone(
    map_name: str | None,
    place_name: str | None,
    u: float | None = None,
    v: float | None = None,
) -> str:
    """Группирует позицию игрока в макро-зону карты: 'A', 'Mid', 'B' или 'Other'."""
    candidates: list[str] = []
    if place_name and not is_spawn_place(place_name):
        candidates.append(place_name)
    fallback_callout = nearest_callout_name(map_name, u, v, include_spawns=False)
    if fallback_callout:
        candidates.append(fallback_callout)

    for text in candidates:
        low = text.strip().lower()
        compact = low.replace(" ", "").replace("_", "")
        if any(tok in low or tok in compact for tok in _MID_TOKENS):
            return "Mid"
        if any(tok in low or tok in compact for tok in _A_TOKENS):
            return "A"
        if any(tok in low or tok in compact for tok in _B_TOKENS):
            return "B"
    return "Other"
