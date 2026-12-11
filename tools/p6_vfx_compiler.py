#!/usr/bin/env python3
"""Local cosmetic-only compiler. Input source and receipt scope are explicit; unknown effects are preserved."""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal as D, ROUND_HALF_UP
import json
from pathlib import Path, PurePosixPath
from xml.parsers.expat import ExpatError
import re
from combat_feel_overlay import XmlSource
from p6_assets import Source, digest, emit, js, key, switch

FORMATS={".particleinfo2",".effectinfo",".trailinfo",".decalinfo",".zoomblurinfo",".fx",".ascp"}
CONTROL={"aoevisualinfo.xml","damagefontinfo.xml","outlineinfo.xml"}
TRACK={"EmitterLifeTime","Spawn","Interval","Amount","LifeTime","DiffuseFactor","Alpha","RenderOrder",
       "ParticleEvents","PolygonEvents","DynamicLightEvents","LevelInterpolants","SamplingInterval"}
def select(n):
    p=PurePosixPath(n.lower())
    return p.suffix in FORMATS or p.name in CONTROL
def aliases(name):
    s=name.casefold()
    return {s,"/"+s,s.removeprefix("applemain/"),"/"+s.removeprefix("applemain/")}
def target(ref):
    v=ref.replace("\\","/").lower().strip()
    return v if PurePosixPath(v).suffix in FORMATS else ""
def num(n):
    if n is None:return None
    try:v=D(n.get("value",""))
    except ArithmeticError:return None
    return v if v.is_finite() and 0<=v<=1000000 else None
def tune(raw,name,cfg):
    d=XmlSource(raw,True);ext=PurePosixPath(name.casefold()).suffix;budget=[D(0),D(0)]
    def put(n,v,integer=False):
        if num(n) is None:return
        v=v.quantize(D("1") if integer else D(".000001"),rounding=ROUND_HALF_UP)
        if v!=num(n): d.change(n,format(v,"f").rstrip("0").rstrip(".") if not integer and v else str(int(v)))
    if ext==".particleinfo2":
        for e in d.root.iter():
            amt=e.find("Spawn/Amount");interval=e.find("Spawn/Interval");life=e.find("LifeTime")
            a,i,l=num(amt),num(interval),num(life)
            if a is None or i is None or l is None or not a or not i or not l or a!=int(a):continue
            newa=max(D(1),(a*D(str(cfg["amount"]))).quantize(D("1"),rounding=ROUND_HALF_UP))
            newi=i*D(str(cfg["interval"]));newl=l*D(str(cfg["lifetime"]))
            put(amt,newa,True);put(interval,newi);put(life,newl)
            # Occupancy proxy, not covered pixels, not a measured GPU frame time.
            budget[0]+=a*l/i;budget[1]+=newa*newl/newi
    elif ext==".trailinfo":
        for n in d.root.iter("LevelInterpolants"):
            v=num(n)
            if v is not None and v==int(v) and v>0:
                put(n,min(D(32),max(D(1),v*D(str(cfg["trail"])))),True)
    elif ext==".zoomblurinfo":
        for n in d.root.iter("Radius"):
            v=num(n)
            if v is not None:put(n,v*D(str(cfg["blur"])))
    return d.finish(),[float(i) for i in budget]
def shader(raw,name,cfg):
    # Patch only the exact approved particle sampler's source; keep CP949 comments and line endings byte-identical.
    if not cfg["linearMip"] or PurePosixPath(name.lower()).name!="particlepixelvariable.ascp":return raw
    pattern=rb"(?m)^([ \t]*MipFilter[ \t]*=[ \t]*)Point([ \t]*;[ \t]*(?:\r?$))"
    matches=list(re.finditer(pattern,raw))
    return re.sub(pattern,rb"\1Linear\2",raw,count=1) if len(matches)==1 else raw
def compile_at(src,approvals,preset,cfg):
    index={alias:name for name,_ in src.items.values() for alias in aliases(name)}
    roots=set();refs=defaultdict(set);fields=Counter();unreadable=set();shaders={}
    for name,_ in src.items.values():
        try:
            raw=src.read(name)
            if PurePosixPath(name.lower()).suffix in (".fx",".ascp"):
                shaders[name]={"sha256":digest(raw),"mip_point":len(re.findall(rb"\bMipFilter\s*=\s*Point\b",raw,re.I)),
                               "mip_linear":len(re.findall(rb"\bMipFilter\s*=\s*Linear\b",raw,re.I)),
                               # Static source tokens, not GPU slots, runtime samples, or a disassembly.
                               "texture_call_tokens":len(re.findall(rb"\btex(?:2D|CUBE|3D)(?:proj|lod|bias)?\s*\(",raw,re.I)),
                               "matrix_palettes":[int(m) for m in re.findall(rb"\bfloat4x3\s+\w+\s*\[\s*([0-9]+)\s*\]",raw)],
                               "compile_profiles":sorted({s.decode("ascii").lower() for s in re.findall(rb"\b(?:ps|vs)_[123]_[0-9]\b",raw,re.I)})}
                continue
            doc=XmlSource(raw)
            for n in doc.root.iter():
                if n.tag in TRACK:fields[n.tag]+=1
                for s in n.attrib.values():
                    r=target(s)
                    if r and r in index:refs[name].add(index[r])
                    elif r:refs[name].add("?"+r)
            # Authored timelines, global mechanics and all unapproved sources stay protected by default.
            if name not in approvals or PurePosixPath(name.lower()).name in CONTROL:roots.add(name)
        except (ValueError,UnicodeError,ArithmeticError,ExpatError):
            unreadable.add(name)
    pending=list(roots);protected=set(roots);unresolved=set()
    while pending:
        for dst in refs[pending.pop()]:
            if dst.startswith("?"):unresolved.add(dst)
            elif dst not in protected:protected.add(dst);pending.append(dst)
    # Refuse to mutate an inventory with missing safety context; consumers may always request audit only.
    can_change=all(any(PurePosixPath(n.lower()).name==k for n,_ in src.items.values()) for k in CONTROL)
    can_change=can_change and not unreadable and not unresolved and not src.meta["opaque"]
    edits={};old=new=0.0;reasons=Counter()
    for n,h in sorted(approvals.items()):
        key(n)
        if n.casefold() not in src.items:reasons["missing"]+=1;continue
        if n != src.items[n.casefold()][0]:raise ValueError("use the canonical path spelling: "+n)
        if n in protected or n.lower().count("boss") or n.lower().count("warning") or n.lower().count("telegraph"):
            reasons["protected"]+=1;continue
        raw=src.read(n)
        if digest(raw)!=h:raise ValueError("mismatching cosmetic source digest: "+n)
        if not can_change:reasons["incomplete_safety_context"]+=1;continue
        e=PurePosixPath(n.lower()).suffix
        if e in (".particleinfo2",".trailinfo",".zoomblurinfo"):out,estimate=tune(raw,n,cfg)
        elif e in (".fx",".ascp"):out,estimate=shader(raw,n,cfg),[0,0]
        else:continue
        old+=estimate[0];new+=estimate[1]
        if out!=raw:edits[n]=(raw,out)
    return edits,{"preset":preset,"inventory":src.meta,"files_seen":len(src.items),"parsed_fields":dict(fields),
                  "read_errors":sorted(unreadable),"protected_nodes":len(protected),"unresolved_refs":len(unresolved),
                  "authorization_skips":dict(reasons),"edited":len(edits),"shaders":shaders,
                  "occupancy_proxy":{"before":old,"after":new,"not_gpu_measurement":True}}
def main():
    p=argparse.ArgumentParser(description=__doc__);sp=p.add_subparsers(dest="operation",required=True)
    b=sp.add_parser("build");b.add_argument("source",type=Path);b.add_argument("out",type=Path)
    b.add_argument("--preset",choices=["ultra-clarity","esports-144hz","cinematic-impact"],required=True)
    b.add_argument("--approved-visuals",type=Path)
    for n in ("apply","rollback"):
        a=sp.add_parser(n)
        for k in ("resource","bundle","backup"):a.add_argument(k,type=Path)
    a=p.parse_args()
    if a.operation!="build":
        print(switch(a.resource,a.bundle,a.backup,a.operation=="rollback"));return
    settings=json.loads((Path(__file__).resolve().parents[1]/"config/p6-vfx-presets.json").read_text())
    src=Source(a.source,select)
    try:
        auth=json.loads(a.approved_visuals.read_text(encoding="utf8")) if a.approved_visuals else {}
        edits,result=compile_at(src,auth,a.preset,settings["presets"][a.preset]);emit(a.out,edits,result)
        print(js({k:v for k,v in result.items() if k!="shaders"}).decode())
    finally:src.close()
if __name__=="__main__":main()
