"""FE126 data-only compiler; never infer a pool from a water texture/plant name."""

import argparse
import json
import math
from pathlib import Path
import struct
from p9_bundle import stage, digest, js
from p9_sb4 import parse_structured, parse_sb4_node, chunk_name_hash


class Map:
    def __init__(self, data):
        cut = parse_structured(data).field2
        if struct.unpack_from("<I", data, 8)[0] != chunk_name_hash("ExportedMap"):
            raise ValueError("not a map")
        self.root, end = parse_sb4_node(data, cut)
        self.body = bytearray(data[:cut])
        self.sha = digest(data)
        if end != len(data) or self.dump() != data:
            raise ValueError("SB4 round-trip failed")

    def dump(self):
        return bytes(self.body) + self.root.dump()

    def value(self, node, field, fmt):
        (at,) = node.field(field).vec_a
        return struct.unpack_from("<" + fmt, self.body, at)

    def array(self, section, key):
        node = self.root.child(section).child(key)
        entries = node.field("item")
        if not entries:
            return []
        return [node.children[i] for i in entries.vec_b]

    def objects(self):
        for index, item in enumerate(self.array("ExportedMapObject", "Objects")):
            (at,) = item.field("Name").vec_a
            (n,) = struct.unpack_from("<I", self.body, at)
            if n > 8192 or at + 4 + n > len(self.body):
                raise ValueError("invalid model name length")
            name = self.body[at + 4 : at + 4 + n].decode("utf-16le").rstrip("\0").lower()
            (transform,) = item.field("Orientation").vec_a
            if struct.unpack_from("<I", self.body, transform)[0] != chunk_name_hash("float4x4"):
                raise ValueError("non-affine transform")
            xyz = struct.unpack_from("<3f", self.body, transform + 60)
            yield index, name, xyz, transform + 64

    def terrain(self):
        m = self.root.child("MapFormat")
        w, h = [self.value(m, n, "I")[0] for n in ("GridWidth", "GridHeight")]
        dx, dz = [self.value(m, n, "f")[0] for n in ("GridTileWidth", "GridTileHeight")]
        (at,) = m.field("Grids").vec_a
        if (
            self.value(m, "Grids", "I")[0] != w * h * 36
            or not dx > 0
            or not dz > 0
            or w < 2
            or h < 2
            or at + 4 + w * h * 36 > len(self.body)
        ):
            raise ValueError("grid format mismatch")
        return w, h, dx, dz, at

    def read_pool_patch(self, tree, at, child, dx, dz):
        _, ver, flags, cols, rows, mark, pad, end = struct.unpack_from("<8I", self.body, at)
        n = (cols + 1) * (rows + 1)
        if (
            (ver, flags, mark, pad, end) != (1, 0, 0x42393C, 0, 0)
            or not 1 <= rows <= 32
            or not 1 <= cols <= 32
        ):
            raise ValueError("unsupported surface patch")
        node = tree.children[child]
        entry = next(e for e in node.entries if e.name_hash == 0xFB849F)
        offsets = node.children[entry.vec_b[0]].field("item").vec_a
        if offsets != tuple(range(at + 32, at + 32 + n * 16, 16)) or at + 32 + n * 16 > len(self.body):
            raise ValueError("unaligned or truncated patch")
        verts = [struct.unpack_from("<4f", self.body, o) for o in offsets]
        x0, y, z0, _ = verts[0]
        ix, iz = round(x0 / dx), round(z0 / dz)
        for k, (x, sy, z, alpha) in enumerate(verts):
            u, v = divmod(k, rows + 1)
            if (
                not math.isfinite(x + sy + z + alpha)
                or abs(sy - y) > 1e-4
                or abs(x - (ix + u) * dx) > 1e-3
                or abs(z - (iz + v) * dz) > 1e-3
            ):
                raise ValueError("surface is not an aligned horizontal grid")
        return cols, rows, ix, iz, y

    def pool_cells(self, width, height, dx, dz, index, ix, iz, cols, rows, y, seen, edges):
        for a in range(ix, ix + cols):
            for b in range(iz, iz + rows):
                if not (0 <= a < width - 1 and 0 <= b < height - 1):
                    self.excluded += 1
                    continue
                if (a, b) in seen:
                    continue
                seen.add((a, b))
                quad = [(a, b), (a + 1, b), (a + 1, b + 1), (a, b + 1)]
                for p, q in zip(quad, quad[1:] + quad[:1]):
                    if (q, p) in edges:
                        del edges[(q, p)]
                    else:
                        edges[(p, q)] = y
                yield dict(polygon=[[u * dx, v * dz] for u, v in quad], y=y, pool=index)

    def legacy_pool(self, pool):
        if pool.field("Positions"):
            pts = pool.child("Positions").field("item")
            if pts and 3 <= len(pts.vec_a) <= 1024:
                xyz = [struct.unpack_from("<3f", self.body, p) for p in pts.vec_a]
                if all(abs(p[1] - xyz[0][1]) < 1e-4 for p in xyz):
                    yield dict(polygon=[[x, z] for x, _, z in xyz], y=xyz[0][1])

    def pools(self):
        """Expose only planar cells aligned with the terrain (no bbox filling across islands)."""
        self.rims, self.patches, self.excluded = [], {}, 0
        width, height, dx, dz, _ = self.terrain()
        for index, pool in enumerate(self.array("ExportedWater", "Pools")):
            field = next((e for e in pool.entries if e.name_hash == 0x363890F), None)
            if not field:
                yield from self.legacy_pool(pool)
                continue
            tree = pool.children[field.vec_b[0]]
            entries = tree.field("item")
            if not entries:
                continue
            edges, seen = {}, set()
            for at, child in zip(entries.vec_a, entries.vec_b):
                cols, rows, ix, iz, y = self.read_pool_patch(tree, at, child, dx, dz)
                size = f"{cols}x{rows}"
                self.patches[size] = self.patches.get(size, 0) + 1
                yield from self.pool_cells(width, height, dx, dz, index, ix, iz, cols, rows, y, seen, edges)
            self.rims.append(
                dict(
                    pool=index,
                    edges=[
                        [a * dx, b * dz, c * dx, d * dz, y] for ((a, b), (c, d)), y in sorted(edges.items())
                    ],
                )
            )

    def depth(self, x, z, y):
        w, h, dx, dz, at = self.terrain()
        u, v = x / dx, z / dz
        if not (0 <= u <= w - 1 and 0 <= v <= h - 1):
            raise ValueError("out of terrain bounds")
        i, j = min(int(u), w - 2), min(int(v), h - 2)
        return y - sum(
            struct.unpack_from("<f", self.body, at + 36 * (1 + a + w * b))[0]
            * (1 - abs(a - u))
            * (1 - abs(b - v))
            for a in (i, i + 1)
            for b in (j, j + 1)
        )


def inside(x, z, poly):
    result = False
    for a, b in zip(poly, poly[1:] + poly[:1]):
        if (a[1] > z) != (b[1] > z) and x < a[0] + (b[0] - a[0]) * (z - a[1]) / (b[1] - a[1]):
            result = not result
    return result


def safe_wall(name, bounds, protected, extent, depth, max_depth):
    if "/collisionbox/" not in name or any(
        tag in name
        for tag in (
            "ruler",
            "warp",
            "gate",
            "portal",
            "boss",
            "building",
            "house",
            "border",
            "arena",
            "boundary",
        )
    ):
        return False
    x0, z0, x1, z1 = bounds
    if not (2 < x0 < x1 < extent[0] - 2 and 2 < z0 < z1 < extent[1] - 2):
        return False
    if any(x0 <= c and a <= x1 and z0 <= d and b <= z1 for a, b, c, d in protected):
        return False

    def cell_depth_samples():
        result = []
        for x in (x0, (x0 + x1) * 0.5, x1):
            for z in (z0, (z0 + z1) * 0.5, z1):
                result.append(depth(x, z))
        return result

    samples = cell_depth_samples()
    return all(math.isfinite(h) and 0 < h <= max_depth for h in samples)


def move_reviewed_walls(m, items, zones, evidence, limit):
    changed = []
    if evidence and evidence.get("zones_reviewed") is True:
        for wall in evidence["walls"]:
            index, obj, (x, _, z), height = items[wall["index"]]
            box = wall["bounds"]
            if (
                obj.rsplit("/", 1)[-1] != "static_collisionbox01_normal01.modelinfo"
                or obj != wall["model"]
                or wall["role"] != "shallow-air-wall"
                or not (box[0] <= x <= box[2] and box[1] <= z <= box[3])
            ):
                continue
            for zone in zones:

                def depth(u, v):
                    if not inside(u, v, zone["polygon"]):
                        return math.inf
                    return m.depth(u, v, zone["surfaceY"])

                if safe_wall(obj, box, evidence["protected"], evidence["extent"], depth, limit):
                    # Quarantine only the reviewed air box; preserve all record indices.
                    struct.pack_into("<f", m.body, height, zone["surfaceY"] - 1024.0)
                    changed.append(index)
                    break
    return changed


def prepare_water_zones(m, pools, name, limit):
    zones = []
    for pool in pools:
        poly, y = pool["polygon"], pool["y"]
        if len(poly) < 3 or not all(math.isfinite(v) for pt in poly for v in pt) or not math.isfinite(y):
            raise ValueError("invalid pool bounds")
        depth = [m.depth(x, z, y) for x, z in poly]
        if not all(math.isfinite(d) for d in depth):
            raise ValueError("nonfinite depth")
        if max(depth) <= 0 or min(depth) > limit:
            continue
        zones.append(dict(map=name, polygon=poly, surfaceY=y, depth=depth, drag=0.72, limit=limit))
    return zones


def compile_map(name, data, evidence=None, limit=1.2):
    m = Map(data)
    items = list(m.objects())
    native = list(m.pools())
    pools = native
    if evidence:
        if evidence["sha256"] != m.sha or evidence["axes"] != "world-xz-positive-grid":
            raise ValueError("evidence does not match original")
        pools = evidence.get("pools", native)
    zones = prepare_water_zones(m, pools, name, limit)
    changed = move_reviewed_walls(m, items, zones, evidence, limit)
    out = m.dump()
    Map(out)

    def collision_depths():
        result = []
        for i, t, (x, _, v), _ in items:
            if "/collisionbox/" in t:
                result.append(
                    dict(
                        index=i,
                        depth=[m.depth(x, v, z["y"]) for z in native if inside(x, v, z["polygon"])],
                    )
                )
        return result

    return (
        out,
        zones,
        dict(
            map=name,
            before=m.sha,
            after=digest(out),
            roundtrip=True,
            patches=m.patches,
            excluded_cells=m.excluded,
            perimeter=m.rims,
            collision_centres=collision_depths(),
            objects=len(items),
            collision_box_models=sum("/collisionbox/" in r[1] for r in items),
            pool_entries=len(m.array("ExportedWater", "Pools")),
            zones=len(zones),
            moved=changed,
            status="reviewed" if zones else "no verified surface; protected",
        ),
    )


def build(root, out, proof=None, limit=1.2):
    if not 0 < limit <= 1.2:
        raise ValueError("unsupported threshold")
    changes, rows, zones = {}, [], []
    for f in sorted(root.rglob("*.exportedmap")):
        path = f.relative_to(root).as_posix()
        data = f.read_bytes()
        result, nav, stats = compile_map(f.stem, data, (proof or {}).get(path), limit)
        changes[path] = (data, result)
        zones.extend(nav)
        rows.append(stats)
    catalog = root / "real_23_water_pool_maps.json"
    index = []
    if catalog.exists():
        for item in json.loads(catalog.read_text("utf-8-sig")):
            matched = next((r for r in rows if r["map"] == Path(item["path"]).stem), None)
            if matched and (
                matched["before"] != item["sha256"] or matched["pool_entries"] != item["pool_count"]
            ):
                raise ValueError("map does not match owner inventory")
            index.append(
                dict(
                    path=item["path"],
                    sha256=item["sha256"],
                    pools=item["pool_count"],
                    verified=matched is not None,
                )
            )
    stage(out, changes)
    (out / "water_zones_nav.json").write_bytes(js(dict(version=2, index=index, zones=zones)))
    (out / "map-audit.json").write_bytes(js(rows))
    return rows


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("maps", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--evidence", type=Path)
    p.add_argument("--limit", type=float, default=1.2)
    a = p.parse_args()
    for r in build(a.maps, a.out, json.loads(a.evidence.read_text("utf8")) if a.evidence else {}, a.limit):
        print(json.dumps({k: v for k, v in r.items() if k != "perimeter"}))
