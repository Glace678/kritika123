#!/usr/bin/env python3
"""Deterministic, synthetic QA for compatibility/safety, not native game evidence."""
import json, os, struct, tempfile, unittest, zipfile
from pathlib import Path
from p6_assets import Source, digest, emit, switch
from p6_vfx_compiler import compile_at,select
from p6_skeleton_anim_engine import audit,native_output,write_glb
CFG=json.loads((Path(__file__).resolve().parents[1]/"config/p6-vfx-presets.json").read_bytes())["presets"]
def xml(s):return b"\xff\xfe"+('<?xml version="1.0" encoding="utf-16"?>\r\n'+s+'\r\n').encode("utf-16le")
def fixture():
    identity=[float(i in (0,5,10,15)) for i in range(16)]
    return {"version":1,"bones":[{"name":"root","parent":-1,"inverseBindMatrix":identity},
                                {"name":"joint","parent":0,"inverseBindMatrix":identity}],
            "primitives":[{"positions":[[0,0,0],[1,0,0],[0,1,0]],"normals":[[0,0,0],[0,0,1],[0,0,1]],
                          "weights":[[2,2,0,0],[1,0,0,0],[1,0,0,0]],"joints":[[0,1,0,0]]*3,
                          "indices":[0,1,2],"palette":[0,1]}],"attachmentBones":["missing"],
            "animations":[{"name":"swing","loop":True,"tracks":[{"bone":1,"path":"rotation","times":[0,1],
                          "values":[[0,0,0,1],[0,0,0,-2]]}]}]}
class P6(unittest.TestCase):
    def test_rig(self):
        raw=fixture();out,edits,report=audit(raw);self.assertEqual(report["numeric_edits"],3)
        self.assertEqual(report["missing_attachment_names"],["missing"]);self.assertEqual(audit(out)[1],{})
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);write_glb(out,root/"self.glb");b=(root/"self.glb").read_bytes()
            sig,ver,size,jsize,jtag=struct.unpack_from("<4sIIII",b)
            self.assertEqual((sig,ver,size,jtag),(b"glTF",2,len(b),0x4e4f534a))
            doc=json.loads(b[20:20+jsize]);attrs=doc["meshes"][0]["primitives"][0]["attributes"]
            self.assertEqual(set(attrs),{"POSITION","NORMAL","JOINTS_0","WEIGHTS_0"})
            self.assertEqual(doc["skins"][0]["joints"],[0,1]);self.assertEqual(len(doc["animations"]),1)
            ln,typ=struct.unpack_from("<II",b,20+jsize);self.assertEqual((ln,typ),(len(b)-28-jsize,0x004e4942))
            self.assertTrue(all(v["byteOffset"]%4==0 and v["byteOffset"]+v["byteLength"]<=ln for v in doc["bufferViews"]))
            src=root/"original";src.mkdir();raw.update(nativeMap={},sourceDigests={});blobs={}
            for name,(old,new) in edits.items():
                f="demo.anim" if name.startswith("anim") else "demo.Mesh";buf=blobs.setdefault(f,bytearray(b"owned-fixture"))
                raw["nativeMap"][name]={"file":f,"offset":len(buf)}
                buf.extend(struct.pack("<"+"f"*len(old),*old));buf.extend(b"safe")
            for f,data in blobs.items():(src/f).write_bytes(data);raw["sourceDigests"][f]=digest(data)
            native_output(src,root/"fixed",raw,edits)
            for f,data in blobs.items():
                self.assertEqual((src/f).read_bytes(),data);new=(root/"fixed"/f).read_bytes();self.assertEqual(len(data),len(new))
                self.assertTrue(new.startswith(b"owned-fixture") and new.endswith(b"safe"))
            for label,(_,new) in edits.items():
                m=raw["nativeMap"][label];b=(root/"fixed"/m["file"]).read_bytes()
                self.assertEqual(struct.unpack_from("<"+"f"*len(new),b,m["offset"]),tuple(new))
            raw["sourceDigests"]["demo.anim"]="0"*64
            with self.assertRaises(ValueError):native_output(src,root/"refused",raw,edits)
            self.assertFalse((root/"refused").exists())
    def test_bad_rig(self):
        for mut in (lambda j:j["bones"][0].update(parent=1),lambda j:j["primitives"][0].update(palette=list(range(71))),
                    lambda j:j["primitives"][0]["weights"][0].__setitem__(1,-1),lambda j:j["animations"][0]["tracks"][0].update(times=[1,1])):
            rig=fixture();mut(rig)
            with self.assertRaises(ValueError):audit(rig)
    def test_vfx(self):
        with tempfile.TemporaryDirectory() as t:
            base=Path(t);src=base/"loose";src.mkdir()
            names=["AppleMain/Effect/Particle2/"+x+".particleinfo2" for x in ("dust","ring")]
            raw=xml('<p><!-- immutable -->\r\n<Spawn><Amount value="20"/><Interval value="0.1"/></Spawn>'
                    '<LifeTime value="0.8"/><RenderOrder value="0"/><Alpha value="0.8"/></p>')
            files={n:raw for n in names}
            for n in ("AoeVisualInfo","DamageFontInfo","OutlineInfo"):
                files["Common/Database/"+n+".xml"]=xml('<root><Ref value="/Effect/Particle2/ring.particleinfo2"/></root>')
            for name,data in files.items():
                p=src/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
            with zipfile.ZipFile(base/"assets.zip","w") as z:
                for k,v in files.items():z.writestr("Resource/"+k,v)
            auth={n:digest(raw) for n in names}
            for preset,cfg in CFG.items():
                bundles=[]
                for i,location in enumerate((src,base/"assets.zip")):
                    s=Source(location,select)
                    try:changes,audit=compile_at(s,auth,preset,cfg)
                    finally:s.close()
                    self.assertEqual(set(changes),{names[0]})
                    self.assertLessEqual(audit["occupancy_proxy"]["after"],audit["occupancy_proxy"]["before"])
                    self.assertTrue(changes[names[0]][1].startswith(b"\xff\xfe"))
                    self.assertIn("<!-- immutable -->\r\n".encode("utf-16le"),changes[names[0]][1])
                    b=base/(preset+str(i));emit(b,changes,audit);emit(b,changes,audit);bundles.append(b)
                self.assertEqual((bundles[0]/"manifest.json").read_bytes(),(bundles[1]/"manifest.json").read_bytes())
                backup=base/("backup-"+preset)
                self.assertEqual(switch(src,bundles[0],backup),1);self.assertEqual(switch(src,bundles[0],backup),0)
                self.assertEqual((src/names[1]).read_bytes(),raw)
                self.assertEqual(switch(src,bundles[0],backup,True),1);self.assertEqual(switch(src,bundles[0],backup,True),0)
                self.assertEqual((src/names[0]).read_bytes(),raw)
            (src/"Common/Database/AoeVisualInfo.xml").unlink()
            s=Source(src,select)
            try:self.assertFalse(compile_at(s,auth,"esports-144hz",CFG["esports-144hz"])[0])
            finally:s.close()
    def test_bad_zip(self):
        with tempfile.TemporaryDirectory() as t:
            f=Path(t)/"bad.zip"
            with zipfile.ZipFile(f,"w") as z:z.writestr("../outside.fx","x")
            with self.assertRaises(ValueError):Source(f,select)
if __name__=="__main__":unittest.main(verbosity=2)
