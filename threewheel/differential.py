"""Two independently driven rear wheels and a passive front omniwheel."""
from pathlib import Path
import base64,csv,hashlib,io,math
from collections import deque
import numpy as np
from shapely.geometry import Point
from collision import CollisionWorld,body_shape
from controller_worker import Controller
from demo_avoidance import DemoPath
from workspace_controller import WORKSPACE_CAMERA,compile_workspace

DT=.005
CAMERA_TICKS=4
LEGACY_CAMERA_ROWS=((np.arange(60)+.5)*WORKSPACE_CAMERA[1]/60).astype(int)
LEGACY_CAMERA_COLS=((np.arange(80)+.5)*WORKSPACE_CAMERA[0]/80).astype(int)


def integrate_pose(x,y,yaw,left,right,track_width,dt=DT):
    v=(left+right)/2;omega=(right-left)/track_width
    if abs(omega)<1e-10:return x+v*math.cos(yaw)*dt,y+v*math.sin(yaw)*dt,yaw,omega
    new=yaw+omega*dt
    return x+v/omega*(math.sin(new)-math.sin(yaw)),y-v/omega*(math.cos(new)-math.cos(yaw)),new,omega


class Simulator:
    def __init__(self,track,replay_store=None):
        self.track=track;self.controller=None;self.import_info=None
        self.workspace_active=False
        self.config=dict(mode='demo',profile='cad137',wheelbase_m=.137,track_width_m=.155,
                         rear_wheel_diameter_m=.064,front_wheel_diameter_m=.058,
                         max_wheel_speed_m_s=4.,motor_tau_s=.14,speed_m_s=4.,
                         manual_left_m_s=.4,manual_right_m_s=.4,camera_noise=0.,gyro_noise_deg_s=0.,
                         camera_height_m=.20,camera_pitch_deg=30.,camera_hfov_deg=70.,
                         camera_delay_ms=0.,motor_deadzone=0.,
                         counts_per_m=10000.,seed=7,show_camera=True)
        self.world=CollisionWorld(track.room,track.features)
        self._bricks=self.world.bricks
        self.replay=None
        if replay_store is not None:
            from sim_replay import SimulationReplay
            self.replay=SimulationReplay(replay_store,self)
        self.reset()

    def reset_config(self,updates):
        if not isinstance(updates,dict):raise ValueError('无效的仿真配置。')
        if any(k not in self.config for k in updates):raise ValueError('未知配置参数。')
        cfg=dict(self.config);cfg.update(updates)
        if cfg['mode']not in('demo','manual','user_code'):raise ValueError('无效模式。')
        if cfg['profile']not in('cad137','rule150'):raise ValueError('无效轴距配置。')
        cfg['wheelbase_m']=.137 if cfg['profile']=='cad137'else .15
        limits={'speed_m_s':(0,4),'manual_left_m_s':(-4,4),'manual_right_m_s':(-4,4),
                'camera_noise':(0,60),'gyro_noise_deg_s':(0,30),'motor_tau_s':(0,1),
                'camera_height_m':(.08,.45),'camera_pitch_deg':(10,65),'camera_hfov_deg':(35,110),
                'camera_delay_ms':(0,150),'motor_deadzone':(0,.30),
                'track_width_m':(.12,.3),'max_wheel_speed_m_s':(.1,4),'counts_per_m':(100,100000),
                'seed':(0,1000000)}
        for key,(lo,hi)in limits.items():
            value=cfg[key]
            if isinstance(value,bool)or not isinstance(value,(int,float))or not math.isfinite(value)or not lo<=value<=hi:
                raise ValueError(f'{key}必须在{lo}～{hi}。')
        return cfg

    def reset(self,updates=None):
        cfg=self.reset_config({} if updates is None else updates)
        if cfg['mode']=='user_code'and self.controller is None:
            raise ValueError('请先导入 Python 控制器或编译 C/C++ 工作区。')
        return self.reset_state(cfg)

    def reset_state(self,cfg,*,reset_controller=True):
        if reset_controller and self.controller and cfg['mode']=='user_code':
            self.controller.reset(self.controller_config(cfg))
        self.config=cfg;self.rng=np.random.default_rng(int(cfg['seed']))
        start=self.track.start
        self.x,self.y=start['x_m'],start['y_m'];self.yaw=math.radians(start['yaw_deg'])
        _,idx=self.track.tree.query([self.x,self.y]);self.progress=float(self.track.s[idx]);self.start_progress=self.progress
        self.vl=self.vr=self.yawrate=0.;self.tick=0;self.status='ready';self.error='';self.fan=0.
        self.launch_progress=0.;self.launch_done=self.track.launch_length==0
        self.obstacle_contacts=[];self.active_obstacle_contacts=[]
        self.minimum_brick_clearance_m=float('inf')
        self.demo_path=DemoPath(self.track.points,self.track.closed,[f for f in self.track.features if f.get('kind')in('brick','obstacle')],cfg['speed_m_s'],cfg['track_width_m'])
        self.demo_progress=0.
        self.demo_launch=DemoPath(self.track.launch_points,False,speed_limit=min(.8,cfg['speed_m_s']),track_width=cfg['track_width_m'],launch=True)if self.track.launch_length else None
        self.trace=[];self.history=[];self.camera=np.zeros((60,80),dtype=np.uint8);self.line_valid=False;self.line_error=0.
        self.camera_queue=deque()
        self.camera_frame_id=0;self.camera_capture_time_s=0.;self.camera_frame_new=False
        self.encoder_remainder=[0.,0.]
        self.encoder_counts=[0,0]
        self.workspace_vision=None
        self.collision=None;self.collision_test=None
        if self.workspace_active and cfg['mode']=='user_code':
            width,height=WORKSPACE_CAMERA
            pixels,_,_=self.capture_frame(WORKSPACE_CAMERA,0.)
            self.workspace_vision=dict(width=width,height=height,fps=round(1/(DT*CAMERA_TICKS)),
                                       frame_id=0,capture_time_s=0.,raw=None,debug=None,
                                       preview_raw=base64.b64encode(pixels.tobytes()).decode('ascii'))
        if self.replay:
            self.replay.reset()
        return self.snapshot()

    def controller_config(self,cfg=None):
        cfg=self.config if cfg is None else cfg
        return {k:cfg[k]for k in('wheelbase_m','track_width_m','rear_wheel_diameter_m','front_wheel_diameter_m','counts_per_m','max_wheel_speed_m_s')}

    def activate_controller(self,candidate,info,cfg,*,workspace=False):
        previous=self.__dict__.copy()
        try:
            candidate.reset(self.controller_config(cfg))
            self.controller=candidate
            self.import_info=info
            self.workspace_active=workspace
            state=self.reset_state(cfg,reset_controller=False)
        except Exception:
            self.__dict__.update(previous)
            candidate.close()
            raise
        if previous['controller']:
            previous['controller'].close()
        return state

    def import_python(self,filename,source):
        if not filename.lower().endswith('.py'):raise ValueError('本三轮版导入接口接受.py文件。')
        if len(source)>500000:raise ValueError('代码文件过大。')
        text=source.decode('utf-8-sig');compile(text,filename,'exec')
        cfg=self.reset_config(dict(mode='user_code'))
        info=dict(filename=Path(filename).name,sha256=hashlib.sha256(source).hexdigest())
        return self.activate_controller(Controller(text),info,cfg)

    def run_workspace(self,files,updates):
        if not isinstance(updates,dict):raise ValueError('无效的仿真配置。')
        cfg=self.reset_config({**updates,'mode':'user_code'})
        candidate,diagnostics=compile_workspace(files)
        state=self.activate_controller(candidate,candidate.manifest,cfg,workspace=True)
        return dict(state=state,diagnostics=diagnostics)

    def sensors(self):
        c=self.config
        values=dict(dt_s=DT,time_s=self.tick*DT,frame_new=self.camera_frame_new,frame_id=self.camera_frame_id,
                    frame_time_s=self.camera_capture_time_s,
                    wheel_l_counts=self.vl*DT*c['counts_per_m'],wheel_r_counts=self.vr*DT*c['counts_per_m'],
                    wheel_l_m_s=self.vl,wheel_r_m_s=self.vr,
                    gyro_z_deg_s=math.degrees(self.yawrate)+float(self.rng.normal(0,c['gyro_noise_deg_s'])),
                    camera_width=80,camera_height=60,camera_gray=self.camera.reshape(-1).tolist(),
                    line_valid=self.line_valid,line_error=self.line_error,
                    arm=self.tick==0,kill=False)
        bridge=getattr(self,'plugin_bridge',None)
        return bridge.sensor_filter(self,values) if bridge else values

    def workspace_inputs(self,pixels):
        c=self.config
        vision=self.workspace_vision
        new_frame=pixels is not None
        if new_frame:
            vision['frame_id']=self.camera_frame_id
            vision['capture_time_s']=self.camera_capture_time_s
            vision['raw']=base64.b64encode(pixels).decode('ascii')
            vision['debug']=None
        inputs=dict(dt_s=DT,time_s=self.tick*DT,wheelbase_m=c['wheelbase_m'],
                    track_width_m=c['track_width_m'],counts_per_m=c['counts_per_m'],
                    motor_max_speed_m_s=c['max_wheel_speed_m_s'],speed_scale=c['speed_m_s'],
                    adc_zero=0.,mag_min_sum=0.,adc_l=0,adc_r=0,
                    wheel_l=self.encoder_counts[0],wheel_r=self.encoder_counts[1],
                    gyro_z_deg_s=math.degrees(self.yawrate)+float(self.rng.normal(0,c['gyro_noise_deg_s'])),
                    visual_error_deg=-math.degrees(math.atan(self.line_error*math.tan(math.radians(c['camera_hfov_deg']/2)))),line_valid=int(self.line_valid),gap_hint=0,
                    frame_new=int(new_frame),arm=int(self.tick==0),kill=0,differential=1,
                    frame_id=vision['frame_id'],frame_time_s=vision['capture_time_s'],camera_gray=pixels)
        bridge=getattr(self,'plugin_bridge',None)
        if bridge:inputs=bridge.sensor_filter(self,inputs)
        return inputs

    def workspace_command(self,pixels,inputs=None):
        c=self.config;vision=self.workspace_vision
        new_frame=pixels is not None
        if inputs is None:inputs=self.workspace_inputs(pixels)
        output=self.controller.step(inputs)
        if new_frame and output.get('vision'):
            debug=output['vision'].copy()
            if 'image_rgb' in debug:
                debug['image_rgb']=base64.b64encode(debug['image_rgb']).decode('ascii')
            vision['debug']=dict(frame_id=vision['frame_id'],**debug)
        if output['fault']:
            self.fan=0.
            raise RuntimeError(f"C/C++ 控制器报告故障 {output['fault']}，已停止。")
        max_speed=min(c['max_wheel_speed_m_s'],c['speed_m_s'])
        if output['use_pwm']:
            left=max(-10000,min(10000,output['left_pwm']))/10000*max_speed
            right=max(-10000,min(10000,output['right_pwm']))/10000*max_speed
        else:
            speed=max(-max_speed,min(max_speed,output['speed_m_s']))
            yaw=max(-720.,min(720.,output['yaw_rate_deg_s']))
            turn=math.radians(yaw)*c['track_width_m']/2
            left,right=speed-turn,speed+turn
            factor=min(1.,max_speed/max(abs(left),abs(right),1e-9))
            left*=factor;right*=factor
        enabled=bool(output['enabled'])
        return dict(left_speed_m_s=left,right_speed_m_s=right,enabled=enabled,
                    fan=output['fan'] if enabled else 0.)

    def body_shape(self,x=None,y=None,yaw=None):
        pose=(self.x if x is None else x,self.y if y is None else y,self.yaw if yaw is None else yaw)
        return body_shape(pose,self.config)

    def brick_contacts(self,x=None,y=None,yaw=None):
        pose=(self.x if x is None else x,self.y if y is None else y,self.yaw if yaw is None else yaw)
        return self.world.brick_contacts(pose,self.config)

    def prepare_collision_test(self,scenario,speed):
        if scenario not in ('brick','wall','brick_oblique'):
            raise ValueError('请选择碰撞场景。')
        if type(speed) not in (float,int) or not math.isfinite(speed) or not .15<=speed<=4:
            raise ValueError('测试速度须在 0.15～4 m/s。')
        cfg=self.reset_config(dict(mode='manual',speed_m_s=speed,manual_left_m_s=speed,manual_right_m_s=speed))
        if scenario=='wall':
            poses=[]
            for _,edge in sorted(self.world.walls,key=lambda item:item[1].length,reverse=True):
                point=edge.interpolate(.5,normalized=True)
                a,b=list(edge.coords)
                heading=math.atan2(b[1]-a[1],b[0]-a[0])+math.pi/2
                for angle in (heading,heading+math.pi):
                    poses.append((point.x-.85*math.cos(angle),point.y-.85*math.sin(angle),angle))
        else:
            brick=next((feature for feature in self.track.features if feature.get('kind') in ('brick','obstacle')),None)
            if brick is None:
                raise ValueError('这个地图没有砖障。')
            x,y=brick['centre']
            heading=float(brick.get('heading_rad',0))+(math.pi/5 if scenario=='brick_oblique' else 0.)
            poses=[(x-.85*math.cos(heading),y-.85*math.sin(heading),heading)]
        chosen=None
        wanted='wall' if scenario=='wall' else 'brick'
        for pose in poses:
            shape=body_shape(pose,cfg)
            if not self.track.room.covers(shape) or self.world.brick_contacts(pose,cfg):
                continue
            event=self.world.sweep(pose,1.,1.,cfg['track_width_m'],1.1,cfg)['collision']
            if event and event['kind']==wanted:
                chosen=pose
                break
        if chosen is None:
            raise ValueError('地图上没有可用的碰撞测试起点。')
        self.reset_state(cfg)
        self.x,self.y,self.yaw=chosen
        _,idx=self.track.tree.query([self.x,self.y])
        self.progress=self.start_progress=float(self.track.s[idx])
        self.collision_test=dict(scenario=scenario,speed_m_s=speed,start_pose_m=list(chosen))
        self.camera,self.line_valid,self.line_error=self.capture_frame((80,60),0.)
        return self.snapshot()

    def demo_command(self):
        # Known-map demonstration navigation, including a planned brick detour.
        # No route, obstacle class or real pose is passed to uploaded code.
        current=(self.vl+self.vr)/2
        if not self.launch_done:
            path=self.demo_launch
            self.launch_progress=path.locate(np.array([self.x,self.y]),self.launch_progress)
            progress=self.launch_progress
            if np.linalg.norm(path.points[-1]-[self.x,self.y])<.055:
                self.launch_done=True;self.progress=self.start_progress=0.;self.demo_progress=0.
        else:
            path=self.demo_path
            self.demo_progress=path.locate(np.array([self.x,self.y]),self.demo_progress)
            progress=self.demo_progress
            self.progress=self.track.length*self.demo_progress/path.length
        lookahead=.13+.10*abs(current)
        target,_=path.pose(progress+lookahead)
        # Small actuator-state prediction compensates heading lag at curvature
        # changes while retaining the exact differential-drive integration.
        px,py,pheading,_=integrate_pose(self.x,self.y,self.yaw,self.vl,self.vr,self.config['track_width_m'],.07)
        dx,dy=target-[px,py]
        lateral=-math.sin(pheading)*dx+math.cos(pheading)*dy
        curvature=2*lateral/max(.008,dx*dx+dy*dy)
        v=min(self.config['speed_m_s'],path.speed(progress,current),math.sqrt(2.2/max(abs(curvature),.001)))
        half=self.config['track_width_m']/2
        left,right=v*(1-curvature*half),v*(1+curvature*half)
        factor=min(1.,self.config['max_wheel_speed_m_s']/max(abs(left),abs(right),1e-9))
        return dict(left_speed_m_s=left*factor,right_speed_m_s=right*factor,enabled=True,fan=0.)

    def capture_frame(self,size,noise):
        c=self.config
        return self.track.camera(self.x,self.y,self.yaw,noise,self.rng,size=size,
                                 height_m=c['camera_height_m'],pitch_deg=c['camera_pitch_deg'],
                                 hfov_deg=c['camera_hfov_deg'])

    def update_camera(self):
        self.camera_frame_new=False
        bridge=getattr(self,'plugin_bridge',None)
        pipeline=bool(bridge and bridge.sensor_bridge.active('camera'))
        if self.tick%CAMERA_TICKS==0:
            size=WORKSPACE_CAMERA if self.workspace_vision is not None else (80,60)
            frame,valid,error=self.capture_frame(size,self.config['camera_noise'])
            due=self.tick+math.ceil(self.config['camera_delay_ms']/(1000*DT))
            self.camera_queue.append((due,self.tick,frame,valid,error))
        if not self.camera_queue or self.camera_queue[0][0]>self.tick:
            if pipeline:return self.pipeline_camera(None,False,0.,0,0.)
            return None
        _,captured,frame,valid,error=self.camera_queue.popleft()
        if bridge:frame,valid,error=bridge.camera_filter(self,frame,valid,error)
        if pipeline:return self.pipeline_camera(frame,valid,error,captured//CAMERA_TICKS+1,captured*DT)
        self.line_valid,self.line_error=valid,error
        self.camera_frame_new=True
        self.camera_frame_id+=1
        self.camera_capture_time_s=captured*DT
        if self.workspace_vision is not None:
            self.camera=frame[np.ix_(LEGACY_CAMERA_ROWS,LEGACY_CAMERA_COLS)]
            return frame.tobytes()
        self.camera=frame
        return None

    def pipeline_camera(self,frame,valid,error,identifier,stamp):
        result=self.plugin_bridge.sensor_bridge.camera(frame,valid,error,identifier,stamp,self.tick*DT)
        if result is None:return None
        value=result['value']
        frame=np.asarray(value['pixels'],dtype=np.uint8).reshape(value['height'],value['width'])
        self.camera_frame_new=True
        self.camera_frame_id=result['sample_id'];self.camera_capture_time_s=result['sampled_at_s']
        self.line_valid=value['line_valid'];self.line_error=value['line_error']
        self.plugin_bridge._last_pixels=frame.tobytes()
        if self.workspace_vision is not None:
            self.camera=frame[np.ix_(LEGACY_CAMERA_ROWS,LEGACY_CAMERA_COLS)]
            return frame.tobytes()
        self.camera=frame
        return None

    def sample_cycle(self):
        """Acquire once at the beginning of a native cycle; no motion occurs."""
        if self.status in ('completed','stopped','collision','timeout'):return None
        if self.replay:self.replay.start()
        self.status='running'
        self._cycle_pixels=None
        pixels=self.update_camera()
        self._cycle_pixels=pixels
        bridge=getattr(self,'plugin_bridge',None)
        if bridge:bridge.before_control(self)
        if self.config['mode']=='user_code':
            return self.workspace_inputs(pixels) if self.workspace_active else self.sensors()
        return dict(time_s=self.tick*DT,frame_new=self.camera_frame_new,
                    camera_gray=self.camera.reshape(-1).tolist(),line_valid=self.line_valid,line_error=self.line_error)

    def control_cycle(self,inputs):
        c=self.config
        if c['mode']=='demo':out=self.demo_command()
        elif c['mode']=='manual':out=dict(left_speed_m_s=c['manual_left_m_s'],right_speed_m_s=c['manual_right_m_s'],enabled=True,fan=0)
        elif self.workspace_active:out=self.workspace_command(self._cycle_pixels,inputs)
        else:out=self.controller.step(inputs)
        bridge=getattr(self,'plugin_bridge',None)
        return bridge.control_filter(self,out) if bridge else out

    def step(self,ticks=10):
        ticks=max(1,min(400,int(ticks)))
        for _ in range(ticks):
            if self.status in ('completed','stopped','collision','timeout'):break
            try:
                inputs=self.sample_cycle()
                out=self.control_cycle(inputs)
            except Exception as exc:
                self.error=str(exc);self.vl=self.vr=0.;self.status='stopped'
                if self.replay:
                    self.replay.frame(getattr(self,'_cycle_pixels',None))
                    self.replay.close('controller_error')
                break
            self.advance_cycle(out)
        return self.snapshot()

    def advance_cycle(self,out):
        """Commit one prepared 5 ms cycle including collision constraints."""
        c=self.config;pixels=getattr(self,"_cycle_pixels",None)
        if self.replay:
            self.replay.frame(pixels)
        self.fan=max(0.,min(1.,float(out.get('fan',0))))
        for attr,key in(('vl','left_speed_m_s'),('vr','right_speed_m_s')):
            target=max(-c['max_wheel_speed_m_s'],min(c['max_wheel_speed_m_s'],float(out[key])))if out['enabled']else 0.
            if c['motor_deadzone'] and abs(target)<c['motor_deadzone']*c['max_wheel_speed_m_s']:
                target=0.
            current=getattr(self,attr);alpha=1 if c['motor_tau_s']==0 else 1-math.exp(-DT/c['motor_tau_s'])
            setattr(self,attr,current+(target-current)*alpha)
        start=(self.x,self.y,self.yaw)
        self.encoder_counts=[]
        for index,speed in enumerate((self.vl,self.vr)):
            count=self.encoder_remainder[index]+speed*DT*c['counts_per_m']
            whole=math.trunc(count)
            self.encoder_remainder[index]=count-whole
            self.encoder_counts.append(whole)
        elapsed=self.tick*DT
        advance=self.world.sweep(start,self.vl,self.vr,c['track_width_m'],DT,c)
        self.x,self.y,self.yaw=advance['pose']
        self.yawrate=(self.vr-self.vl)/c['track_width_m']
        if self.replay:
            counts_per_step=DT*c['counts_per_m']
            self.replay.sample(elapsed+DT*advance['fraction'],self.encoder_counts[0]/counts_per_step,
                               self.encoder_counts[1]/counts_per_step,math.degrees(self.yawrate),
                               final=advance['collision'] is not None)
        clearance=advance['minimum_brick_clearance_m']
        if clearance is not None:
            self.minimum_brick_clearance_m=min(self.minimum_brick_clearance_m,clearance)
        event=advance['collision']
        self.tick+=1
        if event:
            speed=abs((self.vl+self.vr)/2)
            self.collision=dict(kind=event['kind'],id=event['id'],point_m=event['point'],
                                part=event['part'],time_s=elapsed+event['contact_time_s'],
                                speed_m_s=speed,left_m_s=self.vl,right_m_s=self.vr,
                                yaw_rate_deg_s=math.degrees(self.yawrate))
            self.status='collision'
            self.error='检测到墙面接触，已停止。' if event['kind']=='wall' else '检测到砖障接触，已停止。'
            self.vl=self.vr=self.yawrate=self.fan=0.
            self.trace.append([self.x,self.y])
            if event['kind']=='brick':
                self.active_obstacle_contacts=[event['id']]
                self.obstacle_contacts.append(dict(time_s=round(self.collision['time_s'],5),
                                                   id=event['id'],action='接触停止'))
        if c['mode']!='demo':self.progress,_=self.track.locate([self.x,self.y],self.progress)
        if self.tick%4==0:self.trace.append([self.x,self.y])
        if self.tick%10==0:self.history.append(self.telemetry())
        route_task=self.track.data.get('environment')!='open_field' or c['mode']=='demo'
        if route_task and self.status=='running'and self.launch_done and self.progress-self.start_progress>=self.track.length-.06:self.status='completed'
        if self.status=='running' and self.tick*DT>=180:self.status='timeout'
        if self.replay and self.status!='running':
            self.replay.close(self.status)

    def stop(self):
        self.status='stopped'
        self.vl=self.vr=self.yawrate=self.fan=0.
        if self.replay:
            self.replay.close('stopped')
        return self.snapshot()

    def telemetry(self):
        return dict(time_s=round(self.tick*DT,5),x_m=self.x,y_m=self.y,yaw_deg=math.degrees(self.yaw),
                    left_m_s=self.vl,right_m_s=self.vr,speed_m_s=(self.vl+self.vr)/2,yawrate_deg_s=math.degrees(self.yawrate),
                    line_valid=self.line_valid,line_error=self.line_error,fan_command=self.fan)

    def snapshot(self):
        return dict(config=self.config,state=self.telemetry(),status=self.status,error=self.error,
                    trace=self.trace[-6000:],camera_gray=self.camera.reshape(-1).tolist(),user_controller=self.import_info,
                    vision=dict(self.workspace_vision) if self.workspace_vision is not None else None,
                    recording=bool(self.replay and self.replay.run and not self.replay.run.closed),
                    recording_error=self.replay.error if self.replay else '',
                    collision=self.collision,collision_test=self.collision_test,
                    progress_m=max(0,self.progress-self.start_progress),route_length_m=self.track.length,
                    launch_complete=self.launch_done,launch_progress_m=self.launch_progress,
                    obstacle_contacts=self.obstacle_contacts,active_obstacle_contacts=self.active_obstacle_contacts,
                    minimum_brick_clearance_m=self.minimum_brick_clearance_m if math.isfinite(self.minimum_brick_clearance_m)else None,
                    demo_avoidance=self.demo_path.avoidance if self.config['mode']=='demo'else [],
                    demonstration_warning='车体和车轮按平面轮廓检测砖障和墙面。理想演示使用已知路线绕砖。',
                    mode_label={'demo':'理想路线演示（使用真实路线）','manual':'左右轮手动测试',
                                'user_code':'C/C++ 工作区' if self.workspace_active else '用户Python代码（无真实位置输入）'}[self.config['mode']],
                    scope='平面差速运动学＋轮速一阶延迟；前全向轮被动支撑。未校准侧滑、坡道载荷、负压、电磁硬件或速度成绩。')

    def csv(self):
        stream=io.StringIO()
        keys=list(self.telemetry());writer=csv.DictWriter(stream,fieldnames=keys);writer.writeheader();writer.writerows(self.history)
        return stream.getvalue()

    def close(self):
        if self.replay:self.replay.close('shutdown')
        if self.controller:self.controller.close();self.controller=None
