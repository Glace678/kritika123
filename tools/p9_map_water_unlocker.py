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
        if struct.unpack_from('<I', data, 8)[0] != chunk_name_hash('ExportedMap'):
            raise ValueError('not a map')
        self.root, end = parse_sb4_node(data, cut)
        self.body = bytearray(data[:cut])
        self.sha = digest(data)
        if end != len(data) or self.dump() != data:
            raise ValueError('SB4 round-trip failed')

    def dump(self):
        return bytes(self.body)+self.root.dump()

    def value(self, node, field, fmt):
        at, = node.field(field).vec_a
        return struct.unpack_from('<'+fmt, self.body, at)

    def array(self, section, key):
        node = self.root.child(section).child(key)
        entries = node.field('item')
        if not entries:
            return []
        return [node.children[i] for i in entries.vec_b]

    def objects(self):
        for index, item in enumerate(self.array('ExportedMapObject', 'Objects')):
            at, = item.field('Name').vec_a
            n, = struct.unpack_from('<I', self.body, at)
            if n > 8192 or at+4+n > len(self.body):
                raise ValueError('invalid model name length')
            name = self.body[at+4:at+4+n].decode('utf-16le').rstrip('\0').lower()
            transform, = item.field('Orientation').vec_a
            if struct.unpack_from('<I', self.body, transform)[0] != chunk_name_hash('float4x4'):
                raise ValueError('non-affine transform')
            xyz = struct.unpack_from('<3f', self.body, transform+60)
            yield index, name, xyz, transform+64

    def pools(self):
        for pool in self.array('ExportedWater', 'Pools'):
            # Only a level, ordered polygon in explicit XYZ coordinates is recognized.
            if not pool.field('Positions'):
                continue
            entry = pool.child('Positions').field('item')
            if not entry or not 3 <= len(entry.vec_a) <= 1024:
                continue
            points = [struct.unpack_from('<3f', self.body, off) for off in entry.vec_a]
            y = points[0][1]
            if all(abs(p[1]-y) < 1e-4 for p in points):
                yield dict(polygon=[[p[0], p[2]] for p in points], y=y)

    def depth(self, x, z, y):
        m = self.root.child('MapFormat')
        w, h = [self.value(m, n, 'I')[0] for n in ('GridWidth', 'GridHeight')]
        dx, dz = [self.value(m, n, 'f')[0] for n in ('GridTileWidth', 'GridTileHeight')]
        at, = m.field('Grids').vec_a
        if self.value(m, 'Grids', 'I')[0] != w*h*36 or not dx > 0 or not dz > 0:
            raise ValueError('grid format mismatch')
        u, v = x/dx, z/dz
        if not (0 <= u < w-1 and 0 <= v < h-1):
            raise ValueError('out of terrain bounds')
        return y - sum(struct.unpack_from('<f', self.body, at+36*(1+i+w*j))[0]
                       * (1-abs(i-u)) * (1-abs(j-v))
                       for i in (int(u), int(u)+1) for j in (int(v), int(v)+1))


def inside(x, z, poly):
    result = False
    for a, b in zip(poly, poly[1:]+poly[:1]):
        if (a[1] > z) != (b[1] > z) and x < a[0]+(b[0]-a[0])*(z-a[1])/(b[1]-a[1]):
            result = not result
    return result


def safe_wall(name, bounds, protected, extent, depth, max_depth):
    if '/collisionbox/' not in name or any(tag in name for tag in
            ('ruler', 'warp', 'gate', 'portal', 'boss', 'building', 'house', 'border', 'arena', 'boundary')):
        return False
    x0, z0, x1, z1 = bounds
    if not (2 < x0 < x1 < extent[0]-2 and 2 < z0 < z1 < extent[1]-2):
        return False
    if any(x0 <= c and a <= x1 and z0 <= d and b <= z1 for a, b, c, d in protected):
        return False
    samples = [depth(x, z) for x in (x0, (x0+x1)*.5, x1) for z in (z0, (z0+z1)*.5, z1)]
    return all(math.isfinite(h) and 0 < h <= max_depth for h in samples)


def compile_map(name, data, evidence=None, limit=1.2):
    m = Map(data)
    items = list(m.objects())
    native = list(m.pools())
    pools = native
    changed = []
    if evidence:
        if evidence['sha256'] != m.sha or evidence['axes'] != 'world-xz-positive-grid':
            raise ValueError('evidence does not match original')
        pools = evidence.get('pools', native)
    zones = []
    for pool in pools:
        poly, y = pool['polygon'], pool['y']
        if len(poly) < 3 or not all(math.isfinite(v) for pt in poly for v in pt) or not math.isfinite(y):
            raise ValueError('invalid pool bounds')
        depth = [m.depth(x, z, y) for x, z in poly]
        zones.append(dict(map=name, polygon=poly, surfaceY=y, depth=depth, drag=0.72, limit=limit))
    if evidence and evidence.get('zones_reviewed') is True:
        for wall in evidence['walls']:
            index, obj, (x, _, z), height = items[wall['index']]
            box = wall['bounds']
            if (obj != wall['model'] or wall['role'] != 'shallow-air-wall'
                    or not (box[0] <= x <= box[2] and box[1] <= z <= box[3])):
                continue
            for zone in zones:
                def depth(u, v):
                    if not inside(u, v, zone['polygon']):
                        return math.inf
                    return m.depth(u, v, zone['surfaceY'])
                if safe_wall(obj, box, evidence['protected'], evidence['extent'], depth, limit):
                    # Quarantine only the reviewed air box; preserve all record indices.
                    struct.pack_into('<f', m.body, height, zone['surfaceY']-1024.)
                    changed.append(index)
                    break
    out = m.dump()
    Map(out)
    return out, zones, dict(map=name, before=m.sha, after=digest(out), roundtrip=True,
        objects=len(items), collision_box_models=sum('/collisionbox/' in r[1] for r in items),
        pool_entries=len(m.array('ExportedWater','Pools')), zones=len(zones), moved=changed,
        status='reviewed' if zones else 'no verified surface; protected')


def build(root, out, proof=None, limit=1.2):
    if not 0 < limit <= 1.2:
        raise ValueError('unsupported threshold')
    changes, rows, zones = {}, [], []
    for f in sorted(root.rglob('*.exportedmap')):
        path = f.relative_to(root).as_posix()
        data = f.read_bytes()
        result, nav, stats = compile_map(f.stem, data, (proof or {}).get(path), limit)
        changes[path] = (data, result)
        zones.extend(nav)
        rows.append(stats)
    stage(out, changes)
    (out/'water_zones_nav.json').write_bytes(js(dict(version=1, zones=zones)))
    (out/'map-audit.json').write_bytes(js(rows))
    return rows


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('maps', type=Path)
    p.add_argument('out', type=Path)
    p.add_argument('--evidence', type=Path)
    p.add_argument('--limit', type=float, default=1.2)
    a = p.parse_args()
    print(json.dumps(build(a.maps, a.out, json.loads(a.evidence.read_text('utf8')) if a.evidence else {}, a.limit)))
