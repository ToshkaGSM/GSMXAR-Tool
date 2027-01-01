"""Studio-rendered teardown illustration. Build-time Blender only, no client GL dependency.
python -B ops/gx_art.py --draft    or    --render 0 23
"""
import sys
import argparse
import random
from pathlib import Path
from math import sin,cos,pi

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from pro3.emblem import WIDTH, HEIGHT, contours
sys.path.insert(0,str(ROOT/"build/gx-blender"))
import bpy as b
from mathutils import Vector

P = argparse.ArgumentParser()
P.add_argument("--draft",action="store_true")
P.add_argument("--render",nargs=2,type=int,default=[23,23])
P.add_argument("--width",type=int,default=944)
P.add_argument("--samples",type=int,default=12)
P.add_argument("--cpu",action="store_true")
P.add_argument("--export",action="store_true")
args=P.parse_args()
random.seed(317)
R = random.Random(901)
b.ops.wm.read_factory_settings(use_empty=True)
S=b.context.scene
S.render.engine="CYCLES"
S.cycles.samples=6 if args.draft else args.samples
S.cycles.use_denoising=True
S.cycles.max_bounces=4
S.cycles.glossy_bounces=3
S.cycles.transparent_max_bounces=3
S.cycles.use_adaptive_sampling=True
S.cycles.adaptive_threshold=.055
S.render.film_transparent=True
S.render.use_persistent_data=True
S.render.resolution_x=args.width
S.render.resolution_y=int(args.width*.6144)
S.render.resolution_percentage=100
S.render.image_settings.file_format='WEBP'
S.render.image_settings.color_mode='RGBA'
S.render.image_settings.quality=93
S.render.threads_mode='FIXED'
S.render.threads=8
S.view_settings.view_transform="AgX"
try:
    S.view_settings.look="AgX - Medium High Contrast"
except TypeError:
    pass
S.view_settings.exposure=-.25
if not args.cpu:
    cp=b.context.preferences.addons["cycles"].preferences
    for backend in ("OPTIX","CUDA"):
        try:
            cp.compute_device_type=backend
            cp.refresh_devices()
            found=[d for d in cp.devices if d.type==backend]
            if found:
                for d in cp.devices:
                    d.use=d in found
                S.cycles.device="GPU"
                print("Render device",backend,found[0].name,flush=True)
                break
        except Exception as exc:
            print("Device",exc)
W=S.world=b.data.worlds.new("Soft room")
W.use_nodes=True
W.node_tree.nodes.get('Background').inputs['Color'].default_value=(.24,.27,.325,1)
W.node_tree.nodes.get('Background').inputs['Strength'].default_value=.38
coll=S.collection
def at(ob,point):
    ob.rotation_euler=(Vector(point)-ob.location).to_track_quat('-Z','Y').to_euler()
def new(name,data,pos):
    ob=b.data.objects.new(name,data)
    coll.objects.link(ob)
    ob.location=pos
    return ob
def key(pos,color,power,w,h):
    d=b.data.lights.new("Softbox","AREA")
    d.energy=power
    d.shape='RECTANGLE'
    d.color=color
    d.size=w
    d.size_y=h
    at(new("Softbox",d,pos),(0,0,.15))
key((-1,6,9),(.84,.9,1),830,8,2.4)
key((-1,-6,9),(1,.92,.82),610,6,3)
key((8,-2,4),(1,.69,.43),530,4,.9)
key((5,4,8),(.68,.82,1),625,3,.8)
key((1,-7,2),(.82,.92,1),175,5,1.3)
key((-7,2,2),(.68,.8,1),590,4,.6)
key((-.6,-6,-2),(1,.26,.055),420,10,1.3)
key((0,6,-1),(1,.30,.095),680,8,1)
cam=new("Teardown",b.data.cameras.new("Ortho"),(-6.3,-17,13.3))
at(cam,(0,0,.28))
S.camera=cam
cam.data.type="ORTHO"
cam.data.ortho_scale=13.7
cam.data.clip_start=.1
cam.data.clip_end=90

def material(name,color,metal=0,rough=.45,glow=0,texture=0):
    m=b.data.materials.new(name)
    m.use_nodes=True
    rgb=tuple((int(color[i:i+2],16)/255)**2.2 for i in (0,2,4))+(1,)
    m.diffuse_color=rgb
    tree=m.node_tree
    bs=tree.nodes.get('Principled BSDF')
    bs.inputs['Base Color'].default_value=rgb
    bs.inputs['Metallic'].default_value=metal
    bs.inputs['Roughness'].default_value=rough
    if glow:
        bs.inputs['Emission Color'].default_value=rgb
        bs.inputs['Emission Strength'].default_value=glow
    if texture:
        noise=tree.nodes.new('ShaderNodeTexNoise')
        noise.inputs['Scale'].default_value=texture
        noise.inputs['Detail'].default_value=2.
        bump=tree.nodes.new('ShaderNodeBump')
        bump.inputs['Strength'].default_value=.14
        bump.inputs['Distance'].default_value=.01
        tree.links.new(noise.outputs["Fac"],bump.inputs["Height"])
        tree.links.new(bump.outputs["Normal"],bs.inputs["Normal"])
    return m

metal=material("Titanium","646e7b",.93,.27)
steel=material("Polished edges","b8c2c9",.96,.21)
dark=material("Obsidian alloy","20252c",.7,.32)
frame=material("Frame","272b32",.86,.24)
black=material("Soft black","0c0e12",.22,.44)
ceramic=material("Ceramic","17181b",.24,.44,texture=186)
graphite=material("Battery","2b2c31",.56,.39,texture=255)
carbon=material("Chip","181a1e",.38,.29,texture=140)
pcb=material("Black PCB","222724",.7,.44,texture=96)
trace=material("PCB traces","525a51",.82,.38)
die=material("Die","3b424d",.75,.24,texture=82)
flex=material("Copper ribbon","ef6015",.55,.29,.12)
copper=material("Copper","f69e48",.84,.22)
gold=material("Gold plated","e4bb77",.93,.25)
shadow=material("Rubber","070707",.015,.6)
gloss=material("Glass edge","0d1118",.5,.1)
glass=material("AR coating","163456",.77,.12)
violet=material("AR purple","413364",.7,.14)
pupil=material("Optical core","060811",.3,.055)
orange=material("Amber light","ff6314",.23,.27,.65)
silk=material("Silk screen","e8e3d9",.25,.45,.08)
grey=material("Laser engraving","858587",.5,.45)
moving={}
def layer(name,lift):
    ob=new(name,None,(0,0,0))
    moving[ob]=lift
    return ob
display=layer('Display',-.89)
chassis=layer('Frame',-.16)
logic=layer('Mainboard',.56)
power=layer('Energy',.31)
lens=layer('Optics',.81)
soc=layer('Processor',1.22)
rf=layer('RF cover',.96)
def mesh(name,verts,faces):
    m=b.data.meshes.new(name)
    m.from_pydata(verts,[],faces)
    m.update()
    return m
def obj(name,data,pos,mat,parent,bev=0,rot=(0,0,0)):
    o=new(name,data,pos)
    o.parent=parent
    o.rotation_euler=rot
    o.data.materials.append(mat)
    if bev:
        mod=o.modifiers.new("Machined bevel","BEVEL")
        mod.width=bev
        mod.segments=3
        mod.harden_normals=True
        mod.limit_method="ANGLE"
        mod.angle_limit=.5
        o.modifiers.new("Weighted","WEIGHTED_NORMAL")
    return o
def slab(parent,x,y,z,w,h,d,r,mat,bv=0,name="Component",rot=(0,0,0)):
    n=10 if r>=.23 else 5 if r>=.035 else 2
    r=min(w*.4999,h*.4999,r)
    path=[]
    for i,(dx,dy) in enumerate(((1,1),(-1,1),(-1,-1),(1,-1))):
        for j in range(n+1):
            t=(i+j/n)*pi/2
            path.append((dx*(w*.5-r)+r*cos(t),dy*(h*.5-r)+r*sin(t)))
    return poly(parent,x,y,z,path,d,mat,bv,name,rot)
def poly(parent,x,y,z,path,d,mat,bv=0,name="Component",rot=(0,0,0)):
    count=len(path)
    verts=[(px,py,pz) for pz in (-d*.5,d*.5) for px,py in path]
    faces=[tuple(reversed(range(count))),tuple(range(count,2*count))]
    for j in range(count):
        k=(j+1)%count
        faces.append((j,k,k+count,j+count))
    return obj(name,mesh(name,verts,faces),(x,y,z),mat,parent,bv,rot)
def disk(parent,x,y,z,r,d,mat,bv=.0,n=48,rot=(0,0,0)):
    return poly(parent,x,y,z,[(r*cos(2*pi*i/n),r*sin(2*pi*i/n)) for i in range(n)],d,mat,bv,"Ring",rot)
def line(parent,points,r,mat):
    curve=b.data.curves.new("Bus","CURVE")
    curve.dimensions="3D"
    curve.bevel_depth=r
    curve.bevel_resolution=1
    curve.resolution_u=1
    spline=curve.splines.new('POLY')
    spline.points.add(len(points)-1)
    for i,p in enumerate(points):spline.points[i].co=(*p,1)
    obj("Trace",curve,(0,0,0),mat,parent)

font=b.data.fonts.load('C:/Windows/Fonts/segoeuib.ttf')
thin=b.data.fonts.load('C:/Windows/Fonts/seguisb.ttf')
mono=b.data.fonts.load('C:/Windows/Fonts/consolab.ttf')
def lettering(parent,x,y,z,value,size,mat,sans=font):
    c=b.data.curves.new("Etching","FONT")
    c.body=value
    c.size=size
    c.font=sans
    c.align_x='CENTER'
    c.align_y='CENTER'
    c.extrude=.0007
    return obj('Print',c,(x,y,z),mat,parent)

def screw(parent,x,y,z):
    disk(parent,x,y,z,.085,.025,black,n=20)
    disk(parent,x,y,z+.016,.065,.016,steel,.004,n=24)
    disk(parent,x,y,z+.027,.042,.005,dark,n=20)
    for k in range(2):
        slab(parent,x,y,z+.031,.071,.016,.005,.004,shadow,rot=(0,0,.4+pi/2*k))

def emblem(parent,x,y,z,sz,mat):
    curve=b.data.curves.new("GSMXAR mark","CURVE")
    curve.dimensions="2D"
    curve.fill_mode="BOTH"
    curve.extrude=.002
    scale=sz*1.14/WIDTH
    for i,loop in enumerate(contours()):
        pts=[((a-WIDTH/2)*scale,(HEIGHT/2-b)*scale) for a,b in loop]
        area=sum(a*d-c*b for (a,b),(c,d) in zip(pts,pts[1:]+pts[:1]))
        if (area<0) != (i==5):
            pts.reverse()
        spline=curve.splines.new("POLY")
        spline.points.add(len(pts)-1)
        for point,(a,bb) in zip(spline.points,pts):
            point.co=(a,bb,0,1)
        spline.use_cyclic_u=True
    return obj("GSMXAR engraving",curve,(x,y,z),mat,parent)
# Separated curved display, metal frame and a black gasket between them
slab(display,0,0,-.335,11.06,5.21,.16,.68,gloss,.062)
slab(display,0,0,-.280,10.94,5.1,.07,.63,metal,.027)
slab(display,0,0,-.238,10.76,4.92,.025,.59,black,.009)
slab(display,0,0,-.218,9.98,4.62,.02,.43,frame)
for x in (-4.65,4.67):
    slab(display,x,0,-.195,.35,4.0,.019,.1,carbon)
    for j in range(12):
        slab(display,x,-1.7+j*.06,-.177,.28,.028,.012,.008,copper)
slab(chassis,0,0,-.17,11.06,5.2,.06,.65,black,.02)
slab(chassis,0,0,-.12,11.12,5.28,.075,.68,steel,.028)
slab(chassis,0,0,.065,11.12,5.28,.39,.68,metal,.072)
slab(chassis,0,0,.208,11.13,5.29,.14,.68,frame,.035)
slab(chassis,0,0,.273,11.05,5.21,.035,.64,steel,.012)
slab(chassis,0,0,.284,10.95,5.11,.05,.6,dark,.02)
slab(chassis,0,0,.312,10.62,4.83,.022,.52,shadow,.006)
slab(chassis,0,0,.329,10.38,4.59,.018,.39,ceramic)
for x in (4.28,-4.28):
    for side in (-1,1):
        slab(chassis,x,side*2.636,.067,.065,.03,.35,.01,black)
for x,w in ((2.76,.86),(1.65,.86),(-1.75,1.38)):
    slab(chassis,x,-2.638,.072,w,.16,.05,.074,black,rot=(pi/2,0,0))
    slab(chassis,x,-2.675,.075,w-.08,.111,.075,.05,flex if x==2.76 else metal,.022,rot=(pi/2,0,0))
# Charging connector and speaker holes at the short edge
for w,h,x,mat in ((.93,.207,-5.56,steel),(.86,.153,-5.573,shadow),(.56,.039,-5.584,dark)):
    slab(chassis,x,0,.058,h,w,.026,h*.43,mat,.005,rot=(0,pi/2,0))
for i in range(6):
    for side in (-1,1):
        disk(chassis,-5.565,side*(.83+i*.166),.055,.052,.025,black,n=20,rot=(0,pi/2,0))
for side in (-1,1):
    y=side*2.30
    slab(chassis,-.21,y,.36,9.3,.16,.04,.05,metal)
    for j in range(5):screw(chassis,-4.4+j*2.18,y,.385)
for side in (-1,1):
    line(chassis,[(-4.4,side*2.18,.398),(.68,side*2.18,.398),(.82,side*2.06,.398),(3.8,side*2.06,.398)],.025,orange if side<0 else trace)
slab(chassis,-4.76,0,.42,.89,4.03,.168,.18,black,.045)
for i in range(12):
    slab(chassis,-4.83,-1.76+i*.11,.514,.52,.056,.043,.027,metal,.01)
for y in (1.84,-1.84):screw(chassis,-4.54,y,.529)
slab(chassis,-4.78,.37,.52,.57,.44,.057,.12,metal,.02)
slab(chassis,-4.78,.37,.56,.47,.34,.031,.08,die,.014)
# Energy storage with rolled foil, orange interconnects and laser marking
slab(power,-1.368,.04,.401,5.62,4.03,.145,.22,dark,.052)
slab(power,-1.368,.04,.49,5.57,3.98,.166,.19,graphite,.055)
slab(power,-1.4,.04,.578,5.3,3.78,.02,.18,ceramic,.008)
for x in (-4.07,1.32):
    slab(power,x,0,.582,.058,3.76,.015,.029,trace)
for j in range(24):
    slab(power,-3.69+j*.047,1.53,.593,.018 if j%3 else .036,.15,.003,.001,grey)
for j,w in enumerate((1.85,1.5,1.65,.65)):
    slab(power,-3.69+w/2,-.835-.088*j,.595,w,.029,.005,.004,trace)
lettering(power,-1.43,.30,.598,"GSMXAR",.68,silk)
lettering(power,-1.44,-.155,.598,"T O O L    /    1 . 0",.17,grey,mono)
lettering(power,.40,1.56,.60,"GX-01   /   3.87V",.116,grey,mono)
emblem(power,.576,-.94,.595,.41,orange)
for i in range(3):
    y=-1.52+i*.060
    line(power,[(-4.5,y,.605),(1.5,y,.605),(1.77,y+.25,.605),(2.73,y+.25,.61)],.041,flex)
line(power,[(-4.53,-1.73,.61),(.27,-1.73,.61),(.52,-1.54,.61),(1.43,-1.54,.61)],.013,copper)
for x in (-3.82,-2.25,.84):
    slab(power,x,-1.45,.65,.17,.285,.025,.02,carbon)
# Dense circuit board and paired traces
slab(logic,3.38,.01,.367,3.72,4.29,.095,.34,copper,.021)
slab(logic,3.38,.01,.426,3.75,4.315,.096,.34,pcb,.024)
for side in (0,1):
    for j in range(14):
        y=-1.82+j*.049+2.9*side
        x=1.65
        line(logic,[(x,y,.484),(2+j*.065,y,.484),(2.4+j*.065,y+.38,.484),(4.5,y+.38,.484)],.009,trace if j%4 else gold)
for j in range(18):
    x=1.78+j*.095
    line(logic,[(x,.74,.482),(x,.9+j*.03,.482),(x+.3,1.2+j*.03,.482),(x+.3,1.96,.482)],.009,trace)
    disk(logic,x+.3,1.96,.487,.024,.016,gold,n=12)
for i in range(5):
    x=1.78+i*.625
    slab(logic,x,-1.65,.56,.49,.44,.14,.042,carbon,.021)
    for j in range(6):
        slab(logic,x-.178+.071*j,-1.9,.532,.035,.10,.045,.009,steel)
    if i%2==0:
        disk(logic,x-.147,-1.728,.64,.027,.012,grey,n=16)
for k in range(96):
    x=1.82+(k%16)*.19
    y=[-1.22,-1.054,.982,1.195,1.476,1.677][k//16]
    if x>=3.8 and y>.8:continue
    slab(logic,x,y,.522,.117,.088,.061,.01,R.choice([metal,black,ceramic,graphite,grey,die]),.01)
    for s in (-1,1):
        slab(logic,x+s*.064,y,.52,.022,.09,.062,.007,steel if k%4 else gold)


for x,y in ((1.85,1.88),(4.97,-1.82),(3.50,.87),(1.71,-.92)):
    screw(logic,x,y,.515)
for j in range(10):
    for k in range(10):
        disk(logic,2.025+j*.14,-.69+k*.14,.5,.035,.038,copper,n=10)
slab(soc,2.68,-.08,.565,1.63,1.63,.092,.083,flex,.022)
slab(soc,2.68,-.08,.716,1.61,1.61,.24,.082,frame,.048)
slab(soc,2.68,-.08,.832,1.487,1.487,.056,.06,carbon,.027)
emblem(soc,2.695,.055,.868,.64,orange)
lettering(soc,2.65,-.50,.867,'X1  /  SOC',.14,silk,mono)
for k in range(13):
    for s in (-1,1):
        slab(soc,1.991+k*.114,-.08+s*.817,.59,.056,.067,.088,.012,gold,.006)
        slab(soc,2.68+s*.817,-.765+k*.114,.59,.065,.056,.088,.012,gold,.006)
slab(rf,2.645,1.36,.698,1.55,.744,.18,.084,metal,.052)
slab(rf,2.645,1.36,.79,1.435,.628,.035,.067,die,.012)
for i in range(9):disk(rf,2.139+i*.126,1.14,.812,.025,.005,shadow,n=15)
lettering(rf,2.66,1.44,.817,"RF   /   5G",.18,silk,mono)
for x,y,r in ((4.319,1.283,.648),(4.315,-.087,.594),(4.422,-1.196,.404)):
    slab(logic,x,y,.558,2*r+.10,2*r+.09,.161,.175,carbon,.035)
    for dz,ratio,d,mat in ((.67,1,.143,metal),(.79,1,.13,frame),(.86,.99,.044,steel),(.895,.956,.052,dark),
                           (.92,.87,.029,black),(.938,.716,.03,metal),(.948,.676,.022,pupil),
                           (.966,.57,.027,glass),(.981,.472,.018,violet),(.992,.416,.017,gloss),(1.002,.316,.012,pupil)):
        disk(lens,x,y,dz,r*ratio,d,mat,.004,64)
    disk(lens,x-.02,y+r*.25,1.018,r*.074,.012,glass,n=24)
    disk(lens,x-.03,y+r*.245,1.029,r*.036,.009,silk,n=24)
disk(logic,3.588,-.958,.569,.159,.112,gold,.016)
disk(logic,3.588,-.958,.63,.123,.039,silk,.008)
for x,y in ((3.62,.66),(3.62,1.44),(4.99,-1.44)):
    disk(logic,x,y,.575,.073,.105,steel,.01,24)
    disk(logic,x,y,.64,.053,.025,gloss,.004,24)

def set_pose(t):
    t=max(0,min(1,t))
    # A gentle stagger exposes the board first, followed by the processor.
    for obj,lift in moving.items():
        pause=.14*max(0,lift-.4)
        w=max(0,(t-pause)/(1-pause))
        obj.location.z=w*lift
        obj.rotation_euler.z=(w-1)*.06
        obj.rotation_euler.y=(w-1)*.016
        obj.location.x=-.15*w*lift
    b.context.view_layer.update()
if args.export:
    set_pose(1)
    target=ROOT/"build/gx-art/teardown-gsmxar.blend"
    target.parent.mkdir(exist_ok=True,parents=True)
    b.ops.wm.save_as_mainfile(filepath=str(target))
folder=ROOT/("build/gx-art" if args.draft else "pro3/assets/device")
folder.mkdir(exist_ok=True,parents=True)
for idx in range(args.render[0],args.render[1]+1):
    set_pose(idx/23)
    target=folder/f"gx-{idx:02d}.webp"
    S.render.filepath=str(target)
    b.ops.render.render(write_still=True)
    print("SAVED",target,target.stat().st_size,flush=True)

