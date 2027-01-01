"""GSMXAR group insignia. One set of contours for Qt, Windows icons and the 3D engraving.
The coordinates describe the original square reference in screen-space units.
"""
from functools import lru_cache
from math import cos, sin, tau

ORIGIN = (131.25, 136.5)
WIDTH, HEIGHT = 390.5, 379.7
CENTER = (444.35, 451.45)


def cubic(path, a, b, end, steps=20):
    x, y = path[-1]
    for i in range(1, steps+1):
        t = i / steps
        u = 1-t
        path.append((x*u**3 + 3*a[0]*t*u**2 + 3*b[0]*t*t*u + end[0]*t**3,
                     y*u**3 + 3*a[1]*t*u**2 + 3*b[1]*t*t*u + end[1]*t**3))


def cog():
    # Eight short, slightly tapered teeth with rounded shoulders and a through hole.
    tooth = [(-14.65,-47.18), (-11.89,-62.12)]
    cubic(tooth,(-11.56,-63.9),(-10.44,-64.75),(-8.66,-64.75),4)
    tooth.append((8.66,-64.75))
    cubic(tooth,(10.44,-64.75),(11.56,-63.9),(11.89,-62.12),4)
    tooth.append((14.65,-47.18))
    cubic(tooth,(17.68,-46.25),(20.28,-45.14),(23.00,-43.72),5)
    x, y = CENTER
    edge = []
    for i in range(8):
        c, s = cos(tau*i/8), sin(tau*i/8)
        edge.extend((x+px*c-py*s, y+px*s+py*c) for px,py in tooth[:-1])
    hole = [(x+28.85*cos(tau*i/72), y-28.85*sin(tau*i/72)) for i in range(72)]
    return edge, hole


@lru_cache(maxsize=1)
def contours():
    body = [(427.60,136.50),(390.04,208.65),(252.25,208.65)]
    cubic(body,(224.35,208.65),(202.49,230.70),(202.49,258.45))
    body.append((202.49,381.54))
    cubic(body,(202.49,409.16),(224.42,431.24),(252.31,431.24))
    body.append((378.70,431.24))
    cubic(body,(373.03,433.05),(370.00,437.65),(370.00,444.64),9)
    body.append((370.00,459.56))
    cubic(body,(370.00,467.26),(374.18,471.97),(381.79,473.52),9)
    body.extend([(386.89,474.68),(383.75,481.18)])
    cubic(body,(380.66,487.50),(381.92,492.22),(386.17,497.49),9)
    body.extend([(391.10,503.22),(243.20,503.22)])
    cubic(body,(181.10,503.22),(131.25,452.23),(131.25,390.87),32)
    body.append((131.25,249.35))
    cubic(body,(131.25,187.03),(181.56,136.50),(243.92,136.50),32)
    bar = [(220.30,370.95),(330.73,280.30),(502.26,280.30),(502.26,404.02),(491.58,393.51)]
    cubic(bar,(486.32,388.38),(481.03,387.80),(474.69,390.97),9)
    bar.extend([(468.05,394.39),(466.60,388.13)])
    cubic(bar,(464.97,381.14),(460.18,377.60),(453.42,377.60),9)
    bar.extend([(430.94,377.60),(430.94,349.07),(347.10,349.07)])
    stripe_a = [(443.24,136.50),(474.72,136.50),(437.19,208.65),(405.72,208.65)]
    stripe_b = [(490.33,136.50),(521.75,136.50),(484.24,208.65),(452.83,208.65)]
    return tuple(tuple((x-ORIGIN[0], y-ORIGIN[1]) for x,y in loop)
                 for loop in (body,stripe_a,stripe_b,bar,*cog()))
