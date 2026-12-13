"""blender -b --factory-startup -t 5 -P render.py -- snapshots renders
Original procedural test diorama. No closed-game capture or model required.
"""
from pathlib import Path
import bpy as b
from mathutils import Vector
import sys
import array
import json
import math
from hashlib import sha256

data_root, out = map(Path, sys.argv[sys.argv.index('--')+1:][:2])
out.mkdir(exist_ok=True, parents=True)
receipts = []


def material(name,c,metal=0,rough=.4,glow=0.):
    mat = b.data.materials.new(name)
    mat.use_nodes = True
    node = mat.node_tree.nodes['Principled BSDF']
    node.inputs['Base Color'].default_value = (*c,1)
    node.inputs['Roughness'].default_value = rough
    node.inputs['Metallic'].default_value = metal
    node.inputs['Emission Color'].default_value = (*c,1)
    node.inputs['Emission Strength'].default_value = glow
    return mat


def mesh(name, pos, faces, mat, smooth=True):
    block=b.data.meshes.new(name)
    block.from_pydata(pos, [], faces)
    block.update()
    obj=b.data.objects.new(name, block)
    b.context.collection.objects.link(obj)
    block.materials.append(mat)
    if smooth:
        for p in block.polygons:
            p.use_smooth=True
    return obj


def ball(p, scale, mat):
    b.ops.mesh.primitive_uv_sphere_add(segments=32,ring_count=16,location=p)
    obj=b.context.object
    obj.scale=scale
    obj.data.materials.append(mat)
    for poly in obj.data.polygons:
        poly.use_smooth=True
    return obj


def box(p, scale, mat, bevel=.035):
    b.ops.mesh.primitive_cube_add(size=2, location=p)
    obj=b.context.object
    obj.scale=scale
    b.ops.object.transform_apply(location=False,rotation=False,scale=True)
    mod=obj.modifiers.new('Edge highlights','BEVEL')
    mod.width=bevel
    mod.segments=3
    obj.data.materials.append(mat)


def tube(path, mat, radius=.007):
    cv=b.data.curves.new('thread','CURVE')
    cv.dimensions='3D'
    cv.bevel_depth=radius
    cv.bevel_resolution=2
    line=cv.splines.new('POLY')
    line.points.add(len(path)-1)
    for point,p in zip(line.points,path):
        point.co=(*p,1)
    o=b.data.objects.new('filament',cv)
    cv.materials.append(mat)
    b.context.collection.objects.link(o)


def look(obj,target):
    obj.rotation_euler=(Vector(target)-obj.location).to_track_quat('-Z','Y').to_euler()


def softbox(pos,color,energy,size,target=(0,0,0)):
    b.ops.object.light_add(type='AREA',location=pos)
    light=b.context.object
    light.data.shape='DISK'
    light.data.size=size
    light.data.color=color
    light.data.energy=energy
    look(light,target)


def cloth(values):
    start=65536*5+24000
    def xyz(i):
        x,y,z=values[i:i+3]
        return x,z,y
    p=[xyz(start+3*i) for i in range(512)]
    faces=[(r*32+x,r*32+(x+1)%32,(r-1)*32+(x+1)%32,(r-1)*32+x)
           for r in range(1,16) for x in range(32)]
    coat=material('Mulberry silk',(.58,.026,.16),.34,.33)
    edge=material('Bronze piping',(1,.45,.059),.55,.25,.08)
    base=material('Carbon blue',(.022,.044,.093),.47,.29)
    mesh('512-node XPBD skirt',p,faces,coat)
    for i in (0,13,15):
        tube(p[32*i:32*(i+1)]+[p[32*i]],edge,.008)
    for i in range(0,32,4):
        tube(p[i::32],edge,.003)
    tube([xyz(start+3072+3*i) for i in range(24)],edge,.023)
    # Mechanical torso capsule and belt; the cloth data is unaltered.
    ball((0,0,1.35),(.255,.255,.37),base)
    ball((0,0,1.79),(.142,.14,.16),edge)
    for x in (-.11,.11):
        ball((x,0,.48),(.10,.097,.49),base)
    for x in (-.34,.34):
        ball((x,0,1.5),(.08,.087,.08),edge)
    box((0,0,-.105),(5,5,.1),base)
    tube([(1.05*math.sin(i*.02*math.pi),1.05*math.cos(i*.02*math.pi),.005) for i in range(101)],edge)
    return (1.78,-2.6,1.6),(0,0,.95),31


def water(values,style):
    colors=[(.018,.22,.29),(.09,.13,.16),(.021,.07,.11),(.033,.027,.157)]
    blue=material('Wave mesh',colors[style],.72,.16 if style!=2 else .245)
    foam=material('Mist',(.2,.83,1),.15,.24,.75 if style==3 else .22)
    rock=material('Wet basalt',(.068,.073,.082),.23,.29)
    brass=material('Ember',(1,.22,.04),.17,.19,3.4 if style in (1,3) else .4)
    # Convert engine Y-up to Blender Z-up. Vertical exaggeration is for legibility.
    pv=[((i%256-128)*.05,(i//256-128)*.05,h*3.2) for i,h in enumerate(values[:65536])]
    faces=[(i,i+1,i+257,i+256) for i in range(65280) if i%256!=255]
    mesh('Shallow wave 256 squared',pv,faces,blue)
    white=material('Glint',(.32,.89,1),.44,.16,.42)
    q,tri=[],[]
    for i in range(4000):
        k=65536*5+6*i
        x,y,z=values[k:k+3]
        x-=6.4
        z-=6.4
        if i>=440 and (style!=2 and i%9):
            continue
        r=.013 if i<440 else .006
        length=r*(9 if style==2 else 1.6)
        l=len(q)
        q.extend([(x+r,z,y),(x,z+r,y),(x-r,z,y),(x,z-r,y),(x,z,y+length),(x,z,y-length)])
        for a in range(4):
            tri.extend([(l+a,l+(a+1)%4,l+4),(l+a,l+5,l+(a+1)%4)])
    mesh('Ballistic particles',q,tri,white)
    box((2.38,-1.27,.025),(.195,1.25,.21),rock)
    # Shore geometry supplies a consistent reference for specular motion across frames.
    for j in range(14):
        x=-3.9+j*.6
        z=2.55+.17*math.sin(j)
        box((x,z,.0),(.29,.36,.13+.074*math.cos(.91*j)),rock)
        if j%4==1:
            box((x,z,.3),(.075,.075,.25),rock)
            box((x,z,.62),(.087,.087,.119),brass)
            box((x,z,.76),(.148,.148,.026),rock)
    for j in range(4):
        tube([(-2.26+j*.07,-.54,.05),(-2.05+j*.065,-.53,.44+j*.07)],foam,.015)
    return (2.53,-3.94,2.85),(0,.30,.15),46


def render(group,number,frame,style):
    b.ops.wm.read_factory_settings(use_empty=True)
    scene=b.context.scene
    scene.render.engine='CYCLES'
    scene.cycles.device='CPU'
    scene.cycles.samples=32
    scene.cycles.use_denoising=False
    scene.cycles.use_adaptive_sampling=False
    scene.cycles.max_bounces=3
    scene.cycles.seed=170
    scene.render.resolution_x=720
    scene.render.resolution_y=450
    scene.render.resolution_percentage=100
    scene.render.image_settings.file_format='PNG'
    scene.render.image_settings.color_mode='RGB'
    scene.view_settings.view_transform='AgX'
    scene.world=b.data.worlds.new('Sky')
    scene.world.color=[(.22,.32,.45),(.27,.091,.065),(.055,.092,.14),(.037,.019,.1)][style]
    source=(data_root/f'{frame:04d}.bin').read_bytes()
    a=array.array('f',source[8:])
    pos,target,lens=cloth(a) if group=='cloth' else water(a,style)
    b.ops.object.camera_add(location=pos)
    cam=b.context.object
    scene.camera=cam
    cam.data.lens=lens
    look(cam,target)
    theme=[((1,.91,.72),(.22,.77,1),740),((1,.26,.065),(.87,.17,.12),610),
           ((.35,.57,.86),(.22,.6,.91),285),((.98,.052,.44),(.019,.46,1),540)]
    key,rim,power=theme[style]
    softbox((-2,3.2,3.9),key,power,1.9)
    softbox((2.6,.7,1.9),rim,.6*power,2.)
    softbox((-2,-2,3),(.59,.8,.99),.43*power,3.1)
    file=out/f'{group}_{number:02d}.png'
    scene.render.filepath=str(file)
    b.ops.render.render(write_still=True)
    receipts.append(dict(file=file.name,frame=frame,source_sha256=sha256(source).hexdigest(),
                         sha256=sha256(file.read_bytes()).hexdigest(),width=720,height=450,
                         scene=group,style=style,blender=b.app.version_string,engine='CYCLES',
                         device='CPU',samples=32,vertical_water_scale=3.2,denoise=False))
    (out/'P9_CYCLES.json').write_text(json.dumps(receipts,indent=2))


for group,frames in [('water',[6,14,25,42,60,77]),('cloth',[6,60,111]),('weather',[42]*4)]:
    for i,frame in enumerate(frames):
        render(group,i,frame,i if group=='weather' else 0)
