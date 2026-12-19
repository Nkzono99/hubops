"""Figures the slides build makes from data, so that a card names the data and not the HTML.

    [figures.mesh3d]   the surface of BEACH runs in 3D, coloured by potential or charge density;
                       several runs side by side turn together. The PDF gets a still drawn here.
    [figures.frames]   images switched by one or two sliders (a time series, a parameter sweep),
                       with play for one slider. The PDF gets one of the images.

Each returns the interactive page (one self-contained HTML, used as the figure's `interactive`)
and the still for the PDF. Only the standard library is used, like slides.py.

mesh3d keeps a snapshot of what it read (`mesh3d-<n>.json` in the card directory), so the deck
keeps showing the data of the day it was made; the build reports when the run's files have changed
since, and deleting the snapshot reads them again.
"""
from __future__ import annotations

import base64
import csv
import glob
import hashlib
import json
import math
import re
import tomllib
from pathlib import Path

from .texts import word

HERE = Path(__file__).resolve().parent
W, H = 1600, 800                       # the design size of every generated page (scaled to the figure box)
FOV = 28.0                             # degrees, vertical
HOME = {"yaw": 28.0, "pitch": 16.0}
STOPS = ["#143569", "#316bb0", "#e2e6eb", "#d36951", "#922c2c"]   # blue negative, red positive
QUANTITIES = {"potential": ("表面電位", "V", 5.0), "charge_density": ("面電荷密度", "µC/m²", 1.0)}
ARROW = "#a46430"
ARROW_AT, ARROW_LEN = 82.0, 48.0        # the arrow's tip from the centre, and its length, in the radius-100 frame
WIND = "#5b6f80"
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
               ".gif": "image/gif", ".svg": "image/svg+xml"}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _template(name: str, data: dict) -> str:
    page = (HERE / "slide_views" / name).read_text(encoding="utf-8")
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/").replace("<!--", "\\u003c!--")
    return page.replace("__DATA__", text)


# ---------------------------------------------------------------- BEACH surfaces

def _find(table, key):
    if isinstance(table, dict):
        if key in table:
            return table[key]
        for v in table.values():
            got = _find(v, key)
            if got is not None:
                return got
    elif isinstance(table, list):
        for v in table:
            got = _find(v, key)
            if got is not None:
                return got
    return None


def _drift(table):
    """The first nonzero drift velocity of a species, as a unit vector."""
    found = []

    def walk(t):
        if isinstance(t, dict):
            if "drift_velocity_m_s" in t:
                found.append(t["drift_velocity_m_s"])
            for v in t.values():
                walk(v)
        elif isinstance(t, list):
            for v in t:
                walk(v)
    walk(table)
    for d in found:
        n = math.sqrt(sum(x * x for x in d))
        if n > 0:
            return [x / n for x in d]
    return None


def read_beach(run: Path, quantity: str) -> dict:
    """One run's surface: triangles (m), mesh ids, the value per triangle, and the directions."""
    latest = run / "work" / "latest"
    tri = latest / "mesh_triangles.csv"
    with tri.open(newline="") as f:
        rows = [r for r in csv.reader(f) if r]
    col = {h.strip(): i for i, h in enumerate(rows[0])}
    need = ["elem_idx", "mesh_id"] + [f"v{k}{a}" for k in range(3) for a in "xyz"]
    missing = [c for c in need if c not in col]
    if missing:
        raise ValueError(f"{tri}: no column {', '.join(missing)}")
    elem, xyz, mesh, charge = [], [], [], []
    for r in rows[1:]:
        elem.append(int(r[col["elem_idx"]]))
        xyz.append([float(r[col[f"v{k}{a}"]]) for k in range(3) for a in "xyz"])
        mesh.append(int(float(r[col["mesh_id"]])))
        charge.append(float(r[col["charge_C"]]) if "charge_C" in col else math.nan)
    sources = [tri]
    if quantity == "potential":
        pot = latest / "mesh_potential.csv"
        sources.append(pot)
        with pot.open(newline="") as f:
            prow = [r for r in csv.reader(f) if r]
        pc = {h.strip(): i for i, h in enumerate(prow[0])}
        by = {int(r[pc["elem_idx"]]): float(r[pc["potential_V"]]) for r in prow[1:]}
        values = [by[e] for e in elem]
    elif quantity == "charge_density":
        values = []
        for p, q in zip(xyz, charge):
            u = [p[3 + k] - p[k] for k in range(3)]
            w = [p[6 + k] - p[k] for k in range(3)]
            c = [u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0]]
            values.append(q / (0.5 * math.sqrt(sum(x * x for x in c))) * 1e6)
    else:
        raise ValueError(f"quantity is one of {', '.join(QUANTITIES)}")
    cfg_path = run / "input" / "beach.toml"
    cfg = tomllib.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {}
    dom = cfg.get("domain", {})
    batch = None
    point = latest / "checkpoint_latest.txt"
    if point.is_file():
        for line in point.read_text().splitlines():
            if line.startswith("batches="):
                batch = int(line.split("=", 1)[1])
    duration = _find(cfg.get("run", {}), "duration_s")
    return {"xyz": xyz, "mesh": mesh, "values": values, "ray": _find(cfg, "ray_direction"), "wind": _drift(cfg),
            "box_min": dom.get("box_min"), "box_max": dom.get("box_max"), "periodic": dom.get("periodic_axes", []),
            "batch": batch, "days": batch * duration / 86400 if batch is not None and duration else None,
            "sources": {str(p): sha256(p) for p in sources}}


def unwrap(xyz: list[list[float]], mesh: list[int], box_min, box_max, periodic) -> list[list[float]]:
    """BEACH keeps every triangle inside the periodic cell, so an object crossing a side comes out in
    pieces. Move each object's vertices to the image nearest its circular mean along every periodic
    axis. A flat floor, and a mesh spread over the whole cell (no clear mean), stay as they are.
    Objects are assumed smaller than the cell."""
    if not box_min or not box_max:
        return xyz
    out = [list(p) for p in xyz]
    for axis, name in enumerate("xyz"):
        if name not in periodic:
            continue
        period = box_max[axis] - box_min[axis]
        if period <= 0:
            continue
        for m in set(mesh):
            rows = [i for i, mm in enumerate(mesh) if mm == m]
            zs = [out[i][3 * k + 2] for i in rows for k in range(3)]
            if max(zs) - min(zs) < 1e-6 * period:      # a flat floor across the cell: nothing to join
                continue
            sx = sy = 0.0
            for i in rows:
                for k in range(3):
                    t = 2 * math.pi * (out[i][3 * k + axis] - box_min[axis]) / period
                    sx, sy = sx + math.cos(t), sy + math.sin(t)
            n = 3 * len(rows)
            if math.hypot(sx, sy) / n < 0.2:            # spread over the whole cell (a terrain floor)
                continue
            centre = box_min[axis] + (math.atan2(sy, sx) / (2 * math.pi) % 1.0) * period   # inside the cell, as in the input
            for i in rows:
                for k in range(3):
                    v = out[i][3 * k + axis]
                    out[i][3 * k + axis] = v - round((v - centre) / period) * period
    return out


def _nice(x: float) -> float:
    if x <= 0:
        return 1.0
    e = math.floor(math.log10(x))
    return next(m * 10 ** e for m in (1, 2, 5, 10) if m * 10 ** e >= x * (1 - 1e-9))


def mesh3d_data(spec: dict, card_dir: Path, snapshot: Path, notes: list[str]) -> dict:
    """The snapshot of the runs named in the card, made now or read back."""
    runs = spec.get("runs") or []
    if isinstance(runs, str):
        runs = [runs]
    quantity = spec.get("quantity", "potential")
    want = {"runs": [str(Path(r)) for r in runs], "quantity": quantity}
    if snapshot.is_file():
        data = json.loads(snapshot.read_text(encoding="utf-8"))
        if data.get("spec") == want:
            changed = [s for s, h in data["sources"].items() if not Path(s).is_file() or sha256(Path(s)) != h]
            if changed:
                notes.append(word("slides_check.mesh_stale", snapshot=snapshot.name, files=len(changed)))
            return data
    if not runs:
        raise ValueError("mesh3d needs runs = [\"/path/to/run\", ...]")
    views, geoms, sources = [], [], {}
    for r in runs:
        got = read_beach(Path(r), quantity)
        xyz = unwrap(got["xyz"], got["mesh"], got["box_min"], got["box_max"], got["periodic"])
        key = json.dumps([xyz, got["mesh"]])
        index = next((i for i, g in enumerate(geoms) if g["key"] == key), None)
        if index is None:
            geoms.append({"key": key, "xyz": xyz, "mesh": got["mesh"]})
            index = len(geoms) - 1
        views.append({"geom": index, "values": got["values"], "ray": got["ray"], "wind": got["wind"],
                      "batch": got["batch"], "days": got["days"], "run": str(Path(r))})
        sources.update(got["sources"])
    # one frame for all views: centre and scale the first geometry to a radius of 100
    allp = [p[3 * k:3 * k + 3] for p in geoms[0]["xyz"] for k in range(3)]
    lo = [min(p[a] for p in allp) for a in range(3)]
    hi = [max(p[a] for p in allp) for a in range(3)]
    centre = [(lo[a] + hi[a]) / 2 for a in range(3)]
    radius = max(math.dist(centre, p) for p in allp) or 1.0
    scale = 100.0 / radius
    packed = []
    for g in geoms:
        index, vertices, triangles = {}, [], []
        for p in g["xyz"]:
            for k in range(3):
                q = tuple(round((p[3 * k + a] - centre[a]) * scale, 3) for a in range(3))
                if q not in index:
                    index[q] = len(vertices) // 3
                    vertices.extend(q)
                triangles.append(index[q])
        packed.append({"vertices": vertices, "triangles": triangles, "mesh": g["mesh"]})
    peak = max(abs(v) for view in views for v in view["values"])
    name, unit, linear = QUANTITIES[quantity]
    bound = float(spec.get("limit") or _nice(peak))
    linear = float(spec.get("linear") or min(linear, bound / 100))
    for view in views:
        view["values"] = [float(f"{v:.4g}") for v in view["values"]]
    data = {"spec": want, "sources": sources, "quantity": quantity, "name": name, "unit": unit,
            "scale": {"bound": bound, "linear": linear}, "geoms": packed, "views": views,
            "triangles": len(geoms[0]["mesh"])}
    snapshot.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    return data


# colour scale: matplotlib's SymLogNorm (base 10, linscale 1) over the five stops
def _norm(x: float, bound: float, linear: float) -> float:
    adj = 1 / (1 - 1 / 10)

    def t(v):
        return v * adj if abs(v) <= linear else math.copysign(linear * (adj + math.log10(abs(v) / linear)), v)
    return min(1.0, max(0.0, (t(x) - t(-bound)) / (t(bound) - t(-bound))))


def _colour(x: float, bound: float, linear: float) -> tuple[float, float, float]:
    stops = [[int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)] for h in STOPS]
    s = _norm(x, bound, linear) * (len(stops) - 1)
    i = min(len(stops) - 2, int(s))
    f = s - i
    return tuple(stops[i][k] + (stops[i + 1][k] - stops[i][k]) * f for k in range(3))


def ticks(bound: float, linear: float) -> list[float]:
    """0, the decades between the linear range and the bound, and the bound; none crowding the bound."""
    out = [0.0]
    e = math.ceil(math.log10(linear * 2)) if linear > 0 else 0
    while 10 ** e < bound:
        if _norm(10 ** e, bound, linear) < _norm(bound, bound, linear) - 0.045:
            out += [10.0 ** e, -10.0 ** e]
        e += 1
    return sorted(out + [bound, -bound])


def layout(n: int) -> list[tuple[float, float]]:
    """Left edge and width of each of n views across the page."""
    gap = 20.0
    w = (W - gap * (n - 1)) / n
    return [(i * (w + gap), w) for i in range(n)]


def _camera(dist: float):
    y, p = math.radians(HOME["yaw"]), math.radians(HOME["pitch"])
    eye = [dist * math.cos(p) * math.sin(y), -dist * math.cos(p) * math.cos(y), dist * math.sin(p)]
    z = [e / dist for e in eye]
    up = [0.0, 0.0, 1.0]
    x = [up[1] * z[2] - up[2] * z[1], up[2] * z[0] - up[0] * z[2], up[0] * z[1] - up[1] * z[0]]
    lx = math.sqrt(sum(v * v for v in x))
    x = [v / lx for v in x]
    yv = [z[1] * x[2] - z[2] * x[1], z[2] * x[0] - z[0] * x[2], z[0] * x[1] - z[1] * x[0]]
    return eye, x, yv, z


def home_distance() -> float:
    return 100.0 / math.sin(math.radians(FOV / 2))      # the radius-100 frame just fits while turning


def _arrows(view: dict) -> list[dict]:
    """Light and wind arrows: one shared arrow when they point the same way."""
    out = []
    ray, wind = view.get("ray"), view.get("wind")
    if ray:
        n = math.sqrt(sum(v * v for v in ray))
        ray = [v / n for v in ray]
    if ray and wind and sum(a * b for a, b in zip(ray, wind)) > 0.999:
        return [{"dir": ray, "label": "光・太陽風", "colour": ARROW, "side": 0.0}]
    if ray:
        out.append({"dir": ray, "label": "光", "colour": ARROW, "side": 0.0})
    if wind:
        out.append({"dir": wind, "label": "太陽風", "colour": WIND, "side": 1.0 if ray else 0.0})
    return out


def mesh3d_still(data: dict, labels: list[str], path: Path) -> None:
    """The first view of the interactive page as SVG, drawn far to near (the PDF cannot rotate)."""
    n = len(data["views"])
    dist = home_distance()
    eye, ex, ey, ez = _camera(dist)
    f = 1 / math.tan(math.radians(FOV / 2))
    bound, linear = data["scale"]["bound"], data["scale"]["linear"]
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
           f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
           '<style>text{font-family:"Noto Sans CJK JP","Noto Sans JP",sans-serif;fill:#33434f} polygon{stroke-width:0.6px;stroke-linejoin:round}</style>']
    top, vh = 50.0, 610.0
    for (left, vw), view, label in zip(layout(n), data["views"], labels):
        g = data["geoms"][view["geom"]]
        v, t = g["vertices"], g["triangles"]
        aspect = vw / vh

        def project(p):
            d = [p[a] - eye[a] for a in range(3)]
            cx, cy, cz = (sum(d[a] * e[a] for a in range(3)) for e in (ex, ey, ez))
            return left + (f / aspect * cx / -cz + 1) / 2 * vw, top + (1 - f * cy / -cz) / 2 * vh, cz
        faces = []
        for i in range(len(t) // 3):
            p = [v[3 * t[3 * i + j]:3 * t[3 * i + j] + 3] for j in range(3)]
            q = [project(x) for x in p]
            u = [p[1][a] - p[0][a] for a in range(3)]
            w = [p[2][a] - p[0][a] for a in range(3)]
            nn = [u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0]]
            ln = math.sqrt(sum(x * x for x in nn)) or 1.0
            c = [sum(x[a] for x in p) / 3 for a in range(3)]
            vv = [eye[a] - c[a] for a in range(3)]
            lv = math.sqrt(sum(x * x for x in vv)) or 1.0
            shade = 0.8 + 0.2 * abs(sum(nn[a] * vv[a] for a in range(3)) / ln / lv)
            col = "#" + "".join(f"{round(255 * min(1, x * shade)):02x}" for x in _colour(view["values"][i], bound, linear))
            faces.append((sum(x[2] for x in q) / 3, q, col))
        faces.sort(key=lambda r: r[0])
        for _, q, col in faces:
            pts = " ".join(f"{x:.1f},{y:.1f}" for x, y, _ in q)
            out.append(f'<polygon points="{pts}" fill="{col}" stroke="{col}"/>')   # the stroke hides the seams
        for a in _arrows(view):
            d = a["dir"]
            tip = [-d[k] * ARROW_AT for k in range(3)]
            side = [d[1], -d[0], 0.0]
            tip = [tip[k] + a["side"] * 30 * side[k] for k in range(3)]
            tail = [tip[k] - d[k] * ARROW_LEN for k in range(3)]
            (x0, y0, _), (x1, y1, _) = project(tail), project(tip)
            ang = math.atan2(y1 - y0, x1 - x0)
            hx, hy = x1 - 16 * math.cos(ang), y1 - 16 * math.sin(ang)
            out.append(f'<line x1="{x0:.1f}" y1="{y0:.1f}" x2="{hx:.1f}" y2="{hy:.1f}" stroke="{a["colour"]}" stroke-width="7" stroke-linecap="round"/>')
            wing = [(hx + 9 * math.sin(ang), hy - 9 * math.cos(ang)), (hx - 9 * math.sin(ang), hy + 9 * math.cos(ang))]
            out.append(f'<polygon points="{x1:.1f},{y1:.1f} {wing[0][0]:.1f},{wing[0][1]:.1f} {wing[1][0]:.1f},{wing[1][1]:.1f}" fill="{a["colour"]}"/>')
            if y0 - 12 >= top + 22:                       # above the tail, or beside it near the top edge
                out.append(f'<text x="{x0:.1f}" y="{y0 - 12:.1f}" font-size="19" text-anchor="middle" style="fill:{a["colour"]}">{a["label"]}</text>')
            else:
                out.append(f'<text x="{x0 - 10:.1f}" y="{y0 + 6:.1f}" font-size="19" text-anchor="end" style="fill:{a["colour"]}">{a["label"]}</text>')
        out.append(f'<text x="{left + vw / 2:.1f}" y="34" font-size="28" font-weight="600" text-anchor="middle">{_esc(label)}</text>')
    x0, x1, y0, bh = 330.0, 1270.0, 690.0, 22.0
    for i in range(240):
        u0 = i / 240
        tval = _inverse(u0 + 0.5 / 240, bound, linear)
        col = "#" + "".join(f"{round(255 * x):02x}" for x in _colour(tval, bound, linear))
        out.append(f'<rect x="{x0 + (x1 - x0) * u0:.2f}" y="{y0}" width="{(x1 - x0) / 240 + 0.4:.2f}" height="{bh}" fill="{col}"/>')
    out.append(f'<rect x="{x0}" y="{y0}" width="{x1 - x0}" height="{bh}" fill="none" stroke="#86939b"/>')
    for tv in ticks(bound, linear):
        px = x0 + _norm(tv, bound, linear) * (x1 - x0)
        out.append(f'<line x1="{px:.1f}" y1="{y0 + bh}" x2="{px:.1f}" y2="{y0 + bh + 5}" stroke="#33434f"/>')
        out.append(f'<text x="{px:.1f}" y="{y0 + bh + 24}" font-size="15" text-anchor="middle">{_tick(tv)}</text>')
    out.append(f'<text x="{(x0 + x1) / 2}" y="{y0 + bh + 48}" font-size="17" text-anchor="middle">{_esc(_bar_label(data, n))}</text>')
    out.append("</svg>")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def _inverse(u: float, bound: float, linear: float) -> float:
    lo, hi = -bound, bound
    for _ in range(60):
        mid = (lo + hi) / 2
        if _norm(mid, bound, linear) < u:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def _tick(v: float) -> str:
    s = f"{v:g}"
    return s.replace("-", "−")


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _bar_label(data: dict, n: int) -> str:
    return word("slides.colour_bar", name=data["name"], unit=data["unit"], linear=_tick(data["scale"]["linear"]),
                shared=word("slides.colour_bar_shared") if n > 1 else "")


def mesh3d_page(data: dict, labels: list[str], note: str) -> str:
    return _template("mesh3d.html", {
        "geoms": data["geoms"], "views": [{**v, "label": lab, "arrows": _arrows(v)} for v, lab in zip(data["views"], labels)],
        "scale": data["scale"], "ticks": ticks(data["scale"]["bound"], data["scale"]["linear"]), "stops": STOPS,
        "bar": _bar_label(data, len(data["views"])), "note": note, "fov": FOV, "home": {**HOME, "dist": home_distance()},
        "arrow": [ARROW_AT, ARROW_LEN],
        "layout": layout(len(data["views"]))})


# ---------------------------------------------------------------- frames

def _natural(s: str):
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", s)]


def frames_page(spec: dict, card_dir: Path, notes: list[str]) -> tuple[str, Path]:
    """The player page and the image for the PDF."""
    params, frames = [], []
    if spec.get("index"):
        index = card_dir / spec["index"]
        with index.open(encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(line for line in f if not line.startswith("#")))
        if not rows or "file" not in rows[0]:
            raise ValueError(f"{index}: needs a column 'file' and one or two parameter columns")
        names = [k for k in rows[0] if k != "file"][:2]
        if not names:
            raise ValueError(f"{index}: no parameter column")
        for name in names:
            seen = list(dict.fromkeys(r[name].strip() for r in rows))
            try:
                seen.sort(key=float)
            except ValueError:
                pass
            params.append({"name": name, "values": seen})
        for r in rows:
            frames.append((card_dir / r["file"].strip(), [params[i]["values"].index(r[n].strip()) for i, n in enumerate(names)]))
    else:
        files = spec.get("files")
        if isinstance(files, str):
            paths = sorted((Path(p) for p in glob.glob(str(card_dir / files))), key=lambda p: _natural(p.name))
        else:
            paths = [card_dir / p for p in files or []]
        labels = spec.get("labels") or [p.stem for p in paths]
        if len(labels) != len(paths):
            raise ValueError(f"{len(labels)} labels for {len(paths)} frames")
        params.append({"name": spec.get("name", word("slides.frame_param")), "values": [str(x) for x in labels]})
        frames = [(p, [i]) for i, p in enumerate(paths)]
    if not frames:
        raise ValueError("frames: no images (files = \"frames/*.png\" or index = \"frames.csv\")")
    out, total = [], 0
    for path, keys in frames:
        if path.suffix.lower() not in IMAGE_TYPES:
            raise ValueError(f"frames: {path.name} is not an image ({', '.join(IMAGE_TYPES)})")
        if not path.is_file():
            raise ValueError(f"frames: {path} is missing")
        raw = path.read_bytes()
        total += len(raw)
        out.append({"src": f"data:{IMAGE_TYPES[path.suffix.lower()]};base64," + base64.b64encode(raw).decode("ascii"), "keys": keys})
    if total > 30e6:
        notes.append(word("slides_check.frames_size", mb=f"{total / 1e6:.0f}"))
    still = card_dir / spec["still"] if spec.get("still") else frames[0][0]
    start = [0] * len(params)
    if spec.get("still"):
        hit = next((k for p, k in frames if p.resolve() == still.resolve()), None)
        start = hit or start
    page = _template("frames.html", {"params": params, "frames": out, "fps": float(spec.get("fps", 4)),
                                     "loop": bool(spec.get("loop", True)), "start": start})
    return page, still
