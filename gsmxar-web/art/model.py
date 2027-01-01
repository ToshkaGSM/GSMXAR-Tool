"""GSMXAR • POCO X3 Pro illustration • 1 scene unit = 1 mm.
Run with bpy 5.3. Orthographic camera = layers stay registered along Z.
Dimensions from POCO, part layout studied from PBKreviews, timestamps in brief.md.
"""
import bpy as b, math, sys, random, os, json
from pathlib import Path
from mathutils import Vector, Matrix
from math import sin, cos, pi, sqrt, radians
b.ops.wm.read_factory_settings(use_empty=True)
S=b.context.scene
S.render.engine='CYCLES'
S.cycles.samples=int(os.getenv("SAMPLES",12))
S.cycles.use_denoising=True
S.cycles.max_bounces=6
S.cycles.diffuse_bounces=2
S.cycles.glossy_bounces=4
S.cycles.transparent_max_bounces=8
S.cycles.sample_clamp_indirect=4
S.cycles.use_adaptive_sampling=True
S.cycles.adaptive_threshold=.012
S.cycles.seed=35
S.render.resolution_x=int(os.getenv("WIDTH",800))
S.render.resolution_y=round(S.render.resolution_x*.94 / 2)*2
S.render.resolution_percentage=100
S.render.film_transparent=True
S.render.image_settings.file_format='PNG'
S.render.image_settings.color_mode='RGBA'
S.render.image_settings.color_depth='8'
S.render.use_persistent_data=True
S.view_settings.view_transform='AgX'
S.view_settings.look='AgX - Medium High Contrast'
S.view_settings.exposure=-.065
# Dither would leave residual alpha on otherwise completely transparent pixels.
S.render.dither_intensity=0
try:
    if 'CPU' not in os.environ:
        c=b.context.preferences.addons['cycles'].preferences
        c.compute_device_type=os.getenv('GPU','OPTIX')
        c.refresh_devices()
        for d in c.devices:d.use=(d.type==c.compute_device_type)
        if any(d.use for d in c.devices): S.cycles.device='GPU'
except Exception as e: print('CPU fallback',type(e))
print("cycles",S.cycles.device,flush=True)
rng=random.Random(9955)
WORLD=b.data.worlds.new("Cyclorama")
S.world=WORLD
WORLD.use_nodes=True
WORLD.node_tree.nodes["Background"].inputs[0].default_value=(.24,.26,.38,1)
WORLD.node_tree.nodes["Background"].inputs[1].default_value=.55
root=S.collection
def collection(name):
    col=b.data.collections.new(name)
    root.children.link(col)
    return col
base=collection("01 Frame, screen, battery and boards")
nfc=collection("02 NFC and graphite shield")
lid=collection("03 Back cover")
studio=collection("Lighting and camera")
layer=base
def rgba(hex):
    if type(hex)!=str: return (*hex,1)
    return (*(pow(int(hex[i:i+2],16)/255,2.2) for i in [0,2,4]),1)
def mat(name,color,metal=0,rough=.35,coat=.0):
    m=b.data.materials.new(name);m.use_nodes=True
    p=m.node_tree.nodes['Principled BSDF']
    for k,v in [('Base Color',rgba(color)),('Metallic',metal),('Roughness',rough),('Coat Weight',coat),('Coat Roughness',.15)]:
        p.inputs[k].default_value=v
    return m
def ore(m,scale=6,strength=.19,depth=.009):
    n=m.node_tree.nodes; link=m.node_tree.links.new
    t=n.new('ShaderNodeTexCoord'); noise=n.new('ShaderNodeTexNoise'); bump=n.new('ShaderNodeBump')
    noise.inputs['Scale'].default_value=scale; noise.inputs['Detail'].default_value=2.2
    link(t.outputs['Object'],noise.inputs['Vector']);link(noise.outputs['Fac'],bump.inputs['Height'])
    bump.inputs['Strength'].default_value=strength;bump.inputs['Distance'].default_value=depth
    link(bump.outputs[0],n['Principled BSDF'].inputs['Normal'])
    return m
ink=mat("Deep void","05060b",0,.66)
black=mat("Seals","141520",.14,.36)
plastic=ore(mat("Injection moulding","20212c",.055,.46),7,.26)
glass=mat("Ceramic black glass","0c0e18",.78,.07,.29)
glassEdge=mat("Polished obsidian","2c3047",.88,.18,.5)
trim=mat("Polished titanium","8893b8",.93,.19,.3)
chrome=mat("Diamond cut","d5deed",.98,.17)
body=ore(mat("Phantom sidewall","71728b",.87,.183,.47),12,.065,.003)
shell=ore(mat("Phantom black","70759e",.82,.265,.59),8,.12,.005)
copper=mat("Copper","cf7240",.77,.29)
amber=ore(mat("Amber polyimide","cf5f14",.37,.34,.18),11,.24)
amber2=mat("Etched flex","854423",.46,.39)
gold=mat("Contacts","ffc060",.83,.21)
silver=ore(mat("EMI shield","aab0b9",.81,.38),8,.25)
tin=mat("Solder pads","878487",.72,.39)
board=ore(mat("PCB charcoal","24212a",.09,.49))
wire=mat("Trace","524741",.35,.32)
die=mat("Silicon","171722",.27,.34)
film=ore(mat("Cell wrap","22242d",.09,.5))
graphite=ore(mat("Graphite foil","191a24",.38,.26,.22),3,.14,.014)
strap=mat("FPC","252633",.12,.41)
textMat=mat("Screen print","afbacb",.14,.48)
dim=mat("Muted silkscreen","767883",.04,.5)
blue=mat("Sapphire","183591",.47,.15,.4)
green=mat("Lens aquamarine","277081",.69,.13,.29)
iris=mat("Lens pupil","040818",.4,.155,.38)
eye=mat("Coated objective","040a19",.38,.164,.25)
glint=mat("Coating flare","67a2d0",.51,.19,.18)
flash=mat("LED","ffedbc",.16,.22,.52)
tiny=mat("Trace label","b7bbc7",.25,.4)
screwGreen=mat("Securing compound","117a56",.22,.31)
def obj(name,data):
    o=b.data.objects.new(name,data);layer.objects.link(o);return o
def mesh(name,verts,faces,m,smooth=False):
    me=b.data.meshes.new(name)
    me.from_pydata(verts,[],faces); me.update()
    o=obj(name,me); me.materials.append(m)
    if smooth:
        for p in me.polygons: p.use_smooth=True
    return o
def bev(o,r,segments=3,limit=.24):
    if not r:return o
    op=o.modifiers.new("Edge radius","BEVEL")
    op.width=r;op.segments=segments;op.limit_method="ANGLE";op.angle_limit=limit;op.harden_normals=True
    wn=o.modifiers.new("Face normals","WEIGHTED_NORMAL");wn.keep_sharp=True
    return o
def chamfer(w,h,r,N=12):
    r=min(r,w/2-.0001,h/2-.0001)
    if r<=0:return [(w/2,h/2),(-w/2,h/2),(-w/2,-h/2),(w/2,-h/2)]
    pts=[]
    for i,(u,v) in enumerate([(1,1),(-1,1),(-1,-1),(1,-1)]):
        for j in range(N+1):
            a=pi*.5*(i+j/N)
            pts.append(((w/2-r)*u+r*cos(a),(h/2-r)*v+r*sin(a)))
    return pts
def circle(r,n=72):
    return [(cos(2*pi*i/n)*r,sin(2*pi*i/n)*r) for i in range(n)]
def connect(k0,k1,n):
    return [(k0+i,k0+(i+1)%n,k1+(i+1)%n,k1+i) for i in range(n)]
def solid(name,p,z,h,m,e=0,smo=False):
    N=len(p)
    if sum(a[0]*b[1]-a[1]*b[0] for a,b in zip(p,p[1:]+p[:1]))<0:p=p[::-1]
    vs=[(x,y,Z) for Z in [z-h/2,z+h/2] for x,y in p]
    fs=connect(0,N,N)+[tuple(reversed(range(N))),tuple(range(N,2*N))]
    o=mesh(name,vs,fs,m)
    if smo:
        for f in o.data.polygons[:-2]:f.use_smooth=True
    return bev(o,e)
def box(name,x,y,z,w,h,d,m,r=0,e=0,a=0,N=8):
    o=solid(name,chamfer(w,h,r,N),0,d,m,e,bool(r))
    o.location=(x,y,z);o.rotation_euler.z=radians(a);return o
def disc(name,x,y,z,r,d,m,e=0,n=52):
    o=solid(name,circle(r,n),0,d,m,e,True)
    o.location=(x,y,z);return o
def ring(name,x,y,z,ro,ri,d,m,N=72,e=0):
    vs=[];fs=[]
    for j,(r,Z) in enumerate([(ro,-d/2),(ro,d/2),(ri,d/2),(ri,-d/2)]):
        vs.extend((u,v,Z) for u,v in circle(r,N));fs+=connect(j*N,((j+1)%4)*N,N)
    o=mesh(name,vs,fs,m)
    for i,f in enumerate(o.data.polygons):f.use_smooth=i//N in [0,2]
    o.location=(x,y,z);return bev(o,e)
def loft(name,profile,m,N=18):
    vs=[];fs=[];n=4*(N+1)
    for k,(w,h,r,z) in enumerate(profile):
        vs.extend((u,v,z) for u,v in chamfer(w,h,r,N))
        if k:fs+=connect((k-1)*n,k*n,n)
    k=len(vs)-n;fs.extend([tuple(reversed(range(n))),tuple(range(k,k+n))])
    o=mesh(name,vs,fs,m,True)
    for p in o.data.polygons[-2:]:p.use_smooth=False
    return o
def subtract(o,c):
    op=o.modifiers.new('Precision aperture','BOOLEAN');op.operation='DIFFERENCE';op.solver='EXACT';op.object=c
    b.context.view_layer.objects.active=o
    if len(o.modifiers)>1:
        b.ops.object.modifier_move_to_index(modifier=op.name,index=0)
    b.ops.object.modifier_apply(modifier=op.name)
    b.data.objects.remove(c,do_unlink=True)
def stroke(name,pts,z,r,m,loop=False):
    curve=b.data.curves.new(name,'CURVE')
    curve.dimensions='3D';curve.resolution_u=1;curve.bevel_depth=r;curve.bevel_resolution=2
    sp=curve.splines.new('POLY');sp.points.add(len(pts)-1)
    for pt,p in zip(sp.points,pts):pt.co=(p[0],p[1],p[2] if len(p)>2 else z,1)
    sp.use_cyclic_u=loop;curve.materials.append(m)
    return obj(name,curve)
fontFile=b.data.fonts.load('C:/Windows/Fonts/arial.ttf')
def lettering(s,x,y,z,size,m,angle=0,space=1):
    curve=b.data.curves.new("Type","FONT");curve.font=fontFile;curve.body=s
    curve.size=size;curve.space_character=space;curve.align_x='CENTER';curve.align_y='CENTER'
    curve.materials.append(m)
    o=obj(s,curve);o.location=(x,y,z);o.rotation_euler.z=radians(angle)
    return o
def dotgrid(x,y,z,nx,ny,gap,r,m,odd=False):
    vs=[];fs=[]
    ref=circle(r,8)
    for i in range(nx):
        for j in range(ny):
            if odd and ((i+j)%2==0):continue
            k=len(vs); vs.extend((x+gap*i+u,y+gap*j+v,z) for u,v in ref);fs.append(tuple(range(k,k+8)))
    return mesh("Dot matrix",vs,fs,m)
def screw(x,y,z,r=1.13,colour=tin):
    ring('Boss',x,y,z-.05,r*1.17,r*.98,.1,black,N=24)
    disc('Torx head',x,y,z,r,.15,colour,.044,28)
    angle=rng.randint(0,90)
    for n in [0,90]:box("Slot",x,y,z+.077,1.30*r,.26*r,.007,ink,.05,0,angle+n,N=2)
def side(o):
    o.rotation_euler.x=pi/2;return o
# dimensional centre and contour of the back camera, shared between components
W,L=76.8,165.30
CY=58.25
def optical_shape(off=0):
    # Circular profile with flat top and bottom and small tangent corner arcs.
    R=17.12+off; A=11.36+off; br=3.0+off
    cx=sqrt((R-br)**2-(A-br)**2);cy=A-br;theta=math.atan2(cy,cx)
    right=[]
    for i in range(10):
        a=-pi/2+(pi/2-theta)*i/10
        right.append((cx+br*cos(a),-cy+br*sin(a)))
    for i in range(41):
        a=-theta+2*theta*i/40
        right.append((R*cos(a),R*sin(a)))
    for i in range(1,11):
        a=theta+(pi/2-theta)*i/10
        right.append((cx+br*cos(a),cy+br*sin(a)))
    return [(x,y+CY) for x,y in right+[(-x,-y) for x,y in right]]
def optical(name,z,h,m,off=0,e=0):
    return solid(name,optical_shape(off),z,h,m,e,True)

# Frame, speaker grille, jack and Type C seen from the back.
loft("Glass",[(73.9,162.6,8.34,0),(75.2,163.6,8.7,.35),(75.45,164.1,8.8,.72),(75.55,164.2,8.87,1.08)],glass)
box("Gasket",0,0,1.08,75.2,164.23,.47,black,8.8,.12)
rim=loft("Sidewall",[(75.24,163.95,8.61,1.17),(76.10,164.82,8.91,1.45),(76.62,165.22,9.12,1.93),(W,L,9.2,2.4),(W,L,9.2,5.68),(76.69,165.22,9.16,6.35),(76.32,164.88,9.04,6.85),(75.8,164.30,8.95,7.10)],body)
# actual cutouts through edge
ports=[(0,9.55,3.54,1.74,4.14),(21.64,4.33,4.33,2.16,4.11),(-9.78,.96,.96,.48,4.17)]
ports+= [(-14.6-2.55*i,1.66,1.66,.82,4.14) for i in range(6)]
for i,(x,w,h,r,z) in enumerate(ports):
    sub=side(box('Bore',x,-82.46,z,w,h,4,ink,r))
    subtract(rim,sub)
    side(box("Aperture",x,-81.12,z,w+.14,h+.14,.3,ink,r))
    if i==0:
        side(box('Connector',x,-81.64,z,8.50,2.87,.12,trim,1.39))
        side(box('Recess',x,-81.71,z,8.13,2.55,.08,ink,1.27))
        side(box('USB-C tongue',x,-81.99,z,6.62,.68,.44,plastic,.28,.05))
        for j in range(12):side(box("Pins",x-2.75+j*.5,-82.09,z+.34,.19,.04,.16,gold))
    if i==1:side(ring('Jack collar',x,-82.30,z,2.1,1.79,.32,trim,e=.034))
    if i>2:
        for j in (-1,0,1):side(box('Grille mesh',x+j*.37,-81.54,z,.082,1.68,.04,wire))
bev(rim,.074,3,.44)
for x,w in [(-14,1.2),(0,1.4),(14,1.25)]:
    o=disc('IR and receiver',x,82.64,4.1,w,.17,glass,.04);side(o)
# Screen gasket and button treatment
subtract(rim,box("Inset",0,0,7.2,74.55,162.9,3.8,ink,8.19))
for sign,y,l,th in [(1,40.5,31,3.07),(-1,41.2,21.1,3.14),(-1,13.2,14.7,3.45)]:
    for depth,ln,dz,m in [(38.4,l+1.1,th+.45,black),(38.53,l+.38,th+.04,trim),(38.60,l,th,body if y!=13.2 else glassEdge)]:
        o=box('Side key' if sign==-1 else 'Dual SIM',depth*sign,y,4.23,dz,ln,.21,m,1.27,.065)
        o.rotation_euler.y=pi/2
o=disc('Ejector',38.725,27.23,4.23,.52,.094,ink,.02);o.rotation_euler.y=pi/2
interior=collection("04 Internal components")
layer=interior
box("Internal chassis",0,0,7.11,74.35,162.9,.26,black,8.42,.09)
box("Reflective lip",0,0,7.28,73.75,162.24,.18,silver,8.42,.07)
box("Seal",0,0,7.38,72.93,161.38,.22,plastic,7.98,.08)
for sign in [-1,1]:
    for j in range(14):box('Mounting tab',sign*35.2,-52+6.04*j,7.57,1.03,3.4,.36,tin if j%3==0 else black,.18,.07)
    stroke('Coax',[(sign*32.3,-62),(sign*34.77,-55),(sign*34.77,29),(sign*33.1,31.8)],7.89,.38,ink if sign>0 else trim)
# Rear panel with continuous curved flanks, centre stripe and translucent foil print
layer=lid
cover=loft("Back shell",[(75.42,164.1,8.96,7.14),(75.5,164.18,8.96,7.42),(75.32,164.00,9.08,7.68),(74.2,163.58,9.15,8.00),(71.4,162.98,9.02,8.39),(67.5,162.23,8.84,8.84),(62.2,161.3,8.48,9.19),(57.82,160.55,8.04,9.36),(54.5,159.42,7.91,9.40)],shell,24)
subtract(cover,loft("Underside",[(74.2,163.,8.39,5.50),(74.,162.9,8.44,7.44),(71.4,162.1,8.39,7.9),(67.2,161.4,8.21,8.23),(61.4,160.3,8.02,8.59),(54.,158.9,7.63,8.865)],ink,24))
subtract(cover,optical('Hole',9,8,ink,.19))
bev(cover,.06,3,.45)
# Use procedural central stripe; natural recording of fine diagonal print under the coat
def stripe_material():
    n=shell.node_tree.nodes; link=shell.node_tree.links.new
    t=n.new('ShaderNodeTexCoord');sep=n.new('ShaderNodeSeparateXYZ')
    link(t.outputs['Object'],sep.inputs[0])
    def mathnode(op,x,y=0):
        v=n.new('ShaderNodeMath');v.operation=op
        for i,k in enumerate([x,y]):
            if isinstance(k,(int,float)):v.inputs[i].default_value=k
            else:link(k,v.inputs[i])
        return v.outputs[0]
    def blend(f,x,y):
        m=n.new('ShaderNodeMixRGB')
        for i,k in enumerate([f,x,y]):
            if isinstance(k,str):m.inputs[i].default_value=rgba(k)
            else:link(k,m.inputs[i])
        return m.outputs[0]
    sx,sy=sep.outputs[0],sep.outputs[1]
    sel=mathnode('LESS_THAN',mathnode('ABSOLUTE',sx),19.15)
    angle=mathnode('MULTIPLY',mathnode('SUBTRACT',sx,sy),13.3)
    ribs=mathnode('ADD',mathnode('MULTIPLY',mathnode('SINE',angle),.5),.5)
    stripe=blend(ribs,'19182b','454160')
    color=blend(sel,'767595',stripe)
    p=n['Principled BSDF']
    link(color,p.inputs['Base Color'])
    link(mathnode('ADD',.205,mathnode('MULTIPLY',sel,-.035)),p.inputs['Roughness'])
stripe_material()
badge=disc("Camera surround",0,CY,9.421,18.64,.04,glassEdge,0,168)
subtract(badge,optical('Hole',9,8,ink,.21))
stroke('Inner cut diamond rim',optical_shape(.225),9.46,.06,trim,True)
def type_arc(s,top=True):
    for i,letter in enumerate(s):
        a=(i-(len(s)-1)/2)*.052
        x=15.28*sin(a);y=CY+15.28*cos(a)*(1 if top else -1)
        if letter!=' ': lettering(letter,x,y,9.455,1.30,tiny, -math.degrees(a)*(1 if top else -1))
type_arc('48MP AI SUPER CAMERA')
type_arc('DESIGNED BY POCO',False)
foil=mat("Iridescent POCO","f7e5ff",.52,.245,.21)
bs=foil.node_tree.nodes["Principled BSDF"]
for port,val in [('Thin Film Thickness',470.),('Thin Film IOR',1.45)]:
    if port in bs.inputs:bs.inputs[port].default_value=val
# Original closed-outline vector wordmark, aligned to the long axis.
def markpoly(points,y):
    return [(-v,y+u) for u,v in points]
def glyph_outline(idx,pts):
    stroke("Foil",markpoly(pts,-57.42+idx*11.51),9.495,.146,foil,True)
def arc2(x,y,r,A,B,steps=9):
    return [(x+cos(radians(A+(B-A)*j/steps))*r,y+sin(radians(A+(B-A)*j/steps))*r) for j in range(steps+1)]
glyph_outline(0,[(-4.76,-6.42),(-4.76,6.42),*arc2(.6,2.54,3.88,90,0),(4.48,1.62),*arc2(.60,1.62,3.88,0,-90),(-1.9,-2.26),(-1.9,-6.42)])
glyph_outline(0,[(-1.9,.14),(-1.9,4.04),*arc2(.18,2.5,1.54,90,0),*arc2(.18,1.68,1.54,0,-90)])
for i in [1,3]:
    glyph_outline(i,chamfer(9.74,13.18,4.4))
    glyph_outline(i,chamfer(4.22,8.58,2.07))
glyph_outline(2,[*arc2(-.04,2,4.56,0,180),*arc2(-.04,-2,4.56,180,360),*arc2(-.04,-2.34,1.86,360,180),*arc2(-.04,2.34,1.86,180,0)])
layer=base
# Camera glass & four objectives. NFC panel slides over the same projected shape.
optical('Camera gasket',8.55,2.05,ink,0,.115)
optical('Titanium ferrule',10.22,2.13,trim,-.065,.124)
optical('Bevel',10.57,1.60,glassEdge,-.31,.10)
optical('Sapphire protector',11.24,.34,glass,-.79,.14)
stroke('Chamfer',optical_shape(-.57),11.38,.038,chrome,True)
def lens(x,y,R,main=False):
    for i,(r,m) in enumerate([(1,black),(.927,body if main else trim),(.87,iris),(.802,glassEdge),(.756,ink),(.68,blue),(.63,glass),(.52,green),(.49,eye),(.38,glass),(.26,iris)]):
        if main and i==1:m=glassEdge
        disc('Asphere',x,y,11.418+i*.014,R*r,.019,m,0,64)
    for i in range(4):ring("Fresnel",x,y,11.565,R*(.66+i*.049),R*(.66+i*.049)-.024,.012,glassEdge,64)
    for dx,dy,k,m in [(.15,-.21,.14,blue),(-.11,.22,.099,glint),(-.18,.27,.028,textMat),(.055,-.095,.055,green),(.06,-.07,.022,flash)]:
        disc("Lens glint",x+dx*R,y+dy*R,11.58,k*R,.03,m,0,16)
for x,y in [(10.58,5.33),(-10.58,-5.33),(10.58,-5.33)]:
    lens(x,CY+y,3.38)
disc("Centre bezel",0,CY,11.417,6.24,.008,glassEdge)
for i in range(9):ring("Turned grooves",0,CY,11.43,4.2+i*.23,4.25+i*.23,.01,glass,90)
lens(0,CY,4.15,True)
for i,(r,m) in enumerate([(3.2,ink),(2.65,chrome),(2.29,textMat),(1.83,flash)]):
    disc("Dual flash",-10.58,CY+5.33,11.43+i*.045,r,.05,m,.012)
dotgrid(-11.48,CY+4.43,11.604,8,8,.254,.076,silver)

layer=interior
# Frame at 01:06 is our guide to the motherboard. Coordinates in its landscape projection.
def coord(s,t):return ((t-236)*.23445,(s-422)*.23445)
def projection(name,arr,z,h,m,e=0):
    return solid(name,[coord(u,v) for u,v in arr],z,h,m,e)
pcb=projection('Logic board',[(547,100),(560,87),(735,87),(751,94),(760,107),(760,357),(750,372),(739,380),(560,380),(548,367),(548,343),(558,341),(558,283),(549,280),(549,191),(559,189),(559,161),(548,160)],7.73,.41,board,.1)
shields=[
[(556,131),(575,94),(664,94),(676,102),(720,102),(723,110),(723,144),(718,149),(699,149),(689,134),(667,134),(655,155),(620,158),(606,198),(599,193),(599,168),(586,159),(556,159)],
[(582,303),(599,303),(605,289),(616,289),(628,310),(655,310),(655,338),(645,343),(645,363),(637,373),(596,373),(581,362)],
[(696,315),(729,315),(729,347),(719,355),(696,355)],
[(725,168),(741,166),(755,177),(755,206),(749,217),(730,218),(724,210)]]
for k,arr in enumerate(shields):
    coords=[coord(*p) for p in arr]
    stroke("Shield seam",coords,8.068,.235,tin,True)
    solid("RF screening",coords,8.075,.471,silver,.145)
    if k==1:dotgrid(17,39,8.313,14,10,.88,.133,tin,True)
    if k==0:
        projection('Heat spreader',[(562,133),(577,99),(659,99),(681,109),(686,127),(665,129),(650,151),(563,151)],8.32,.03,mat('RF foil','c7977e',.70,.404))
        dotgrid(-28.5,35.9,8.34,11,18,.84,.098,copper,True)
# Micro-components, routed board traces, mounting rings and gold pads, grouped by function
def chip(x,y,w,h,z=8.09):
    box("Die",x,y,z,w,h,.28,die,.095,.037,N=3)
    for i in [-1,1]:
        count=int(w/.41)
        for k in range(count):
            box('Bond',x-w/2+.24+k*.41,y+i*(h/2+.02),z-.038,.17,.22,.11,tin)
    if w>3:
        disc("Index",x-w*.36,y+h*.32,z+.143,.14,.012,dim,n=12)
        for i in range(3):box('Etched id',x,y-.43+i*.39,z+.141,w*rng.uniform(.36,.6),.132,.012,dim)
for u,v,w,h in [(745,244,6.52,6.45),(744,276,2.1,4.78),(559,254,5.55,3.8),(571,204,3.15,3.33),(583,275,2.6,4.7),(742,310,2.81,2.95),(552,178,4.72,2.72),(704,370,1.43,2.85),(611,146,3.19,3.21)]:
    chip(*coord(u,v),w,h,8.10)
for k,(u,v,n,m) in enumerate([(729,114,4,5),(603,92,1,7),(588,170,3,4),(596,226,3,7),(585,247,3,3),(723,275,4,3),(670,341,3,3),(741,338,2,4),(562,310,1,6),(729,149,2,2),(557,277,3,2),(676,360,3,4),(711,307,3,3),(547,204,3,2),(558,357,2,4)]):
    x,y=coord(u,v)
    for a in range(n):
        for j in range(m):
            if rng.random()<.08:continue
            u1=x+a*1.41;v1=y+j*.84
            col=rng.choice([wire,black,strap,tin,copper,gold])
            box('Capacitor',u1,v1,8.03,1.04,.47,.16,col)
            for i in (-1,1):box('Solder',u1+i*.485,v1,8.03,.22,.50,.19,silver)
for u,v in [(555,103),(559,221),(584,241),(558,352),(667,149),(664,319),(738,103),(738,147),(737,293),(746,365),(602,202)]:
    x,y=coord(u,v)
    disc("Thru-hole",x,y,8.24,1.36,.16,black,.03,24)
    ring("Gold plated boss",x,y,8.34,1.42,.97,.17,gold,32,.026)
for i in range(5):
    x,y=coord(564+i*30,88)
    box('Antenna spring',x,y,8.08,.88,2.44,.34,gold,.19,.09,N=4)
for i in range(14):
    x,y=coord(551+i*14.75,376)
    disc("Pad",x,y,8.03,.235,.11,gold,n=12)
# Small pad clusters where the two flex connectors meet the PCB.
for u,v,dx,dy in [(596,216,3,7),(588,255,1,7),(730,123,1,11),(579,345,1,4),(717,366,3,8),(699,101,2,12),(734,275,2,8),(604,380,1,11),(690,373,1,7)]:
    x,y=coord(u,v)
    for i in range(dx):
        for j in range(dy):
            x1,y1=x+i*.8,y+j*.59
            if (i+j)%3:box("Resistor",x1,y1,8.18,.54,.27,.12,tin if j%2 else wire)
            else:disc("Pad",x1,y1,8.175,.18,.1,gold,0,10)
for x,y in [(26,57),(-22,46),(22,74),(-6,77)]:dotgrid(x,y,8.36,5,4,.34,.101,dim,True)
# BN57 and wrap. The main cable lies above the cell and turns at the upper socket.
box('Battery well',0,-15.86,7.53,68.06,89.37,.35,ink,1.26,.08)
box('Li-ion pack',0,-15.73,7.76,65.6,86.24,.52,film,1.58,.22)
box('Li-ion seam',0,-15.90,7.974,63.89,85.6,.15,strap,.55,.06)
box('Battery label',0,-15.70,8.051,62.63,84.22,.025,film,.49)
box('Cell side',-27.96,-15.07,8.082,8.52,82.08,.047,dim,.71)
for i in range(21):box("Foil notch",-27.9,-53.44+i*3.79,8.111,5.85,2.05,.021,strap,.09)
lettering('mi',-19.32,14.4,8.089,7.26,dim,90)
lettering('Model  BN57',-19.42,1.2,8.09,1.68,dim,90)
lettering('5160 mAh     3.87 V     Li-ion',-16.5,3.3,8.090,1.38,dim,90)
for j in range(11):
    for k in range(5):
        d=rng.uniform(3.43,6.21)
        x=-21.0+j*1.31;y=-19.5+k*6.92
        box('Specification',x,y,8.091,.64,d,.015,dim)
        for n in range(4):box('Type',x,y+d*rng.uniform(-.45,.45),8.104,.72,.125,.01,film)
lettering('CE  EAC',-20.12,-26.91,8.096,4.25,dim,90)
lettering('Li-ion',-10.14,-34.55,8.096,2.94,dim,90)
for i in range(15):
    for j in range(15):
        if rng.random()>.48:box("Cell matrix",-14+i*.39,-51+j*.39,8.086,.375,.375,.02,dim)
for j in range(5):
    box("Etched line",-6.2+j*.64,-48,8.096,.28,6.6,.02,dim)
# Subtle marks, printed lines, readable at 2x.
for i in range(3):
    stroke("Cell geometry",[(-16+i*2.35,-28),(-16+i*2.35,-32),(-14.35+i*2.35,-32),(-14.35+i*2.35,-28)],8.125,.068,dim,True)
lettering("Rechargeable lithium-ion battery",-4.55,-4.,8.12,1.1,dim,90)
lettering("BN57    5160 mAh",-2.67,-4.,8.12,1.39,dim,90)
for i in range(9):box("Battery seal tick",-1.36,-18.95+4.03*i,8.118,.17,3.8,.01,dim)
for i in range(5):box("Battery tab",26.55,-25+.59*i,8.277,3,.32,.017,wire)
# Orange pull tab with dotted risers is directly above the right edge of the battery
box("Pull tab",25.73,-16.1,8.154,12.58,79.8,.144,amber,.62,.047)
dotgrid(20.96,-54.4,8.23,7,48,1.60,.31,amber2,True)
box("Print",28.49,-21.32,8.24,3.6,30,.002,amber2,.22)
for index,y in enumerate([20.,11.,4.,-49.]):
    stroke("Battery mark",[(25.5,y+2.04),(23.77,y-1.42),(27.23,y-1.42)],8.27,.094,textMat,True)
    lettering('!' if index==0 else 'B',25.5,y-.23,8.275,1.35,textMat)
cpath=[(169,267),(188,245),(500,245),(540,282),(540,333),(498,333),(453,312),(169,312)]
projection("Main FPC",cpath,8.31,.139,strap,.055)
for j in range(12):
    sy=248+j*4.6
    stroke("FPC trace",[coord(205,sy),coord(471,sy),coord(510,sy+22),coord(537,sy+22)],8.383,.023,die)
box("Flex",17.25,29.03,8.309,10.45,5.66,.14,amber,.24)
for k in range(21):box("Flex contact",12.48+k*.474,29.3,8.383,.214,5.5,.015,gold)
box("Retention",17.25,33.26,8.284,10.69,4.24,.42,ink,.42,.099)
box("Socket",17.25,33.08,8.51,10.1,3.8,.17,silver,.27,.055)
lettering('MB',12.15,20.69,8.408,2.28,textMat,-90,1.19)
lettering('MAIN  FPC  MDA',10,-14.94,8.412,1.51,textMat,90,1.11)
lettering('SUB',11.52,-56.76,8.415,1.25,textMat,-90)
solid("Direction",[(6,-23),(7.5,-23),(7.5,-11),(8.44,-11),(6.75,-8.25),(5.05,-11),(6,-11)],8.395,.015,textMat)
for k in range(5):
    stroke("Side keys flex",[(-34.3,2+k*.42,7.95),(-30.8,2+k*.42,8.22),(-19.1,19+k*.42,8.245),(-19.1,26+k*.42,8.28),(-17.7,30+k*.42,8.355)],0,.265,copper if k%2 else amber)
box('Speaker module',0,-69.15,7.975,68.38,19.65,.915,plastic,3.76,.28,N=14)
box("Grille seam",0,-69.53,8.45,64.51,16.08,.16,strap,2.48,.065)
box("Speaker",0,-69.72,8.545,61.89,14.74,.092,plastic,1.89,.033)
box("Foil",12,-59.457,8.37,11.44,2.27,.177,copper,.21,.057)
box('Acoustic mesh',-1,-77.43,8.60,17.1,1.77,.14,silver,.17,.055)
for i in range(12):box("Acoustic mesh holes",-8.1+i*1.34,-77.65,8.68,.64,.71,.002,wire)
for x,y in [(-30,-72.9),(-30,-62.8),(-7,-72.7),(10,-63.9),(29.98,-72.5),(24.8,-61.97)]:screw(x,y,8.667,.96)
for x,y,m in [(0,-63,amber),(-7,-67,blue)]:
    disc("Sticker",x,y,8.612,1.33,.012,m,n=24)
    lettering('17C',x,y,8.627,.789,textMat,90)
lettering('SUB  A',6.5,-66.18,8.623,1.9,dim,90)
# Detachable cover over the main board and its graphite tape. Hidden in board detail.
layer=nfc
pad=box("NFC carrier",0,55.3,8.91,68.12,47.55,.492,plastic,5.23)
subtract(pad,optical('PCB cover hole',9,8,ink,.47))
bev(pad,.112,3)
for j in range(5):
    stroke("Antenna",optical_shape(1.7+j*.52),9.16,.135,strap,True)
for x,y in [(-31,34),(-29,76),(-21,45),(30,35),(22,49),(31,76),(-21,71),(22,69),(5,34),(0,78)]:screw(x,y,9.206,.81,die)
lettering('NFC   V01',0,39.12,9.18,1.92,dim)
solid("Graphite panel",[(-22,33),(-22,3),(17,3),(17,16),(22,21),(22,33)],8.861,.075,graphite)

layer=studio
def light(name,position,focus,w,h,watts,c):
    data=b.data.lights.new(name,'AREA');data.energy=watts;data.color=c
    data.shape='RECTANGLE';data.size=w;data.size_y=h
    o=obj(name,data);o.location=position
    o.rotation_euler=(Vector(focus)-Vector(position)).to_track_quat('-Z','Y').to_euler()
    return o
light("Key softbox",(-95,-60,178),(0,14,0),76,148,138000,(.975,.953,1))
light("Port strip",(-102,-179,-91),(0,-79,4),162,12,87000,(.77,.84,1))
light("Side strip",(162,114,-64),(33,0,3),145,21,79900,(.825,.80,1))
light("PCB wash",(-12,39,135),(14,56,8),73,30,30600,(1,.9,.755))
light("Rim blue",(-134,5,85),(0,0,9),16,218,162000,(.335,.458,1))
light("White strip",(146,18,62),(0,0,7),14,194,157000,(.896,.921,1))
light("Flank",(66,-119,19),(10,-48,5),87,13,39000,(.62,.65,1))
light("Ceiling",(-138,97,103),(-22,5,39),27,140,76100,(.395,.325,1))
light("Orchid flag",(-234,144,157),(-18,10,40),34,179,187000,(.54,.19,1))
light("Edge white",(-18,-171,20),(0,-55,4),116,7,64000,(.97,.94,1))
light("Rear control",(185,84,38),(33,0,4),26,164,57300,(.47,.38,1))
light("Violet edge",(25,134,41),(0,18,32),206,18,111000,(.67,.18,1))
light("White bounce",(115,-138,-77),(10,-62,0),116,11,102000,(1,.914,.875))
light("Cyan",(31,109,128),(-4,-5,50),7,100,62000,(.32,.68,1))
light("Cold edge",(-115,2,-16),(-16,0,6),24,120,76000,(.39,.53,.98))
D=b.data.cameras.new("Product orthographic")
cam=obj('Studio',D);D.type='ORTHO'
D.ortho_scale=float(os.getenv('SCALE',185));D.clip_end=1600
S.camera=cam
EL=radians(float(os.getenv('EL',32.8)));AZ=radians(float(os.getenv('AZ',46.5)))
gap=float(os.getenv('GAP',58))
def pointcamera(el,az,x=0,y=0,z=5.+gap/2):
    target=Vector((x,y,z))
    offset=Vector((sin(az)*cos(el),-cos(az)*cos(el),sin(el)))*720
    cam.location=target+offset;cam.rotation_euler=(-offset).to_track_quat('-Z','Y').to_euler()
pointcamera(EL,AZ)
def move(col,dz):
    for o in col.objects:o.location.z+=dz
move(interior,-1.23);move(nfc,-1.23)
def place(opening):
    move(lid,opening);move(nfc,opening*.42)
def one(mode):
    interior.hide_render=mode in ["lid","nfc"]
    base.hide_render=mode in ['lid','nfc']
    lid.hide_render=mode in ['base','nfc','board','detail']
    nfc.hide_render=mode not in ['full','nfc','closed','assembled']
    dz=gap if mode in ('full','lid','open','nfc','draft') else 0
    if mode=='board':pointcamera(radians(88),radians(90),0,0,0)
    if mode=='detail':
        D.ortho_scale=171
        S.render.resolution_y=S.render.resolution_x//2
        pointcamera(radians(89.98),radians(90),0,0,0)
    place(dz)
    if os.getenv('SAVE') and mode=='full':
        b.ops.wm.save_as_mainfile(filepath=str(Path('art/poco-x3-pro.blend').resolve()),compress=True)
    file=Path('renders')/(os.getenv('PRE','m1')+'-'+mode+'.png')
    S.render.filepath=str(file.resolve())
    print('render',file,len(b.data.objects),'offset%',round(cos(EL)*gap/D.ortho_scale*100,4),flush=True)
    b.ops.render.render(write_still=True)
    place(-dz)
    D.ortho_scale=float(os.getenv('SCALE',185))
    S.render.resolution_y=round(S.render.resolution_x*.94 / 2)*2
    pointcamera(EL,AZ)
for view in sys.argv[1:] or ['open']:one(view)
