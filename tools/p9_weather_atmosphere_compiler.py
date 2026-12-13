"""Switch fog and sky using only fixed-size fields exposed by the owner's map spec."""
from pathlib import Path
import argparse
import struct
from p9_map_water_unlocker import Map
from p9_bundle import stage, js

PRESETS = {
    'sunny-crisp': ((.80,.93,1.),(.57,.77,.95), .43, 1.35, 0, .0),
    'golden-dusk': ((1.,.62,.35),(.87,.52,.30), .65, 1.25, 0, .0),
    'rainstorm-wet': ((.39,.51,.66),(.31,.42,.58), 1.48, .91, 300, .82),
    'neon-night': ((.15,.12,.39),(.14,.17,.37), 1.15, 1.10, 0, .08),
}


def transform(data, preset):
    sky, fog, density, exponent, _, _ = PRESETS[preset]
    m = Map(data)
    node = m.root.child('ExportedEnvironment')
    def write(name, fmt, *value):
        off, = node.field(name).vec_a
        locations = sorted(at for item in node.entries for at in item.vec_a if at > off)
        if not locations or off+struct.calcsize('<'+fmt) > locations[0]:
            raise ValueError('unverified field width '+name)
        struct.pack_into('<'+fmt,m.body,off,*value)
    write('SkyboxColor','3f',*sky)
    write('ColorFog','3f',*fog)
    write('FogEnable','B',1)
    write('FogDensity','f',density)
    write('FogPow','f',exponent)
    updated=m.dump()
    Map(updated)
    return updated


def build(root, out, preset):
    changes={}
    for path in root.rglob('*.exportedmap'):
        data=path.read_bytes()
        changes[path.relative_to(root).as_posix()]=(data, transform(data,preset))
    rows=stage(out,changes)
    sky,fog,density,power,rain,wet=PRESETS[preset]
    (out/'atmosphere.json').write_bytes(js(dict(preset=preset,sky=sky,fog=fog,density=density,
        power=power,rain_per_s=rain,ripple_energy=wet*.21,wetness=wet,
        wind=[.3,0,.2],snow_per_s=0,emitter='water_step_sprint' if rain else None)))
    return rows


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('root',type=Path)
    p.add_argument('out',type=Path)
    p.add_argument('preset',choices=PRESETS)
    a=p.parse_args()
    print(len(build(a.root,a.out,a.preset)))
