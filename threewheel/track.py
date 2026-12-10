"""Load the same metre-coordinate geometry used for the manufacturing artwork."""
from pathlib import Path
import hashlib,json,math
import numpy as np
from scipy.spatial import cKDTree
from shapely import contains_xy
from shapely.geometry import LineString,Polygon,Point
from shapely.ops import unary_union


class Track:
    def __init__(self,path):
        self.path=Path(path)
        raw=self.path.read_bytes();self.source_map_sha256=hashlib.sha256(raw).hexdigest()
        self.data=json.loads(raw.decode('utf-8-sig'))
        self._load_data(self.data)

    @classmethod
    def from_data(cls,data,*,name='plugin-track.json'):
        instance=cls.__new__(cls)
        instance.path=Path(name)
        raw=json.dumps(data,ensure_ascii=False,sort_keys=True).encode('utf-8')
        instance.source_map_sha256=hashlib.sha256(raw).hexdigest()
        instance._load_data(json.loads(raw))
        return instance

    def _load_data(self,data):
        self.data=data
        d=self.data
        if d.get('environment','track') not in ('track','open_field'):
            raise ValueError('未知场地环境类型')
        if d.get('units','m') not in ('m','metre','meter'):
            raise ValueError('仿真地图必须使用米单位；不能把毫米坐标直接导入。')
        self.width=float(d.get('road_width_m',d.get('road_width',.45)))
        if not math.isfinite(self.width) or not .2<=self.width<=1.5:
            raise ValueError('道路宽度须为 0.2–1.5 米')
        route=d.get('route',{})
        points=route.get('points',[]) if isinstance(route,dict) else route
        if not points:points=d.get('points',[])
        if not points:
            points=[]
            for p in d.get('primitives',[]):
                if p['kind']=='line':
                    a,b=np.asarray(p['a']),np.asarray(p['b'])
                    ps=np.linspace(a,b,max(2,math.ceil(np.linalg.norm(b-a)/.012)+1))
                else:
                    a,b=map(math.radians,[p['start_deg'],p['end_deg']])
                    t=np.linspace(a,b,max(3,math.ceil(abs(b-a)*p['radius']/.012)+1))
                    ps=np.asarray(p['centre'])+p['radius']*np.c_[np.cos(t),np.sin(t)]
                for xy in ps:
                    if not points or np.linalg.norm(np.asarray(points[-1])-xy)>1e-7:points.append(list(map(float,xy)))
        self.points=np.asarray(points,dtype=float)
        if self.points.ndim!=2 or self.points.shape[1]!=2 or len(self.points)<3 or not np.isfinite(self.points).all():
            raise ValueError('地图缺少有效route.points。')
        self.closed=bool(route.get('closed',True)) if isinstance(route,dict) else True
        if self.closed and np.linalg.norm(self.points[-1]-self.points[0])>1e-7:
            self.points=np.vstack([self.points,self.points[0]])
        self.ds=np.linalg.norm(np.diff(self.points,axis=0),axis=1)
        self.s=np.r_[0.,np.cumsum(self.ds)];self.length=float(self.s[-1])
        if not math.isfinite(self.length) or self.length<1:raise ValueError('赛道长度异常。')
        self.tree=cKDTree(self.points)
        room=d.get('room',{})
        self.room_vertices=room.get('vertices',[]) if isinstance(room,dict) else room
        if not self.room_vertices:
            lo=self.points.min(axis=0)-.5;hi=self.points.max(axis=0)+.5
            self.room_vertices=[[lo[0],lo[1]],[hi[0],lo[1]],[hi[0],hi[1]],[lo[0],hi[1]]]
        self.room=Polygon(self.room_vertices)
        if self.room.is_empty or not self.room.is_valid or not np.isfinite(np.asarray(self.room_vertices,dtype=float)).all():
            raise ValueError('房间边界必须是有效的有限坐标多边形')
        self.features=d.get('features',[])
        if not isinstance(self.features,list):raise ValueError('features 应为场景元素数组')
        for f in self.features:
            if not isinstance(f,dict) or not isinstance(f.get('kind'),str):raise ValueError('无效的场景元素')
            centre=f.get('centre')
            if not isinstance(centre,(list,tuple)) or len(centre)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) for v in centre):
                raise ValueError('场景元素 centre 须为有限的 [x,y]')
            for key in ('length_m','width_m','height_m','radius_m','pitch_m','frame_thickness_m','strip_width_m','strip_length_m','gap_m','foot_radius_m'):
                if key in f and (type(f[key]) not in (int,float) or not math.isfinite(f[key]) or f[key]<=0):
                    raise ValueError('场景元素 '+key+' 必须为正的有限数值')
            if 'heading_rad' in f and (type(f['heading_rad']) not in (int,float) or not math.isfinite(f['heading_rad'])):
                raise ValueError('场景元素 heading_rad 必须为有限角度')
            if f['kind']=='gate' and ('width_m' not in f or not isinstance(f.get('id'),str)):
                raise ValueError('门元素需要 id 和 width_m')
            if f['kind']=='grid' and not {'length_m','width_m','pitch_m'}<=f.keys():
                raise ValueError('网格需要 length_m、width_m 和 pitch_m')
            if f['kind']=='bump' and not {'radius_m','height_m'}<=f.keys():
                raise ValueError('矮丘需要 radius_m 和 height_m')
            if f['kind']=='zebra' and (type(f.get('count',5)) is not int or not 1<=f.get('count',5)<=256):
                raise ValueError('斑马线 count 须为 1–256 的整数')
        polygons=d.get('road',{}).get('polygons',[])
        if polygons:
            self.road=unary_union([Polygon(p['exterior'],p.get('holes',[]))for p in polygons])
        else:
            self.road=LineString(self.points).buffer(self.width/2,quad_segs=32)
            for f in self.features:
                if f['kind'] in ('gap','break','interruption'):
                    cx,cy=f['centre'];heading=float(f.get('heading_rad',0))
                    length=float(f.get('length_m',.6));width=float(f.get('width_m',self.width+.04))
                    t=np.array([math.cos(heading),math.sin(heading)]);n=np.array([-t[1],t[0]])
                    poly=Polygon([np.array([cx,cy])+u*t+v*n for u,v in[(-length/2,-width/2),(length/2,-width/2),(length/2,width/2),(-length/2,width/2)]])
                    self.road=self.road.difference(poly)
        if self.road.is_empty or not self.road.is_valid:raise ValueError('白道多边形无效。')
        self.road_polygons=[dict(exterior=list(p.exterior.coords),holes=[list(r.coords)for r in p.interiors])for p in([self.road]if self.road.geom_type=='Polygon'else self.road.geoms)]
        start=d.get('start',{})
        if isinstance(start,list):start=dict(x_m=start[0],y_m=start[1],yaw_deg=math.degrees(start[2] if len(start)>2 else 0))
        tangent=self.points[1]-self.points[0]
        self.start=dict(x_m=float(start.get('x_m',self.points[0,0])),y_m=float(start.get('y_m',self.points[0,1])),
                        yaw_deg=float(start.get('yaw_deg',math.degrees(math.atan2(tangent[1],tangent[0])))))
        if not all(math.isfinite(v) for v in self.start.values()):raise ValueError('发车位置必须为有限数值')
        launch=d.get('launch',{})
        self.launch_points=np.asarray(launch.get('points',[]),dtype=float)
        if len(self.launch_points)>=2:
            self.launch_s=np.r_[0.,np.cumsum(np.linalg.norm(np.diff(self.launch_points,axis=0),axis=1))]
            self.launch_length=float(self.launch_s[-1])
        else:self.launch_length=0.

    def pose(self,progress):
        s=float(progress)%self.length if self.closed else min(self.length,max(0,float(progress)))
        i=min(len(self.ds)-1,max(0,int(np.searchsorted(self.s,s,side='right'))-1))
        vec=self.points[i+1]-self.points[i]
        xy=self.points[i]+(s-self.s[i])/max(self.ds[i],1e-12)*vec
        return xy,math.atan2(vec[1],vec[0])

    def locate(self,xy,previous):
        # Local route window disambiguates self-intersections without handing this
        # scene-truth progress to an uploaded controller.
        if not self.closed:
            _,index=self.tree.query(xy)
            return float(self.s[index]),int(index)
        base=previous%self.length;lap=math.floor(previous/self.length)
        forward=(self.s-base+self.length/2)%self.length-self.length/2
        ids=np.flatnonzero((forward>=-.30)&(forward<=.65))
        if not len(ids):_,idx=self.tree.query(xy);return float(self.s[idx]),int(idx)
        j=int(np.argmin(np.linalg.norm(self.points[ids]-xy,axis=1)));idx=int(ids[j])
        return previous+float(forward[idx]),idx

    def camera(self,x,y,yaw,noise_std,rng,*,size=(80,60),height_m=.20,pitch_deg=30.,hfov_deg=70.,forward_offset_m=.06):
        # Flat-ground pinhole projection: optical configuration is adjustable
        # in code and intentionally not advertised as a calibrated real camera.
        w,h=size;f=w/(2*math.tan(math.radians(hfov_deg)/2));pitch=math.radians(pitch_deg);height=height_m
        col,row=np.meshgrid(np.arange(w)+.5,np.arange(h)+.5)
        u=(col-w/2)/f;v=(row-h/2)/f
        if (w,h)!=(80,60):v*=w*60/(h*80)
        dx=math.cos(pitch)-v*math.sin(pitch);dy=-u;dz=-math.sin(pitch)-v*math.cos(pitch)
        scale=np.where(dz<-.015,-height/dz,np.nan)
        lx=dx*scale+forward_offset_m;ly=dy*scale
        cs,sn=math.cos(yaw),math.sin(yaw)
        wx=x+lx*cs-ly*sn;wy=y+lx*sn+ly*cs
        pixels=self.surface(wx,wy)
        if self.data.get('environment')=='open_field':
            from integrations.field_camera import foreground
            pixels=foreground(self,(x+forward_offset_m*cs,y+forward_offset_m*sn,height),
                (dx*cs-dy*sn,dx*sn+dy*cs,dz),scale,pixels)
        if noise_std:pixels+=rng.normal(0,noise_std,pixels.shape)
        pixels=np.clip(pixels,0,255).astype(np.uint8)
        r=40*h//60;ids=np.flatnonzero(pixels[r]>128)
        valid=len(ids)*80>=3*w
        error=(float(np.mean(ids))-(w-1)/2)/((w-1)/2) if valid else 0.
        return pixels,valid,error

    def surface(self,wx,wy):
        """World-coordinate ground appearance shared by both camera adapters."""
        wx,wy=np.broadcast_arrays(np.asarray(wx,dtype=float),np.asarray(wy,dtype=float))
        good=np.isfinite(wx)&np.isfinite(wy)
        road=np.zeros(wx.shape,dtype=bool);road[good]=contains_xy(self.road,wx[good],wy[good])
        pixels=np.where(road,238.,26.)
        if self.data.get('environment')=='open_field':pixels=np.full(wx.shape,26.)
        for feature in self.features:
            if feature['kind']!='grid':continue
            cx,cy=feature['centre'];a=feature.get('heading_rad',0)
            u=(wx-cx)*math.cos(a)+(wy-cy)*math.sin(a);v=-(wx-cx)*math.sin(a)+(wy-cy)*math.cos(a)
            pitch=feature.get('pitch_m',.008)
            inside=(abs(u)<=feature['length_m']/2)&(abs(v)<=feature['width_m']/2)
            mesh=(np.remainder(u+feature['length_m']/2,pitch)<pitch*.2)|(np.remainder(v+feature['width_m']/2,pitch)<pitch*.2)
            pixels=np.where(inside&mesh,165.,pixels)
        for feature in self.features:
            if feature.get('kind')!='zebra':continue
            cx,cy=feature['centre'];heading=float(feature.get('heading_rad',0))
            px,py=wx-cx,wy-cy
            u=px*math.cos(heading)+py*math.sin(heading)
            v=-px*math.sin(heading)+py*math.cos(heading)
            count=int(feature.get('count',5));bar=float(feature.get('strip_width_m',.025));gap=float(feature.get('gap_m',.025))
            lateral=float(feature.get('strip_length_m',.1))
            stripe=np.zeros(pixels.shape,dtype=bool)
            for i in range(count):stripe|=(abs(u-(i-(count-1)/2)*(bar+gap))<=bar/2)&(abs(v)<=lateral/2)
            pixels=np.where(stripe&road,17.,pixels)
        for feature in self.features:
            if feature.get('kind')not in('brick','obstacle'):continue
            cx,cy=feature['centre'];heading=float(feature.get('heading_rad',0))
            px,py=wx-cx,wy-cy
            u=px*math.cos(heading)+py*math.sin(heading)
            v=-px*math.sin(heading)+py*math.cos(heading)
            if 'radius_m' in feature:
                mask=px*px+py*py < float(feature['radius_m'])**2
            else:
                mask=(abs(u)<float(feature.get('length_m',.24))/2)&(abs(v)<float(feature.get('width_m',.115))/2)
            value=240. if self.data.get('environment')=='open_field' else 80.
            pixels=np.where(mask,value,pixels)
        return pixels

    def payload(self):
        return dict(title=self.data.get('title','三轮房间赛道'),units='m',room=dict(vertices=self.room_vertices),
                    road_width_m=self.width,road=dict(polygons=self.road_polygons),route=dict(points=self.points.tolist(),closed=self.closed),
                    features=self.features,start=self.start,length_m=self.length,
                    launch=self.data.get('launch',{}),mission=self.data.get('mission',{}),
                    background_color=self.data.get('background_color','#374373'),road_color=self.data.get('road_color','#FFFFFF'),environment=self.data.get('environment','track'),
                    colour=self.data.get('colour',{}),source_map=self.path.name,
                    source_map_sha256=self.source_map_sha256,
                    scope='route只用于理想演示；road.polygons是相机与定制白道共用几何。')
