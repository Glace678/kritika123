#!/usr/bin/env python3
"""Run cold twin full-coupling trials, including checks of the actual native state."""
import argparse,ctypes as c,hashlib,json,math,time
from pathlib import Path
def load():
    lib=c.CDLL(str(Path(__file__).resolve().parent/'libkritika_physics_next.so'))
    P,I,L,F=c.c_void_p,c.c_int,c.c_uint64,c.c_float
    for name,out,types in [
        ('create',P,[c.c_uint32]),('release',None,[P]),('step',I,[P]),('valid',I,[P]),('live',I,[]),
        ('metric',L,[P,I]),('snapshot',c.c_size_t,[P,P,c.c_size_t]),('cage',I,[P,P,I]),('wall',I,[F,F,F,P])]:
        f=getattr(lib,'kpu_'+name);f.restype=out;f.argtypes=types
    return lib
def run(lib,seed,n,dest,cage):
    world=lib.kpu_create(seed)
    if not world:raise RuntimeError('arena creation')
    try:
        if cage:
            data=json.loads(cage.read_text(encoding='utf-8'))['tubes']
            flat=[float(v) for q in data for v in q]
            if len(flat)!=7*len(data) or not lib.kpu_cage(world,(c.c_float*len(flat))(*flat),len(data)):
                raise ValueError('invalid PCA tubes')
        buf=c.create_string_buffer(lib.kpu_snapshot(world,None,0))
        hashes=[];times=[];cpu=[]
        def snap():
            if not lib.kpu_valid(world):raise ValueError('invalid state')
            if lib.kpu_snapshot(world,buf,len(buf))!=len(buf):raise RuntimeError('snapshot sizing')
            return buf.raw
        for tick in range(1,n+1):
            tc=time.thread_time_ns();start=time.perf_counter_ns()
            ok=lib.kpu_step(world)
            elapsed=(time.perf_counter_ns()-start)/1e6
            cpu.append((time.thread_time_ns()-tc)/1e6)
            if not ok:raise RuntimeError(('step',tick))
            times.append(elapsed)
            if dest and tick in (15,22,41,64,81,109,135,204):
                (dest/f'ultra_{tick:04d}.bin').write_bytes(snap())
            if tick%(n//100)==0:
                hashes.append(hashlib.sha256(snap()).hexdigest())
        final=hashlib.sha256(snap()).hexdigest()
        fields='spray landings contacts manifold4 gjk epa unresolved immersed warm sleepTicks awake fragments volumeMicrolitres selfPairs clothWet crestHits wetCells'.split()
        metrics={name:lib.kpu_metric(world,i+2) for i,name in enumerate(fields)}
        if metrics['fragments']!=20 or abs(metrics['volumeMicrolitres']-884736)>20:
            raise AssertionError('fracture volume')
        if not all(metrics[k]>0 for k in ('spray','contacts','manifold4','warm','gjk','epa','landings','immersed')):
            raise AssertionError('coverage')
        timing=sorted(times)
        summary={f'p{k}Ms':timing[math.ceil(n*k/100)-1] for k in (50,90,95,99)}
        summary.update(cpuP99Ms=sorted(cpu)[math.ceil(n*.99)-1],cpuMeanMs=sum(cpu)/n,meanMs=sum(times)/n,maxMs=max(times),nativeMeanMs=lib.kpu_metric(world,1)/n/1e6)
        return dict(ticks=n,finiteCheckpoints=len(hashes),sha256=hashes,final=final,snapshotBytes=len(buf),
                    counters=metrics,timing=summary,underBudget=summary['p99Ms']<2.5 and summary['meanMs']<1.2)
    finally:
        lib.kpu_release(world)
        if lib.kpu_live():raise RuntimeError('native room leak')
def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('output',type=Path);ap.add_argument('--seed',default=6326,type=int)
    ap.add_argument('--steps',default=10000,type=int);ap.add_argument('--snapshots',type=Path)
    ap.add_argument('--cage',type=Path)
    a=ap.parse_args();lib=load();pos=c.c_float()
    if a.snapshots:a.snapshots.mkdir(exist_ok=True,parents=True)
    if not 100<=a.steps<=1000000 or a.steps%100:raise ValueError('steps: 100x')
    for i in range(1000):
        d=1 if i%2 else -1;r=.01+.002*(i%81);start=-d*(.23+.36*(i%109)/109)
        if lib.kpu_wall(start,d*100,r,c.byref(pos))!=1 or d*pos.value>-.025-r+.000002:raise AssertionError(i)
    x,y=[run(lib,a.seed,a.steps,o,a.cage) for o in (a.snapshots,None)]
    equal=x['sha256']==y['sha256'] and x['final']==y['final']
    report=dict(seed=a.seed,ccd=dict(trials=1000,speed=100,thickness=.05,missed=0),twinCheckpointsEqual=equal,
                underBudget=x['underBudget'] and y['underBudget'],runs=[x,y],liveWorlds=lib.kpu_live(),
                pcaSource=a.cage.name if a.cage else None)
    a.output.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print('bit-exact',equal,x['final'],'counters',x['counters'])
    for v in (x,y):print(v['timing'])
    if not equal or not report['underBudget']:raise SystemExit(1)
if __name__=='__main__':main()
