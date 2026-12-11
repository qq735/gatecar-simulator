"""Pinhole intersections with the upright solids of an open field."""
import math
import numpy as np


def foreground(track,origin,direction,floor_distance,pixels):
    ox,oy,oz=origin;dx,dy,dz=direction
    nearest=np.where(np.isfinite(floor_distance)&(floor_distance>0),floor_distance,np.inf)
    pixels=pixels.copy()
    def paint(distance,valid):
        nonlocal nearest,pixels
        hit=valid&np.isfinite(distance)&(distance>=0)&(distance<nearest)
        pixels=np.where(hit,240.,pixels);nearest=np.where(hit,distance,nearest)
    def cuboid(cx,cy,heading,length,width,z0,z1):
        cs,sn=math.cos(heading),math.sin(heading)
        origins=((ox-cx)*cs+(oy-cy)*sn,-(ox-cx)*sn+(oy-cy)*cs,oz)
        dirs=(dx*cs+dy*sn,-dx*sn+dy*cs,dz)
        lows=(-length/2,-width/2,z0);highs=(length/2,width/2,z1)
        near=np.full(pixels.shape,-np.inf);far=np.full(pixels.shape,np.inf);valid=np.ones(pixels.shape,dtype=bool)
        for o,d,low,high in zip(origins,dirs,lows,highs):
            parallel=abs(d)<1e-12
            with np.errstate(divide='ignore',invalid='ignore'):
                a=(low-o)/d;b=(high-o)/d
            valid&=~parallel|((o>=low)&(o<=high))
            near=np.maximum(near,np.where(parallel,-np.inf,np.minimum(a,b)))
            far=np.minimum(far,np.where(parallel,np.inf,np.maximum(a,b)))
        paint(np.maximum(0,near),valid&(far>=np.maximum(0,near)))
    for f in track.features:
        if f.get('collision_only'):continue
        cx,cy=f['centre'];heading=f.get('heading_rad',0)
        if f['kind']=='gate':
            n=(-math.sin(heading),math.cos(heading));width=f['width_m'];height=f['height_m']
            thickness=f.get('frame_thickness_m',.05)
            for side in (-1,1):
                cuboid(cx+side*(width/2+thickness/2)*n[0],cy+side*(width/2+thickness/2)*n[1],heading,thickness,thickness,0,height+thickness)
            cuboid(cx,cy,heading,thickness,width+2*thickness,height,height+thickness)
        elif f['kind'] in ('obstacle','brick'):
            height=f.get('height_m',.2)
            if 'radius_m' not in f:
                cuboid(cx,cy,heading,f.get('length_m',.24),f.get('width_m',.115),0,height)
                continue
            x,y=ox-cx,oy-cy;r=f['radius_m'];a=dx*dx+dy*dy;b=2*(x*dx+y*dy);c=x*x+y*y-r*r
            discriminant=b*b-4*a*c
            with np.errstate(divide='ignore',invalid='ignore'):
                root=np.sqrt(np.maximum(0,discriminant))
                for t in ((-b-root)/(2*a),(-b+root)/(2*a)):
                    z=oz+t*dz;paint(t,(discriminant>=0)&(z>=0)&(z<=height))
                top=(height-oz)/dz
            paint(top,(x+top*dx)**2+(y+top*dy)**2<=r*r)
    return pixels
