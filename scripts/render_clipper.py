"""Original CortaFlow clipper. Run Blender 5.x -b -t 4 -P scripts/render_clipper.py from the project root."""
import math
import os
from pathlib import Path

import bpy
from mathutils import Vector

from math import pi, sin, cos

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = 'CYCLES'
scene.render.film_transparent = True
scene.cycles.samples = int(os.getenv('CLIPPER_SAMPLES', 20))
scene.cycles.use_denoising = True
scene.cycles.max_bounces = 5
scene.render.resolution_x = scene.render.resolution_y = int(os.getenv('CLIPPER_SIZE', 1440))
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = 'WEBP'
scene.render.image_settings.color_mode = 'RGBA'
scene.render.image_settings.quality = 93
scene.render.filepath = str(Path(os.getenv('CLIPPER_OUT', 'app/static/assets/cortaflow-clipper.webp')).resolve())
scene.view_settings.view_transform = 'AgX'
scene.view_settings.look = 'AgX - Medium High Contrast'
world = bpy.data.worlds.new('Studio')
world.color = (.13, .135, .15)
scene.world = world

def surface(name, color, metallic, roughness, glow=0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    p = m.node_tree.nodes.get('Principled BSDF')
    p.inputs['Base Color'].default_value = (*color, 1)
    p.inputs['Roughness'].default_value = roughness
    p.inputs['Metallic'].default_value = metallic
    if glow:
        p.inputs['Emission Color'].default_value = (*color, 1)
        p.inputs['Emission Strength'].default_value = glow
    return m

rubber = surface('Soft black', (.011,.013,.015), .17,.47)
shell = surface('Graphite', (.052,.058,.068), .83,.255)
dark = surface('Black chrome', (.018,.021,.026), .76,.19)
steel = surface('Satin steel', (.47,.48,.49), .92,.235)
edge = surface('Polished steel', (.68,.68,.7), .96,.14)
grip = surface('Grip', (.021,.024,.026), .38,.39)
ink = surface('Volt enamel', (.79,.965,.002), .25,.22,.36)
led = surface('Charge indicator', (.83,1,.005), .2,.16,2.6)

def finish(obj, mat, bevel=0):
    obj.data.materials.append(mat)
    if bevel:
        mod = obj.modifiers.new('Chamfer','BEVEL')
        mod.width = bevel
        mod.segments = 4
        obj.modifiers.new('Normals','WEIGHTED_NORMAL')
    return obj

def box(name, pos, size, mat, bevel=.025):
    bpy.ops.mesh.primitive_cube_add(location=pos)
    obj=bpy.context.object
    obj.name=name
    obj.dimensions=size
    bpy.ops.object.transform_apply(location=False,rotation=False,scale=True)
    return finish(obj,mat,bevel)

def disc(pos, radius, depth, mat, side=False, bevel=.012):
    bpy.ops.mesh.primitive_cylinder_add(vertices=64, radius=radius, depth=depth,
        location=pos, rotation=(0,pi/2,0) if side else (pi/2,0,0))
    return finish(bpy.context.object,mat,bevel)

def body(name, rows, mat, exponent=.69, bevel=.01):
    verts, faces = [], []
    n = 96
    for z,w,d in rows:
        for i in range(n):
            a=2*pi*i/n
            verts.append((w*math.copysign(abs(cos(a))**exponent,cos(a)),
                          d*math.copysign(abs(sin(a))**exponent,sin(a)),z))
    for i in range(len(verts)-n):
        j = i+1 if (i+1)%n else i-n+1
        faces.append((i,j,j+n,i+n))
    faces.extend([tuple(reversed(range(n))), tuple(range(len(verts)-n,len(verts)))])
    mesh=bpy.data.meshes.new(name)
    mesh.from_pydata(verts,[],faces)
    obj=bpy.data.objects.new(name,mesh)
    scene.collection.objects.link(obj)
    for f in mesh.polygons[:-2]:
        f.use_smooth=True
    return finish(obj,mat,bevel)

def band(name,z,w,d,h,mat,b=.01):
    return body(name,[(z-h/2,w,d),(z+h/2,w,d)],mat,bevel=b)

def lettering(text,x,y,z,size,mat,spacing=1.08,vertical=False):
    curve=bpy.data.curves.new('Inlay','FONT')
    curve.body=text
    curve.align_x='CENTER'
    curve.align_y='CENTER'
    curve.size=size
    curve.space_character=spacing
    font_path=Path(os.getenv('WINDIR','C:/Windows'))/'Fonts'/'arialbi.ttf'
    if font_path.exists():
        curve.font=bpy.data.fonts.load(str(font_path),check_existing=True)
    curve.extrude=.002
    ob=bpy.data.objects.new('Engraving',curve)
    scene.collection.objects.link(ob)
    ob.location=(x,y,z)
    ob.rotation_euler=(pi/2,-pi/2 if vertical else 0,0)
    finish(ob,mat)

body('Chassis',[(-3.25,.51,.475),(-3.15,.64,.55),(-2.99,.685,.59),
     (-1.05,.705,.62),(-.63,.72,.64),(.24,.84,.69),(.65,.935,.74),
     (1.22,.99,.77),(1.95,1,.77),(2.43,.91,.675),(2.64,.76,.57)],shell,bevel=.035)
body('Base cap',[(-3.32,.43,.4),(-3.28,.55,.51),(-3.19,.65,.56),(-3.035,.69,.6)],dark,bevel=.035)
band('Base trim',-3.036,.691,.602,.044,steel)
band('Enamel seal',-2.98,.693,.601,.045,ink)
body('Elastomer',[(-2.94,.69,.596),(-.73,.723,.644)],rubber)
for i in range(33):
    t=i/32
    band('Grip rib',-2.898+2.12*t,.708+.03*t,.61+.047*t,.043,grip,.012)
band('Grip trim',-.704,.74,.66,.058,dark)
band('Enamel seal',-.657,.738,.658,.032,ink)
band('Grip ring',-.594,.741,.66,.09,shell)
plate=box('Inlay surround',(0,-.632,-1.84),(.405,.074,2.14),dark,.035)
plate.rotation_euler.x=.022
mark=box('Nameplate',(0,-.665,-1.84),(.36,.036,2.07),rubber,.017)
mark.rotation_euler.x=.022
lettering('CORTAFLOW',0,-.71,-1.84,.272,ink,1.06,True)

# Front panel, battery level and side power switch
body('Shoulder',[(-.45,.75,.658),(-.34,.78,.67),(.63,.963,.762),
     (1.12,1.02,.79),(1.92,1.03,.795),(2.23,.994,.763),(2.36,.958,.72)],dark,bevel=.036)
band('Neckline',2.366,.957,.72,.045,edge)
body('Motor cover',[(.57,.835,.774),(.8,.924,.812),(1.75,.95,.844),
      (2.07,.923,.818),(2.265,.854,.776)],shell,exponent=.59,bevel=.048)
for i in range(5):
    z=.97+i*.14
    width=.86-.078*i
    box('Vent rim',(0,-.836,z),(width+.035,.051,.080),dark,.023)
    box('Cooling slot',(0,-.864,z),(width,.014,.046),rubber,.006)
for x in [-.61,.61]:
    disc((x,-.784,1.90),.116,.075,dark)
    disc((x,-.826,1.90),.083,.036,steel)
    box('Driver recess',(x,-.846,1.90),(.12,.012,.022),rubber,.005).rotation_euler.y=.48
lettering('CF',0,-.846,1.952,.42,steel)
screen=box('Battery screen',(0,-.72,.042),(.46,.08,.752),rubber,.04)
screen.rotation_euler.x=.10
for i in range(4):
    box('Charge',(0,-.753-i*.011,-.155+i*.102),(.227,.033,.042),led if i<3 else shell,.012)
box('Switch plate',(.91,.0,.31),(.18,.45,1.17),dark,.088).rotation_euler.y=.17
box('Switch',(1.01,0,.5),(.135,.332,.541),ink,.062).rotation_euler.y=.17
for i in range(4):
    box('Switch ridges',(1.065+i*.012,0,.39+i*.073),(.045,.265,.027),dark,.011)

# Blade assembly with two rows of staggered teeth
band('Head collar',2.46,.91,.675,.138,dark)
band('Head collar highlight',2.536,.878,.66,.041,ink)
box('Blade mount',(0,.02,2.654),(1.57,1.11,.27),dark,.101)
box('Blade wedge',(0,.008,2.825),(1.96,.936,.165),steel,.057)
box('Chrome rim',(0,-.006,2.92),(2.164,.975,.084),edge,.026)
box('Fixed blade',(0,-.385,3.057),(2.185,.196,.273),steel,.036)
box('Moving cutter',(0,-.178,3.11),(1.973,.22,.242),dark,.015)
for i in range(30):
    x=(i-14.5)*.072
    tooth=box('Precision tooth',(x,-.383,3.304),(.054,.174,.272),edge,.012)
    for v in tooth.data.vertices:
        if v.co.z>0:
            v.co.x*=.69
            v.co.y*=.54
            v.co.y-=.025
for i in range(26):
    box('Cutter tooth',((i-12.5)*.074,-.246,3.294),(.056,.105,.207),steel,.009)
for x in (-.62,.62):
    disc((x,-.479,3.048),.081,.026,edge)
    box('Blade screw',(x,-.494,3.048),(.119,.011,.022),dark,.005).rotation_euler.y=-.37
disc((1.005,.0,1.985),.251,.21,dark,True)
disc((1.135,.0,1.985),.19,.10,steel,True)
disc((1.199,.0,1.985),.114,.056,dark,True)
box('Taper lever',(1.175,.28,1.64),(.125,.24,.972),steel,.06).rotation_euler.x=.724
box('Taper paddle',(1.204,.599,1.253),(.215,.51,.41),dark,.082).rotation_euler.x=.724
for i in range(4):
    box('Taper texture',(1.316,.477+i*.068,1.25+i*.052),(.021,.031,.24),shell,.009).rotation_euler.x=.724

def aim(obj):
    obj.rotation_euler=(-obj.location).to_track_quat('-Z','Y').to_euler()

def light(name,loc,power,w,h,color):
    bpy.ops.object.light_add(type='AREA',location=loc)
    obj=bpy.context.object
    obj.name=name
    obj.data.shape='RECTANGLE'
    obj.data.size=w
    obj.data.size_y=h
    obj.data.energy=power
    obj.data.color=color
    aim(obj)

light('Left strip',(-4,-3,3),720,1.45,7,(.94,.95,1))
light('Key',(4,-5,6),670,4,2,(1,.96,.93))
light('Side strip',(5,1,1),940,1,7,(.92,.95,1))
light('Rim',(-3,3,1),1140,2,8,(.86,1,.065))
light('Base bounce',(0,-2,-5),175,3,.65,(.78,.83,1))
light('Top strip',(0,1,6),580,6,1,(1,1,1))
bpy.ops.object.camera_add(location=(7.5,-16,6.8))
cam=bpy.context.object
aim(cam)
cam.rotation_euler.rotate_axis('Z',math.radians(34))
cam.data.type='ORTHO'
cam.data.ortho_scale=6.98
scene.camera=cam
bpy.ops.render.render(write_still=True)
