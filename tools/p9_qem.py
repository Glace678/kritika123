"""Attribute-aware quadric simplification on seams: collapse all wedges of an edge as a group."""
import numpy as np
from collections import Counter
from scipy.spatial import cKDTree
from p9_smooth_normal_baker import bake
from p6_skeleton_anim_engine import require

def tris(a):
    return np.cross(a[:,1]-a[:,0],a[:,2]-a[:,0])
def orient(a):
    x=a[:,1]-a[:,0];y=a[:,2]-a[:,0]
    return x[:,0]*y[:,1]-x[:,1]*y[:,0]
def edges(f):
    return np.sort(np.concatenate([f[:,[0,1]],f[:,[1,2]],f[:,[2,0]]]),axis=1)
def topology(v,f):
    used=np.unique(f)
    boundary=Counter(map(tuple,edges(f)))
    triples=Counter(map(tuple,np.sort(f,axis=1)))
    errors=dict(overfullEdges=sum(x>2 for x in boundary.values()),
                duplicates=sum(x>1 for x in triples.values()),
                collapsed=int(sum(np.linalg.norm(tris(v[f]),axis=1)<1.e-10)))
    require(not any(errors.values()),'unsafe topology')
    return dict(vertices=len(used),triangles=len(f),boundaryEdges=sum(x==1 for x in boundary.values()),**errors)
def weight4(row):
    keep=np.argsort(-row,kind='stable')[:4]
    dest=np.zeros_like(row);dest[keep]=row[keep]/sum(row[keep]);return dest

def samples(tri):
    return np.stack([tri[:,0],tri[:,1],tri[:,2],tri.mean(1),
                     (tri[:,0]+tri[:,1])*.5,(tri[:,1]+tri[:,2])*.5,(tri[:,2]+tri[:,0])*.5],axis=1)
def nearest(points,tri):
    """Find closest triangles to each sample; compare to faces, not their centroids or vertices."""
    if len(tri)==0:return None,None
    n=tris(tri);n/=np.maximum(np.linalg.norm(n,axis=1,keepdims=True),1e-20)
    p=points[:,None,:];h=np.sum((p-tri[:,0])*n,axis=-1)
    distance=np.full(h.shape,np.inf);inside=np.ones(h.shape,bool)
    for j in range(3):
        edge=tri[:,j]-tri[:,j-1];v=p-tri[:,j-1]
        inside&=np.sum(np.cross(edge,v)*n,axis=-1)>=-1.e-12
        t=np.clip(np.sum(edge*v,axis=-1)/np.maximum(np.sum(edge**2,axis=-1),1.e-20),0,1)
        distance=np.minimum(distance,np.sum((v-t[:,:,None]*edge)**2,axis=-1))
    distance=np.where(inside,h*h,distance)
    index=np.argmin(distance,axis=1)
    return distance[np.arange(len(points)),index],index

class QEM:
    def __init__(self,mesh):
        v,f,uv,w=mesh
        self.v,self.f,self.uv,self.w=(p.copy() for p in mesh)
        pos,grp=np.unique(v,axis=0,return_inverse=True);self.groups=grp.ravel()
        self.quad=np.zeros((len(pos),4,4))
        triangles=v[f];area=tris(triangles);size=np.linalg.norm(area,axis=1)
        norm=area/size[:,None]
        plane=np.c_[norm,-(norm*triangles[:,0]).sum(1)]
        quad=plane[:,:,None]*plane[:,None,:]*np.sqrt(size[:,None,None])
        for k in range(3):np.add.at(self.quad,self.groups[f[:,k]],quad)
        # Preserve geometric boundary lines without merging separate UV charts.
        unique,count=np.unique(edges(self.groups[f]),axis=0,return_counts=True)
        for a,b in unique[count==1]:
            line=pos[b]-pos[a];unit=line/np.linalg.norm(line)
            k=np.eye(3)-np.outer(unit,unit)
            m=np.c_[np.eye(3),-pos[a]]
            edge=m.T@k@m*.32
            self.quad[a]+=edge;self.quad[b]+=edge
        self.original=v[f];self.span=np.linalg.norm(np.ptp(v,axis=0))
        self.clusters=[np.flatnonzero((self.groups[f]==i).any(1)) for i in range(len(pos))]
        self.originalSamples=samples(self.original).reshape(-1,3)
        self.anchor=np.arange(len(f)).repeat(7)
        self.denied=0;self.merges=0;self.paired=0;self.removed=0
    def candidates(self):
        f=self.f.ravel();groups=self.groups
        used=np.unique(f);multi=np.bincount(groups[used],minlength=len(self.quad))
        unique=np.zeros(len(self.quad),int)
        unique[groups[used]]=used
        v=self.v[unique];w=self.w[unique]
        sides=np.unique(edges(groups[self.f]),axis=0)
        a,b=sides.T
        # Preserve seam endpoints; if shrinking an interior vertex onto the seam, pin the seam point.
        flip=multi[a]>multi[b];a,b=np.where(flip,b,a),np.where(flip,a,b)
        p,q=v[a],v[b];direction=q-p
        matrices=self.quad[a]+self.quad[b]
        delta=np.c_[direction,np.zeros(len(a))];base=np.c_[p,np.ones(len(a))]
        coeff=np.einsum('ei,eij->ej',delta,matrices)
        t=np.clip(-np.sum(coeff*base,axis=1)/np.maximum(1e-16,np.sum(delta*coeff,axis=1)),0.,1.)
        t[multi[a]<multi[b]]=1.
        points=base+delta*t[:,None]
        cost=np.einsum('ei,eij,ej->e',points,matrices,points)
        cost+=np.sum(direction**2,axis=1)*(.00012+.0004*np.sum((w[a]-w[b])**2,axis=1))
        return [(a[i],b[i],points[i,:3],t[i]) for i in np.argsort(cost,kind='stable')]

    def attempt(self,x,y,point,t):
        # Pair all source wedges to distinct destination wedges; never stitch two UV islands.
        f=self.f;groups=self.groups;geom=groups[f]
        at=(geom==x).any(1);end=(geom==y).any(1)
        edges_here=f[at&end];common=groups[edges_here]
        if len(common)>2:return False
        source=edges_here[common==x];target=edges_here[common==y]
        partners=dict(zip(source,target))
        if len(partners)!=len(np.unique(target)):return False
        src=np.unique(f[geom==x]);dst=np.unique(f[geom==y])
        if len(src)!=len(partners) or len(src)!=1 and len(src)!=len(dst):return False
        if any(a!=partners[b] for b,a in zip(source,target)):return False
        remap=np.arange(len(self.v))
        uv=self.uv.copy();v=self.v.copy()
        v[dst]=point
        for a,b in partners.items():
            remap[a]=b
            uv[b]=(1-t)*self.uv[a]+t*self.uv[b]
            # Link condition: the only shared neighbors are the disappearing triangles' opposite vertices.
            nearA=set(f[(f==a).any(1)].ravel());nearB=set(f[(f==b).any(1)].ravel())
            overlap=nearA&nearB-{a,b}
            if len(overlap)!=sum(source==a):return False
        changed=at^end
        existing=f[changed];new=remap[existing]
        if len(new):
            before=tris(self.v[existing]);after=tris(v[new])
            den=np.linalg.norm(before,axis=1)*np.linalg.norm(after,axis=1)
            if np.min(den)<1e-17 or np.any(np.sum(before*after,axis=1)<.07*den):return False
            u=orient(self.uv[existing]);u2=orient(uv[new])
            if np.any((abs(u)>1.e-9)&(u*u2<=0)):return False
        revised=remap[f[~(at&end)]]
        # Check all touched charts; edge counts are checked globally at each output LOD.
        local=revised[np.isin(revised,dst).any(1)]
        if len(local)!=len(set(map(tuple,np.sort(local,axis=1)))):return False
        if any(n>2 for n in Counter(map(tuple,edges(local))).values()):return False
        remove=at&end;affected=at|end
        if not np.any(changed):return False
        if self.bound is not None:
            # A persistent witness assigned to each input sample. Rebind only witnesses whose supporting
            # triangle is removed or changes. No topology-only fallback when the approximation cap is hit.
            pointers=np.flatnonzero(affected[self.anchor])
            dest=np.flatnonzero(changed)
            d,indices=nearest(self.originalSamples[pointers],v[new])
            if d.size and d.max()>self.bound:return False
            backward=np.concatenate((self.clusters[x],self.clusters[y]))
            test=samples(v[new]).reshape(-1,3)
            rev,_=nearest(test,self.original[backward])
            if rev.max()>self.bound:
                over=test[rev>self.bound]
                # Expand to the full source on adjacent boundary charts, which can have different labels.
                for i in range(0,len(over),32):
                    if nearest(over[i:i+32],self.original)[0].max()>self.bound:return False
            self.clusters[y]=np.unique(backward)
            self.anchor[pointers]=dest[indices]
            self.anchor-=np.cumsum(remove)[self.anchor]
        for a,b in partners.items():self.w[b]=weight4((1-t)*self.w[a]+t*self.w[b])
        self.quad[y]+=self.quad[x]
        self.f,self.v,self.uv=revised,v,uv
        self.merges+=1;self.paired+=len(src)>1;self.removed+=len(common)
        return True

    def reduce(self,target):
        ratio=target/len(self.original)
        accuracy=.00795 if ratio>.4 else (.01995 if ratio>.2 else .055)
        self.bound=(self.span*accuracy)**2
        while len(self.f)>target:
            for x,y,p,t in self.candidates():
                if self.attempt(x,y,p,t) or self.attempt(y,x,p,1-t):break
                self.denied+=1
            else:break
        used,idx=np.unique(self.f,return_inverse=True)
        info=topology(self.v,self.f)
        info.update(targetTriangles=int(target),merges=self.merges,pairedUV=self.paired,rejections=self.denied)
        return (self.v[used],idx.reshape(-1,3),self.uv[used],self.w[used]),info

def directed(source,target):
    """Exact distance for each sample. Centroid ball exclusion keeps long skinny target triangles in play."""
    src=source[0][source[1]];dst=target[0][target[1]]
    centers=dst.mean(1);radii=np.linalg.norm(dst-centers[:,None,:],axis=2).max(1)
    samples=np.concatenate([src[:,0],src[:,1],src[:,2],src.mean(1),
                            (src[:,0]+src[:,1])*.5,(src[:,1]+src[:,2])*.5,(src[:,2]+src[:,0])*.5])
    pts=np.unique(samples,axis=0)
    normal=tris(dst);normal/=np.linalg.norm(normal,axis=1)[:,None]
    upper=cKDTree(dst.reshape(-1,3)).query(pts)[0]
    far=0.
    for off in range(0,len(pts),256):
        sub=pts[off:off+256]
        idx,j=np.where(np.linalg.norm(sub[:,None]-centers,axis=2)<=upper[off:off+256,None]+radii+1.e-9)
        a=dst[j];p=sub[idx];n=normal[j]
        height=np.sum((p-a[:,0])*n,axis=1)
        out=np.full(len(j),np.inf);inside=np.ones(len(j),bool)
        for k in range(3):
            edge=a[:,k]-a[:,k-1];d=p-a[:,k-1]
            inside&=np.sum(np.cross(edge,d)*n,axis=1)>=-1e-12
            t=np.clip(np.sum(edge*d,axis=1)/np.sum(edge**2,axis=1),0,1)
            out=np.minimum(out,np.sum((d-t[:,None]*edge)**2,axis=1))
        out=np.where(inside,height*height,out)
        nearest=np.full(len(sub),np.inf)
        np.minimum.at(nearest,idx,out)
        far=max(far,np.sqrt(np.max(nearest)))
    return float(far),len(pts)
