#!/usr/bin/env python3
"""Render actual P9 R2 QA outputs with Blender 4.3 Cycles, CPU-only, no HDRIs or outside assets."""
from pathlib import Path
import bpy as b
import json,sys,math,struct,hashlib
from mathutils import Vector,Quaternion
import numpy as np
argv=sys.argv[sys.argv.index('--')+1:]
root=Path(argv[0]).resolve();out=Path(argv[1]).resolve();out.mkdir(parents=True,exist_ok=True)
job=argv[2]
pi=math.pi
def init(width,height,samples=8):
    b.ops.wm.read_factory_settings(use_empty=True)
    s=b.context.scene;s.render.engine='CYCLES'
    s.cycles.device='CPU';s.cycles.samples=samples;s.cycles.max_bounces=3
    s.cycles.sample_clamp_indirect=3.0;s.cycles.use_denoising=False;s.cycles.use_adaptive_sampling=False;s.cycles.seed=613
    s.render.resolution_x=width;s.render.resolution_y=height;s.render.resolution_percentage=100
    s.render.image_settings.file_format='PNG';s.render.image_settings.color_mode='RGB'
    s.world=b.data.worlds.new('Slate');s.world.color=(.022,.034,.055);s.view_settings.view_transform='AgX'
    s.view_settings.look='AgX - Medium High Contrast'
def colour(name,rgb,rough=.32,metal=0,emit=0):
    t=b.data.materials.new(name);t.use_nodes=True;t.diffuse_color=(*rgb,1)
    bs=t.node_tree.nodes['Principled BSDF'].inputs
    for k,v in [('Base Color',(*rgb,1)),('Metallic',metal),('Roughness',rough),('Emission Color',(*rgb,1)),('Emission Strength',emit)]:
        bs[k].default_value=v
    return t
def mesh(name,v,f,t,smooth=False):
    data=b.data.meshes.new(name);data.from_pydata(v,[],f);data.update();data.materials.append(t)
    obj=b.data.objects.new(name,data);b.context.collection.objects.link(obj)
    if smooth:data.polygons.foreach_set('use_smooth',np.ones(len(f),dtype=bool))
    return obj
def ball(p,r,mat):
    b.ops.mesh.primitive_uv_sphere_add(segments=32,ring_count=18,location=p)
    ob=b.context.object;ob.scale=r;ob.data.materials.append(mat)
    for f in ob.data.polygons:f.use_smooth=True
    return ob
def line(pts,m,r=.008):
    c=b.data.curves.new('filament','CURVE');c.dimensions='3D';c.bevel_depth=r;c.bevel_resolution=1
    path=c.splines.new('POLY');path.points.add(len(pts)-1)
    for pt,p in zip(path.points,pts):pt.co=(*p,1)
    ob=b.data.objects.new('filament',c);b.context.collection.objects.link(ob);c.materials.append(m)
    return ob
def face(o,at=(0,0,0)):
    o.rotation_euler=(Vector(at)-o.location).to_track_quat('-Z','Y').to_euler()
def label(p,txt,m,size=.075,rotation=(pi/2,0,0),anchor='CENTER'):
    data=b.data.curves.new('specimen','FONT');data.body=txt;data.size=size;data.space_character=1.14
    data.align_x=anchor;data.align_y='CENTER'
    ob=b.data.objects.new('legend',data);b.context.collection.objects.link(ob)
    ob.location=p;ob.rotation_euler=rotation;ob.data.materials.append(m);return ob
def lights(scale):
    for pos,t,pow,size in [((-.65,-.7,1),(.79,.93,1),450,1.3),((.56,.57,.57),(.14,.69,1),640,.6),
                           ((.92,-.23,.07),(1,.47,.26),350,.9)]:
        b.ops.object.light_add(type='AREA',location=[x*scale for x in pos])
        o=b.context.object;o.data.shape='DISK';o.data.size=size*scale;o.data.color=t
        o.data.energy=pow*(scale/3)**2;face(o,(0,0,.6))
def camera(pos,target,ortho):
    b.ops.object.camera_add(location=pos);c=b.context.object;b.context.scene.camera=c;face(c,target)
    c.data.type='ORTHO';c.data.ortho_scale=ortho
def save(name,info):
    s=b.context.scene;p=out/(name+'.png')
    s.render.filepath=str(p);b.ops.render.render(write_still=True)
    info.update(engine=s.render.engine,device=s.cycles.device,samples=s.cycles.samples,blender=b.app.version_string,
                width=s.render.resolution_x,height=s.render.resolution_y,sha256=hashlib.sha256(p.read_bytes()).hexdigest())
    (out/(name+'.json')).write_text(json.dumps(info,indent=2)+'\n')
def diamonds(v,r,m):
    v=np.asarray(v)
    if not len(v):return
    unit=np.array([[1,0,0],[0,1,0],[-1,0,0],[0,-1,0],[0,0,1.25],[0,0,-1.25]])
    faces=np.array([[j,(j+1)%4,4] for j in range(4)]+[[(j+1)%4,j,5] for j in range(4)])
    points=(v[:,None,:]+unit[None,:,:]*np.asarray(r).reshape(-1,1,1)).reshape(-1,3)
    links=(faces[None,:,:]+(np.arange(len(v))*6)[:,None,None]).reshape(-1,3)
    mesh('Droplets',points.tolist(),links.tolist(),m)
def water(frame):
    if job=='hydro-film':init(1152,648,5)
    else:init(960,540,36)
    path=root/f'ultra_{frame:04d}.bin';raw=path.read_bytes();assert struct.unpack_from('<I',raw)[0]==frame
    a=np.frombuffer(raw,'<f4',offset=8);S=256**2
    surf=a[:4*S].reshape(4,256,256)
    rain=a[4*S:4*S+24000].reshape(3,-1).T
    i=4*S+48000
    p=a[i:i+3072].reshape(-1,3);i+=6144
    hair=a[i:i+1296].reshape(48,9,3);i+=2592
    B=1020;centers=a[i:i+3*B].reshape(3,-1).T;i+=9*B
    rot=a[i:i+4*B].reshape(-1,4)
    byte=8+4*(i+4*B)+4*12*52+5*B+16384*40
    bronze=colour('Ochre',(.84,.27,.055),.26,.68,.05);silver=colour('Pewter',(.21,.43,.6),.22,.86)
    gold=colour('Edge',(1,.5,.06),.3,.52,.28);jade=colour('Jade',(.02,.45,.39),.24,.6)
    blue=colour('Wave',(.023,.19,.245),.27,.61)
    glint=colour('Glint',(.35,.85,1),.26,.32,.52)
    froth=colour('Foam',(.63,.9,.96),.31,.42,.15)
    silk=colour('Plum',(.42,.023,.103),.27,.35)
    graphite=colour('Charcoal',(.028,.034,.073),.29,.68)
    ox,oy=.77,.12
    def local(v):return (v[0]-6.4+ox,v[2]-6.4+oy,v[1])
    y,x=np.mgrid[:256,:256]
    pts=np.stack([(x-128)*.05+ox,(y-128)*.05+oy,2.5*surf[0]],axis=-1)
    indices=np.arange(S).reshape(256,256)[:-1,:-1].reshape(-1)
    faces=indices[:,None]+[0,1,257,256]
    obj=mesh('SWE 256 x 256',pts.reshape(-1,3).tolist(),faces.tolist(),blue,True)
    obj.data.materials.append(froth)
    obj.data.polygons.foreach_set('material_index',(surf[3].ravel()[indices]>.063).astype('i'))
    # Separate display pedestals; the solver's positions are not overwritten.
    vertices=[(x-1.03,z-.16,y) for x,y,z in p]
    clothfaces=[(i,j,j-32,i-32) for i in range(32,1024) for j in [i//32*32+(i+1)%32]]
    mesh('XPBD',vertices,clothfaces,silk,True)
    for j in (0,1,29,31):line(vertices[32*j:32*j+32]+[vertices[32*j]],gold,.007)
    for j in range(0,32,4):line(vertices[j::32],gold,.0023)
    for j,chain in enumerate(hair):line([(x-1.03,z-.16,y) for x,y,z in chain],gold if j%6==0 else graphite,.012)
    ball((-1.03,-.16,1.36),(.23,.16,.30),graphite);ball((-1.03,-.16,1.76),(.168,.163,.218),silver)
    for x in (-1.29,-.77):ball((x,-.16,1.46),(.085,.08,.10),bronze)
    for x in (-1.16,-.9):ball((x,-.16,.52),(.10,.093,.53),graphite)
    if frame<19:
        b.ops.mesh.primitive_cube_add(size=.96,location=(ox,oy,1.65));b.context.object.data.materials.append(bronze)
    else:
        for k in range(20):
            at=byte+k*(64*12+384+4+4+4+12+4)
            count,tris=struct.unpack_from('<ii',raw,at+64*12+384)
            assert 4<=count<=64 and 4<=tris<=128,(k,count,tris)
            coords=np.frombuffer(raw,'<f4',count*3,at).reshape(-1,3)
            faces=np.frombuffer(raw,'u1',tris*3,at+768).reshape(-1,3)[:,::-1].tolist()
            q=Quaternion(rot[k+1000]);c=Vector(centers[1000+k])
            body=mesh('Shard', [local(c+q@Vector(v)) for v in coords],faces,[silver,bronze,jade,gold][k%4])
            edge=body.modifiers.new('Beveled facets','BEVEL');edge.width=.007;edge.segments=1
    drops=[local(v) for v in rain if abs(v[0]-6.4)<2.6 and abs(v[2]-6.4)<2.1 and v[1]<2.3]
    diamonds(drops,.0085,glint)
    lights(4);camera((2.7,-7.7,4.36),(.0,.0,.95),5.14)
    if job=='hydro-film':
        cam=b.context.scene.camera
        cam.location.x=2.50-3.45*((frame-1)/120);face(cam,(0,.0,.95))
        cam.data.ortho_scale=4.72+.37*math.cos((frame-1)/119*pi)
    save(f'hydro_{frame:04d}',dict(frame=frame,source=hashlib.sha256(raw).hexdigest(),drawnDrops=len(drops),
        waveHeightScale=2.5,clothOffset=[-1.03,-.16],waterOffset=[ox,oy],note='Rigid clutter hidden to reveal fracture.'))

if job=='physics':
    for n in (22,15,41,64,81,109):water(n)
def native_lod():
    import mathutils
    init(2560,1440,12)
    scene=b.context.scene
    cyan=colour('Archive',(.25,.83,.96),emit=1.5);paper=colour('Ivory',(.82,.91,.99),emit=1.4)
    caption=colour('Slate',(.26,.48,.57),emit=1.1);ink=colour('Ink',(.004,.009,.016),.91)
    frame=colour('Grid',(.09,.22,.3),emit=.65)
    label((-3.2,-1,1.60),'KINETICS    /    NATIVE   CHARACTER    STUDIES',cyan,.135,anchor='LEFT')
    label((3.2,-1,1.60),'FE126     +     GLTF  2.0    /    UPPER   MESHES',caption,.068,anchor='RIGHT')
    info={}
    for row,key in enumerate(('M_Warrior','F_Rogue')):
        d=root/key;meta=json.loads((d/'rig-audit.json').read_text())
        xy=np.array([.65,-.82]);y=xy[row]
        name=meta['clip']
        label((-3.19,-1,y+.56),name.upper().replace('_','   /   '),paper,.105,anchor='LEFT')
        label((3.17,-1,y+.56),str(meta['bones'])+'  JOINTS     '+str(meta['frames'])+'  FRAMES     /     SEEDED  UV  SEAMS',caption,.064,anchor='RIGHT')
        line([(-3.19,-.8,y+.43),(3.2,-.8,y+.43)],frame,.002)
        mat=colour('Velvet '+str(row),[(.08,.29,.38),(.51,.145,.117)][row],.29,.35)
        wire=colour('Wire '+str(row),[(.3,.86,.95),(1,.53,.19)][row],.22,.26,.3)
        for i in range(4):
            path=d/(name+'_LOD'+str(i)+'.glb')
            # Independently exercise Blender's real glTF armature/animation path and sample two poses.
            before=set(b.data.objects)
            b.ops.import_scene.gltf(filepath=str(path),import_shading='NORMALS')
            created=set(b.data.objects)-before
            body=next(ob for ob in created if ob.type=='MESH' and any(m.type=='ARMATURE' for m in ob.modifiers))
            arm=next(ob for ob in created if ob.type=='ARMATURE')
            assert len(arm.data.bones)>=meta['bones']
            def pose(t):
                scene.frame_set(t)
                obj=body.evaluated_get(b.context.evaluated_depsgraph_get())
                return np.array([tuple(obj.matrix_world@k.co) for k in obj.data.vertices])
            pa=pose(0);pb=pose(6)
            displacement=float(np.linalg.norm(pb-pa,axis=1).max())
            assert np.isfinite(pa).all() and np.isfinite(pb).all() and displacement>1e-4
            info[path.name]=dict(bones=len(arm.data.bones),motionM=displacement,sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            for ob in created:b.data.objects.remove(ob,do_unlink=True)
            # Use bind coordinates for the grid, so every LOD and shell is directly comparable.
            raw=path.read_bytes();count=struct.unpack_from('<I',raw,12)[0]
            data=json.loads(raw[20:20+count]);start=count+28
            p=data['meshes'][0]['primitives'][0]
            def read(k,width=3,code='<f4'):
                acc=data['accessors'][k];offset=data['bufferViews'][acc['bufferView']]['byteOffset']
                return np.frombuffer(raw,code,acc['count']*width,start+offset).reshape(-1,width)
            verts=read(p['attributes']['POSITION'])
            normals=read(p['attributes']['_SMOOTH_NORMAL'])
            faces=read(p['indices'],1,'<u4').reshape(-1,3)
            x=-2.40+1.60*i
            origin=(verts.max(0)+verts.min(0))*.5
            def transform(points):
                a=(points-origin)*[1.24,1.63][row]
                return np.c_[x+a[:,0],-a[:,2],y-.08+a[:,1]]
            obj=mesh('LOD '+str(i),transform(verts).tolist(),faces.tolist(),mat,True)
            # Inverted hull with back-face culling by a geometry node and transparent shader.
            if not ink.get('ready'):
                node=ink.node_tree.nodes;links=ink.node_tree.links
                mix=node.new('ShaderNodeMixShader');clear=node.new('ShaderNodeBsdfTransparent')
                geo=node.new('ShaderNodeNewGeometry')
                links.new(geo.outputs['Backfacing'],mix.inputs[0]);links.new(clear.outputs[0],mix.inputs[1])
                links.new(node['Principled BSDF'].outputs[0],mix.inputs[2]);links.new(mix.outputs[0],node['Material Output'].inputs[0])
                ink['ready']=True
            shell=mesh('Baked shell',transform(verts+.006*normals).tolist(),faces.tolist(),ink)
            shell.visible_shadow=False
            edge=mesh('Triangulation',transform(verts+.0014*normals).tolist(),faces.tolist(),wire)
            w=edge.modifiers.new('Triangle wire','WIREFRAME');w.thickness=.0017;w.use_even_offset=False
            label((x,-.75,y-.62),f'LOD {i}    /    {len(faces)} TRI',paper,.084)
    lights(5);camera((0,-8,0),(0,0,0),6.77)
    save('p9_r2_native_characters_lod_showcase',info)

if job=='rig':native_lod()

def sdf():
    init(2304,1440,24);info=json.loads((root/'sdf.json').read_text())
    rim=colour('Rim',(.22,.75,.76),emit=1.3)
    text=colour('Pearl',(.9,.96,.99),emit=1.2)
    dark=colour('Marine',(.011,.035,.09),.41,.12)
    ink=colour('Liner',(.006,.004,.012),.3,0)
    ivory=colour('White',(.92,.91,.86),emit=.4)
    mint=colour('Iris',(.028,.51,.49),.23,.35,.3)
    label((-2.75,-.75,1.70),'SDF    /    360°   LIGHTING   STUDY',rim,.129,anchor='LEFT')
    label((2.75,-.75,1.70),'PROCEDURAL   HEAD     /     12   DIRECTIONS',text,.068,anchor='RIGHT')
    for i,item in enumerate(info['maps']['512']):
        x,z=(i%4-1.5)*1.43,1.12-1.075*(i//4)
        k=item['degrees']
        if not (root/item['path']).is_file():raise ValueError('mask')
        tex=b.data.images.load(str(root/item['path']));tex.colorspace_settings.name='Non-Color'
        skin=colour('Band '+str(k),(.99,.61,.48))
        nds=skin.node_tree.nodes;con=skin.node_tree.links
        img=nds.new('ShaderNodeTexImage');img.image=tex
        ramp=nds.new('ShaderNodeValToRGB')
        ramp.color_ramp.elements[0].position=.47;ramp.color_ramp.elements[1].position=.53
        ramp.color_ramp.elements[0].color=(.40,.087,.125,1);ramp.color_ramp.elements[1].color=(1,.67,.39,1)
        con.new(img.outputs['Color'],ramp.inputs['Fac'])
        glow=nds.new('ShaderNodeEmission')
        con.new(ramp.outputs['Color'],glow.inputs['Color']);con.new(glow.outputs[0],nds['Material Output'].inputs[0])
        # UV-mapped front shell; projection and vertical convention match the generated EDT texture.
        u,v=np.meshgrid(np.arange(121)/120*2*pi,np.arange(59)/58*.995)
        xx=np.sin(u)*v*.83*(1-.13*np.maximum(0,np.cos(u)*v))
        zz=-np.cos(u)*.96*v
        yy=-.245*np.sqrt(1-v*v)-.035*np.exp(-((xx/.08)**2+((zz+.19)/.18)**2))
        vertex=np.column_stack([x+.394*xx.ravel(),yy.ravel(),z+.394*zz.ravel()])
        j=np.arange(xx.size).reshape(xx.shape)[:-1,:-1].ravel()
        shell=mesh('Face',vertex.tolist(),(j[:,None]+[0,1,122,121]).tolist(),skin,True)
        layer=shell.data.uv_layers.new(name='Projection')
        l=np.empty(len(shell.data.loops),dtype='i');shell.data.loops.foreach_get('vertex_index',l)
        uv=(np.c_[xx.ravel()[l],zz.ravel()[l]]*.5+.5).astype('f')
        layer.data.foreach_set('uv',uv.ravel())
        ball((x,.022,z+.024),(.36,.105,.394),dark)
        ball((x,-.13,z+.296),(.282,.083,.104),dark)
        for side in (-1,1):
            a=x+.135*side
            ball((a,-.231,z-.02),(.066,.015,.079),ivory)
            ball((a,-.246,z-.022),(.044,.012,.065),mint)
            ball((a,-.258,z-.014),(.028,.009,.043),ink)
            ball((a-.014,-.266,z+.011),(.012,.005,.015),text)
            line([(a+side*(t-.5)*.16,-.258,z+.042+.021*math.sin(t*pi)+t*.016) for t in np.linspace(0,1,18)],ink,.009)
            line([(a+side*(t-.5)*.135,-.228,z+.108+math.sin(t*pi)*.02) for t in np.linspace(0,1,18)],ink,.005)
            ball((x+side*.320,-.115,z+.072),(.048,.11,.25),dark)
            line([(x+side*.325,-.167,z+.16),(x+side*.361,-.167,z-.04),(x+side*.303,-.167,z-.17)],rim,.005)
        line([(x+(t-.5)*.115,-.235,z-.152-.018*math.sin(pi*t)) for t in np.linspace(0,1,20)],ink,.004)
        for j in range(9):
            dx=(j-4)*.061;lenZ=.084+.009*(j%3)
            ball((x+dx,-.194,z+.258-.07*abs(j-4)/4),(.058,.055,lenZ),dark)
        label((x,-.45,z-.505),('%03d°'%k),text,.083)
        theta=math.radians(k)
        line([(x+.44*math.sin(a),.05,z+.44*math.cos(a)) for a in np.linspace(theta-.28,theta+.28,18)],rim,.011)
    lights(5);camera((0,-8,0),(0,0,0),5.85)
    save('p9_r2_anime_face_sdf_360',dict(source='Original demonstration geometry',views=info['maps']['512']))
if job=='face':sdf()


def effects():
    init(2560,1440,20)
    a=np.load(root/'display.npz')
    report=json.loads((root/'vfx.json').read_text())
    bg=colour('Basalt',(.012,.018,.035),.39,.32)
    ink=colour('Ivory',(.77,.89,1),.46,.0,1.24)
    dim=colour('Grey',(.19,.39,.51),.51,.1,1.03)
    mesh('Night', [(-6,.9,-4),(6,.9,-4),(6,.9,4),(-6,.9,4)],[(0,1,2,3)],bg)
    label((-4.51,-1.31,2.16),'04   /   ELEMENTAL STUDIES',ink,.247,anchor='LEFT')
    label((4.5,-1.31,2.12),'CURL FIELD     /     144 Hz',dim,.128,anchor='RIGHT')
    line([(-4.52,-1.28,1.87),(4.52,-1.28,1.87)],dim,.004)
    for part,(title,sub,rgb,bright) in enumerate([
        ('WATER','BALLISTICS',(.02,.31,.84),(.10,.82,1)),
        ('ICE','CRYSTAL',(.04,.59,.62),(.48,1,.90)),
        ('STORM','FRACTAL',(.33,.06,.86),(.83,.57,1)),
        ('FIRE','UPDRAFT',(.97,.09,.012),(1,.59,.06))]):
        x=(part-1.5)*2.30
        gold=colour(title+' aura',rgb,.30,.67,.76)
        white=colour(title+' filament',bright,.18,.24,3.25)
        dark=colour(title+' base',tuple(c*.23 for c in rgb),.19,.8,.07)
        select=a['kinds']==part
        p=a['positions'][select].copy()
        age=a['age'][select]
        p[:,0]+=x
        p[:,2]+=.17
        valid=(abs(p[:,0]-x)<1.05)&(p[:,2]>-.94)
        pulse=.54+.46*np.cos((np.arange(len(p))%91)*.71)
        size=(.004+.009*pulse)*(1-age*.8)
        ring=(np.arange(len(p))%4==1)
        diamonds(p[valid&ring],size[valid&ring],white)
        diamonds(p[valid&~ring],size[valid&~ring],gold)
        if part==1:
            rng=np.random.default_rng(306)
            for _ in range(17):
                origin=Vector((x+rng.uniform(-.56,.56),rng.uniform(-.15,.3),-.91))
                top=origin+Vector((rng.uniform(-.33,.33),0,rng.uniform(.33,1.95)))
                b.ops.mesh.primitive_cone_add(vertices=5,radius1=rng.uniform(.048,.125),radius2=0,
                    depth=(top-origin).length,location=(origin+top)*.5)
                crystal=b.context.object;crystal.rotation_euler=(top-origin).to_track_quat('Z','X').to_euler()
                crystal.data.materials.append(gold)
        if part==2:
            for i in range(report['lightningLines']):
                path=a['bolt%d'%i]+[x,0,.12]
                line(path,white,.012 if not i else .004)
        strip=a['ribbon'].copy()+[x,0,.11]
        mesh(title+' transported strip',strip.reshape(-1,3).tolist(),a['faces'].tolist(),gold,True)
        line(strip[:,0],white,.007);line(strip[:,1],white,.003)
        for r in (.58,.74,.92):
            u=np.linspace(0,2*pi,130)
            line(list(zip(x+r*np.cos(u),.49*np.sin(u),-.93+.10*np.sin(u))),gold,.005)
        ball((x,0,-1.026),(.923,.46,.065),dark)
        label((x,-1.3,-1.46),title,ink,.19)
        label((x,-1.3,-1.77),sub,gold,.105)
        if part<3:
            line([(x+1.15,-1.1,-1.79),(x+1.15,-1.1,1.57)],dim,.002)
    line([(-4.52,-1.28,-2.025),(4.52,-1.28,-2.025)],dim,.004)
    label((-4.52,-1.3,-2.28),'10,666 PARTICLES    /    144 RIBBON SEGMENTS    /    CATMULL-ROM',dim,.107,anchor='LEFT')
    label((4.52,-1.3,-2.28),'P9     R2    /    CPU',ink,.115,anchor='RIGHT')
    lights(4.2);camera((0,-9,0),(0,0,0),9.75)
    save('p9_r2_vfx_curl_ribbon_elements',report)

if job=='vfx':effects()


def film_range():
    start,end=(int(x) for x in argv[3:5]) if len(argv)>=5 else (1,120)
    assert 1<=start<=end<=240
    return range(start,end+1)


def real_pose_film():
    init(1280,720,6)
    s=b.context.scene;s.render.fps=60
    ivory=colour('White',(.58,.91,1),emit=1.22)
    base=colour('Static backdrop',(.008,.017,.029),.92)
    line_mat=colour('Divider',(.063,.184,.261),.46,.33,.42)
    mesh('Rear plane',[(-6,2,-4),(6,2,-4),(6,2,4),(-6,2,4)],[(0,1,2,3)],base)
    bodies=[]
    for row,key in enumerate(('M_Warrior','F_Rogue')):
        meta=json.loads((root/key/'rig-audit.json').read_text())
        name=meta['clip']
        file=root/key/(name+'_LOD0.glb')
        prior=set(b.data.objects)
        b.ops.import_scene.gltf(filepath=str(file),import_shading='NORMALS')
        imported=set(b.data.objects)-prior
        g=next(o for o in imported if o.type=='MESH' and any(m.type=='ARMATURE' for m in o.modifiers))
        skeleton=next(o for o in imported if o.type=='ARMATURE')
        action=skeleton.animation_data.action
        t0,t1=action.frame_range
        assert t1>t0
        for ob in imported:
            ob.hide_render=True
        s.frame_set(int(t0))
        ob=g.evaluated_get(b.context.evaluated_depsgraph_get())
        points=np.array([tuple(ob.matrix_world@v.co) for v in ob.data.vertices])
        faces=[list(f.vertices) for f in ob.data.polygons]
        center=.5*(points.max(0)+points.min(0))
        scale=1.27/max(np.ptp(points,axis=0))
        x=(-.85,.85)[row]
        mat=colour('Ceramic '+key,[(.04,.31,.41),(.62,.126,.068)][row],.35,.5)
        glow=colour('Edge '+key,[(.16,.86,.98),(1,.55,.18)][row],.25,.63,.48)
        drawn=mesh('Skin '+key,points.tolist(),faces,mat,True)
        edge=mesh('Cage '+key,points.tolist(),faces,glow)
        mod=edge.modifiers.new('Wire','WIREFRAME');mod.thickness=.0017;mod.use_even_offset=False
        bodies.append((g,drawn,edge,x,t0,t1,center,scale))
        label((x,-1.28,-.885),name.upper().replace('_','  /  '),ivory,.047)
        label((x,-1.28,.89),str(meta['bones'])+' JOINTS    /    NATIVE FE126',glow,.048)
    line([(0,-.76,-.84),(0,-.76,.84)],line_mat,.002)
    lights(3.4);camera((0,-6,0),(0,0,0),3.65)
    for frame in film_range():
        p=(frame-1)/119
        report={}
        for g,drawn,edge,x,t0,t1,center,scale in bodies:
            t=t0+(t1-t0)*p
            s.frame_set(int(t),subframe=t%1)
            ob=g.evaluated_get(b.context.evaluated_depsgraph_get())
            pos=np.array([tuple(ob.matrix_world@v.co) for v in ob.data.vertices])
            # Normalize framing, not the mesh deformation; display root motion in a small pedestal.
            delta=(pos.max(0)+pos.min(0))*.5
            pos=(pos-.82*delta-.18*center)*scale
            yaw=.8*(p-.5)
            pos=pos@np.array([[math.cos(yaw),-math.sin(yaw),0],[math.sin(yaw),math.cos(yaw),0],[0,0,1]])
            pos[:,0]+=x
            assert np.isfinite(pos).all()
            for obj in (drawn,edge):
                obj.data.vertices.foreach_set('co',pos.astype('<f4').ravel())
                obj.data.update()
            report[drawn.name]=dict(sourceFrame=t,meshHash=hashlib.sha256(pos.astype('<f4').tobytes()).hexdigest())
        save(f'pose_{frame:04d}',report)


if job=='pose-film':
    real_pose_film()
if job=='hydro-film':
    for frame in film_range():
        water(frame)
