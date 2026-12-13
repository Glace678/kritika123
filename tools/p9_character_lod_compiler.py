#!/usr/bin/env python3
"""Build owner-supplied native upper meshes as independently playable animated glTF 2.0 previews."""
import argparse,hashlib,json,shutil,struct
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation as Rot
from p9_native_clip import read,compression
from p6_skeleton_anim_engine import audit,write_glb,require
from p9_qem import QEM,directed
from p9_smooth_normal_baker import bake

def save(path,data):
    path.write_text(json.dumps(data,allow_nan=False,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')

def multiply(q,r):
    z=q[...,:3];w=q[...,3:4];a=r[...,:3];b=r[...,3:4]
    return np.concatenate([np.cross(z,a)+w*a+z*b,w*b-np.sum(z*a,axis=-1,keepdims=True)],axis=-1)

def deformation(mesh,mats):
    v,_,_,w=mesh;frames=mats.shape[0]
    # A dual quaternion carries rigid transforms only. Use the polar rotation for BOTH methods.
    m=mats[:,:,:3,:3];u,s,vh=np.linalg.svd(m);r=u@vh
    q=Rot.from_matrix(r.reshape(-1,3,3)).as_quat().reshape(frames,-1,4)
    p=mats[:,:,:3,3]
    dual=multiply(np.concatenate([p,np.zeros_like(q[:,:,:1])],axis=-1),q)*.5
    i=np.argsort(-w,axis=1,kind='stable')[:,:4]
    weight=np.take_along_axis(w,i,axis=1)[None,:,:,None]
    refs=q[:,i];sign=np.where(np.sum(refs*refs[:,:,:1],axis=3,keepdims=True)<0,-1.,1.)
    blend=(refs*weight*sign).sum(2)
    norm=np.linalg.norm(blend,axis=-1,keepdims=True)
    a=blend/norm;b=(dual[:,i]*weight*sign).sum(2)/norm
    b-=a*np.sum(a*b,axis=-1,keepdims=True)
    dq_mat=Rot.from_quat(a.reshape(-1,4)).as_matrix().reshape(frames,-1,3,3)
    dq_xyz=2*multiply(b,a*[-1,-1,-1,1])[:,:,:3]
    lbs_mat=(r[:,i]*weight[...,None]).sum(2)
    lbs_xyz=(p[:,i]*weight).sum(2)
    lbs=(lbs_mat@v[None,:,:,None])[...,0]+lbs_xyz
    dqs=(dq_mat@v[None,:,:,None])[...,0]+dq_xyz
    d=np.linalg.norm(dqs-lbs,axis=2)
    return dict(metric='Per-vertex local deformation determinant, frozen weights; not a closed body volume.',
                samples=int(d.size),lbsMinDet=float(np.min(np.linalg.det(lbs_mat))),
                dqsMinDet=float(np.min(np.linalg.det(dq_mat))),maxDistanceMm=float(1000*d.max()),
                worstFrame=int(np.max(d,axis=1).argmax()),maxRemovedScale=float(np.max(abs(s-1))))

def cage(v,weights,bones):
    candidates={}
    for index,b in enumerate(bones):
        if 'spine' not in b['name'].casefold():continue
        mask=weights[:,index]>.08
        if mask.sum()<8:continue
        a=v[mask]
        center=a.mean(0);e,basis=np.linalg.eigh(np.cov(a.T))
        # Use the torso-aligned principal axis, rather than the wider shoulder axis.
        axis=basis[:,np.argmax(abs(basis[1,:]))]
        proj=(a-center)@axis
        lo,hi=np.percentile(proj,[12,88])
        line=center+np.clip(proj,lo,hi)[:,None]*axis
        radius=float(np.percentile(np.linalg.norm(a-line,axis=1),85))
        if not .005<=radius<=.42:continue
        candidates[b['name']]=[*map(float,center+lo*axis),*map(float,center+hi*axis),radius]
    require(candidates,'no supported torso points')
    return dict(units='m',scope='PCA from supplied upper mesh only',joints=list(candidates),tubes=list(candidates.values()))

def primitive(mesh):
    v,f,uv,w=mesh
    norm,outline,stats=bake(v,f)
    palette=np.flatnonzero(w.max(0)>0);weights=w[:,palette]
    require(4<=len(palette)<=70,'native palette')
    ids=np.argsort(-weights,axis=1,kind='stable')[:,:4];values=np.take_along_axis(weights,ids,axis=1)
    err=np.max(abs(values.astype('f').sum(1)-1))
    require(err<1.e-5 and len(uv)==len(v),'attribute mismatch')
    info=dict(weightError=float(err),outline=stats)
    return dict(positions=v.tolist(),normals=norm.tolist(),indices=f.ravel().tolist(),uv=uv.tolist(),
                smooth=outline.tolist(),weights=values.tolist(),joints=ids.tolist(),palette=palette.tolist()),info

def inspect(path):
    raw=path.read_bytes();magic,v,total,n,typ=struct.unpack_from('<4s4I',raw)
    require(magic==b'glTF' and v==2 and total==len(raw) and typ==0x4e4f534a,'invalid GLB header')
    doc=json.loads(raw[20:20+n]);size,typ=struct.unpack_from('<II',raw,20+n)
    require(typ==0x004e4942 and size==len(raw)-28-n,'binary sizing')
    require(all(a['byteOffset']%4==0 and a['byteOffset']+a['byteLength']<=size for a in doc['bufferViews']),'offset')
    require(len(doc['animations'][0]['channels'])==3*len(doc['skins'][0]['joints']),'channels')
    require({'_SMOOTH_NORMAL','TEXCOORD_0'}<=set(doc['meshes'][0]['primitives'][0]['attributes']),'attributes')
    return hashlib.sha256(raw).hexdigest()

def build(folder,out):
    doc,mesh,skin,codec,report=read(folder);name=report['clip']
    out.mkdir(parents=True,exist_ok=False)
    report['deformation']=deformation(mesh,skin)
    report['codec']=compression(*codec,out/(folder.name+'.kq48'))
    save(out/'cage.json',cage(mesh[0],mesh[3],doc['bones']))
    q=QEM(mesh);report['lods']=[]
    span=np.linalg.norm(np.ptp(mesh[0],axis=0))
    for i,ratio in enumerate([1.,.5,.25,.12]):
        lod,info=q.reduce(round(len(mesh[1])*ratio))
        if i:
            d,n=directed(mesh,lod);d2,n2=directed(lod,mesh)
            info.update(sampleCount=n+n2,sampledHausdorff=max(d,d2)/span)
        p,extra=primitive(lod)
        fixed,_,_=audit(dict(doc,primitives=[p]))
        target=out/(name+'_LOD'+str(i)+'.glb')
        write_glb(fixed,target)
        info.update(sha256=inspect(target),ratio=info['triangles']/len(mesh[1]),**extra)
        report['lods'].append(info)
        if i==0:shutil.copyfile(target,out/(name+'.glb'))
        print(folder.name,i,info['triangles'],info.get('sampledHausdorff'),info['pairedUV'],flush=True)
    report.update(note='Original upper-garment geometry, no head or full body. Topology measured on UV-indexed faces. '
                       'Sampled symmetric point-to-triangle Hausdorff on vertices, all edge midpoints and centroids / AABB diagonal.')
    save(out/'rig-audit.json',report)
    return report

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('source',type=Path);ap.add_argument('out',type=Path);args=ap.parse_args()
    for role in ('M_Warrior','F_Rogue'):build(args.source/role,args.out/role)
