"""Known-map demonstration path only; never exposed to uploaded controllers."""
import math
import numpy as np


def wrap(angle):
    return (angle+math.pi)%(2*math.pi)-math.pi


class DemoPath:
    def __init__(self,points,closed=True,bricks=(),speed_limit=4.,track_width=.155,launch=False):
        source=np.asarray(points,float)
        self.closed=closed
        source_s=np.r_[0.,np.cumsum(np.linalg.norm(np.diff(source,axis=0),axis=1))]
        self.base_length=float(source_s[-1])
        count=max(3,math.ceil(self.base_length/.01)+1)
        base_s=np.linspace(0,self.base_length,count)
        xy=np.c_[np.interp(base_s,source_s,source[:,0]),np.interp(base_s,source_s,source[:,1])]
        ds=base_s[1]-base_s[0]
        derivative=np.gradient(xy,ds,axis=0)
        tangent=derivative/np.maximum(np.linalg.norm(derivative,axis=1),1e-12)[:,None]
        normals=np.c_[-tangent[:,1],tangent[:,0]]
        self.avoidance=[]
        for brick in bricks:
            centre=np.asarray(brick['centre'],float)
            j=int(np.argmin(np.linalg.norm(xy-centre,axis=1)))
            signed=float((centre-xy[j])@normals[j])
            if abs(signed)>.36:continue
            distance=base_s-base_s[j]
            if closed:distance=(distance+self.base_length/2)%self.base_length-self.base_length/2
            offset=np.zeros(len(xy))
            # Full offset begins well before the front overhang reaches the brick,
            # and remains until its rear has cleared. The raised-cosine ramps areC1.
            enter=(distance>=-.85)&(distance<-.4)
            offset[enter]=.5-.5*np.cos(math.pi*(distance[enter]+.85)/.45)
            offset[(distance>=-.4)&(distance<=.25)]=1
            leave=(distance>.25)&(distance<=.70)
            offset[leave]=.5+.5*np.cos(math.pi*(distance[leave]-.25)/.45)
            amount=-math.copysign(.075,signed)
            xy+=amount*offset[:,None]*normals
            self.avoidance.append(dict(id=brick.get('id','brick'),base_progress_m=float(base_s[j]),
                                       signed_offset_m=amount,full_offset_before_m=.4,full_offset_after_m=.25))
        self.points=xy
        self.ds=np.linalg.norm(np.diff(xy,axis=0),axis=1)
        self.s=np.r_[0.,np.cumsum(self.ds)];self.length=float(self.s[-1])
        deriv=np.gradient(xy,axis=0)
        heading=np.unwrap(np.arctan2(deriv[:,1],deriv[:,0]))
        # The known geometry has tangent-continuous joins; differencing its
        # unwrapped headings estimates curvature without adding steering truth.
        self.heading=heading
        curvature=np.gradient(heading,self.s)
        self.curvature=curvature
        self.speed_limit=float(speed_limit)
        cap=np.minimum(speed_limit, np.sqrt(2.2/np.maximum(abs(curvature),.001)))
        cap=np.minimum(cap,4./(1+track_width*abs(curvature)/2))
        if launch:cap=np.minimum(cap,.8)
        # Backward braking and forward acceleration envelopes are repeated to
        # cover the closed-route seam. Their units are m/s², not friction claims.
        for _ in range(3 if closed else 1):
            if closed:cap[-1]=min(cap[-1],cap[0])
            for i in range(len(cap)-2,-1,-1):cap[i]=min(cap[i],math.sqrt(cap[i+1]**2+2*4.5*self.ds[i]))
            for i in range(1,len(cap)):cap[i]=min(cap[i],math.sqrt(cap[i-1]**2+2*3.5*self.ds[i-1]))
            if closed:cap[0]=min(cap[0],cap[-1])
        self.speeds=cap

    def pose(self,progress):
        value=progress%self.length if self.closed else min(self.length,max(0,progress))
        return np.array([np.interp(value,self.s,self.points[:,i])for i in range(2)]),float(np.interp(value,self.s,self.heading))

    def locate(self,position,previous):
        # A bounded route window resolves circles and repeated crossing points.
        if self.closed:
            base=previous%self.length
            relative=(self.s-base+self.length/2)%self.length-self.length/2
            ids=np.flatnonzero((relative>=-.25)&(relative<=.8))
        else:
            relative=self.s-previous
            ids=np.flatnonzero((relative>=-.15)&(relative<=.7))
        if not len(ids):ids=np.arange(len(self.s))
        j=int(ids[np.argmin(np.linalg.norm(self.points[ids]-position,axis=1))])
        value=previous+float(relative[j])
        return max(0,value) if not self.closed else value

    def speed(self,progress,current_speed):
        # Anticipate the configured motor lag instead of arriving at a corner
        # with a straight-line command still in the wheel actuators.
        offsets=np.linspace(0,.12+.18*abs(current_speed),6)
        values=[]
        for delta in offsets:
            s=(progress+delta)%self.length if self.closed else min(self.length,progress+delta)
            values.append(float(np.interp(s,self.s,self.speeds)))
        return min(values)
