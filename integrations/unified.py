"""App-owned facade: one editor/replay/plugin interface, two native vehicle kernels."""
import base64
import hashlib
import io
import json
import math
from pathlib import Path
import zipfile

import numpy as np

DT=.005
TERMINAL={'completed','stopped','collision','timeout','off_track'}
ALIASES={'motor_max_speed':'max_wheel_speed_m_s','wheelbase':'wheelbase_m',
         'track_width':'track_width_m','camera_h':'camera_height_m'}


class UnifiedAdapter:
    name='unified'
    capabilities={'engines':['differential','front_steer'],'track':True,'scene_map':False,
                  'camera_sizes':[[80,60],[188,120]],'persistent_replay':True,
                  'magnetic':'front_steer only'}

    def __init__(self,get_sim):self.get_sim=get_sim
    def native(self,handler):return self.get_sim(handler)
    def view(self,sim):
        owner=getattr(sim,'_owner',sim)
        return PluginView(owner)
    def load(self,sim,item):return sim.load_plugin(item)


class PluginView:
    def __init__(self,owner):object.__setattr__(self,'_owner',owner)
    def __getattr__(self,name):return getattr(self._owner,name)
    def __setattr__(self,name,value):setattr(self._owner.kernel,name,value)
    def reset(self,updates=None):
        owner=self._owner
        if owner.drive_model=='front_steer':
            from simulation import DEFAULTS
            values={**owner.legacy.cfg,**(updates or {})}
            native={key:value for key,value in values.items() if key in DEFAULTS}
            common={key:value for key,value in (updates or {}).items() if key in owner.config}
            owner.reset({**common,'legacy_settings':native,'mode':{'route_demo':'demo'}.get(native['controller'],native['controller']),
                         'legacy_course':native['course'],'gate_mode':native['gate_mode']})
        else:owner.reset(updates)
        return self.snapshot()
    def snapshot(self):
        native=self._owner.snapshot()
        return {**native,**self._owner.legacy_snapshot(native)}


class LegacyWorkspace:
    """Use the unchanged V2 editor worker with the original steering kernel."""
    def __init__(self,owner,controller):
        self.owner=owner;self.controller=controller;self.manifest=controller.manifest
    def reset(self,config):self.controller.reset(self.owner.controller_config())
    def close(self):self.controller.close()
    def step(self,sensors):
        owner=self.owner
        gray=owner._gray()
        frame=gray[np.ix_((np.arange(120)*60//120),(np.arange(188)*80//188))].tobytes()
        new=bool(sensors['frame_new'])
        if new:
            owner._frame_id+=1;owner._last_pixels=frame
        inputs={key:sensors.get(key,0) for key in ('dt_s','time_s','wheelbase_m','track_width_m',
            'counts_per_m','motor_max_speed_m_s','speed_scale','adc_zero','mag_min_sum',
            'adc_l','adc_r','wheel_l','wheel_r','visual_error_deg','frame_new','line_valid','gap_hint','arm','kill')}
        inputs.update(gyro_z_deg_s=-sensors['gyro_z_deg_s'],differential=0,
                      frame_id=owner._frame_id,frame_time_s=owner.time,camera_gray=frame if new else None)
        result=self.controller.step(inputs)
        vision=result.get('vision')
        if vision and 'image_rgb' in vision:
            vision={**vision,'image_rgb':base64.b64encode(vision['image_rgb']).decode('ascii')}
        owner._vision=dict(width=188,height=120,frame_id=owner._frame_id,capture_time_s=owner.time,
                           raw=base64.b64encode(frame).decode('ascii'),debug=vision,preview_raw=None)
        return result


class UnifiedSimulator:
    def __init__(self,track,replay_store=None):
        from differential import Simulator
        self.original_track=track;self.track=track
        self.differential=Simulator(track)
        self.differential._owner=self
        self.differential.plugin_bridge=self
        self.legacy=None;self.runtime=None
        self.drive_model='differential'
        self.config={**self.differential.config,'drive_model':'differential',
                     'legacy_course':'room','gate_mode':'all','penalty_seconds':0.,'legacy_settings':{}}
        self._vision=None;self._frame_id=0;self._last_pixels=None;self._frame_new=False
        self._plugin_events=[];self._selected_track=None
        self.samples=[]
        self.replay=None
        if replay_store is not None:
            from sim_replay import SimulationReplay
            self.replay=SimulationReplay(replay_store,self)

    @property
    def kernel(self):return self.differential if self.drive_model=='differential' else self.legacy
    @property
    def time(self):return self.kernel.tick*DT
    @property
    def cfg(self):
        if self.drive_model=='front_steer':return self.legacy.cfg
        return {**self.config,**{old:self.config[new] for old,new in ALIASES.items()},
                'course':'room','controller':{'demo':'route_demo','manual':'manual','user_code':'user_code'}[self.config['mode']]}
    @property
    def history(self):
        rows=self.kernel.history
        if self.drive_model=='front_steer':return rows
        return [{**row,'t':row['time_s'],'speed':row['speed_m_s'],'adc_l':0,'adc_r':0} for row in rows]
    @property
    def events(self):return self.legacy.events if self.drive_model=='front_steer' else self._plugin_events
    @property
    def gate_passes(self):return self.legacy.gate_passes if self.drive_model=='front_steer' else []
    @property
    def boundary_exits(self):return 0
    @property
    def penalty_seconds(self):return self.config['penalty_seconds']
    @penalty_seconds.setter
    def penalty_seconds(self,value):self.config['penalty_seconds']=float(value)
    @property
    def core(self):
        if self.drive_model!='front_steer':raise ValueError('内置参考 C 核心只适用于原版舵机车型')
        return self.legacy.core
    @property
    def output(self):return getattr(self.kernel,'output',{})
    @property
    def controller_error(self):return getattr(self.kernel,'controller_error',getattr(self.kernel,'error',''))
    @property
    def camera(self):return self._gray()
    @property
    def camera_frame_new(self):return self.differential.camera_frame_new if self.drive_model=='differential' else self._frame_new
    @property
    def camera_capture_time_s(self):return self.differential.camera_capture_time_s if self.drive_model=='differential' else self.time
    @property
    def workspace_vision(self):return self.differential.workspace_vision if self.drive_model=='differential' else self._vision
    @property
    def collision_test(self):return getattr(self.kernel,'collision_test',None)
    def __getattr__(self,name):return getattr(self.kernel,name)

    def _apply(self,stage,value):
        return self.runtime.apply(stage,self,value) if self.runtime else value
    def _emit(self,event,*args):
        if self.runtime:self.runtime.emit(event,self,*args)

    def _make_legacy(self):
        if self.legacy is not None:return
        from simulation import Simulation
        self.legacy=Simulation();self.legacy._owner=self
        for name in ('reference','user_step'):
            original=getattr(self.legacy,name)
            def control(inputs,original=original):
                return self._legacy_control(original(self._legacy_inputs(inputs)))
            setattr(self.legacy,name,control)
        original=self.legacy.core.step
        def core_step(inputs):
            return self._legacy_control(original(self._legacy_inputs(inputs)))
        self.legacy.core.step=core_step
        capture=self.legacy.capture_camera
        def camera():
            capture()
            if self.legacy.camera_queue:
                due,frame=self.legacy.camera_queue[-1]
                mask=np.asarray(frame['mask'],dtype=float).reshape(60,80)
                noise=self.config['camera_noise']
                if noise:mask=np.clip(mask+self.legacy.rng.normal(0,noise,mask.shape),0,255)
                frame=self._apply('camera',{**frame,'mask':mask.astype(np.uint8).tolist()})
                mask=np.asarray(frame['mask'],dtype=float)
                if mask.shape!=(60,80) or not np.isfinite(mask).all():raise ValueError('相机插件须返回60×80有限灰度数组')
                self.legacy.camera_queue[-1]=(due,{**frame,'mask':np.clip(mask,0,255).astype(np.uint8).reshape(-1).tolist()})
        self.legacy.capture_camera=camera

    def _legacy_control(self,value):
        result=self._apply('control',value)
        deadzone=self.config['motor_deadzone']*10000
        for key in ('left_pwm','right_pwm'):
            if abs(result[key])<deadzone:result[key]=0
        return result

    def _legacy_inputs(self,value):
        self._frame_new=bool(value.get('frame_new'))
        noise=self.config['gyro_noise_deg_s']
        if noise:value={**value,'gyro_z':value['gyro_z']+self.legacy.rng.normal(0,noise)}
        return self._apply('sensors',value)

    def _gray(self):
        if self.drive_model=='differential':return self.differential.camera
        mask=self.legacy.current_frame.get('mask')
        if mask is None or len(mask)==0:return np.zeros((60,80),dtype=np.uint8)
        return np.asarray(mask,dtype=np.uint8).reshape(60,80)

    def _config(self,updates):
        from simulation import DEFAULTS
        if not isinstance(updates,dict):raise ValueError('无效的仿真配置')
        known=set(self.config)|set(ALIASES)|{'controller','course'}
        if set(updates)-known:raise ValueError('未知配置参数：'+','.join(sorted(set(updates)-known)))
        cfg={**self.config,**updates}
        for old,new in ALIASES.items():
            if old in updates:cfg[new]=updates[old]
        if cfg['drive_model']!=self.drive_model:
            if 'track_width_m' not in updates and 'track_width' not in updates:cfg['track_width_m']=.155 if cfg['drive_model']=='differential' else .145
            if 'wheelbase_m' not in updates and 'wheelbase' not in updates:cfg['wheelbase_m']=(.137 if cfg['profile']=='cad137' else .15) if cfg['drive_model']=='differential' else (self.legacy.cfg['wheelbase'] if self.legacy else .2)
        if cfg['drive_model'] not in ('differential','front_steer'):raise ValueError('未知车辆模型')
        settings=dict(cfg['legacy_settings'])
        base=(self.legacy.cfg if self.legacy else DEFAULTS) if cfg['drive_model']=='front_steer' else {}
        legacy={**base,**settings,**cfg,**{old:cfg[new] for old,new in ALIASES.items()}}
        changed=self._apply('config',legacy)
        for key,value in changed.items():
            if key in ALIASES:
                if value!=legacy[key]:cfg[ALIASES[key]]=value
            elif key in cfg:cfg[key]=value
            elif key in ('controller','course'):
                if value!=legacy.get(key):
                    if key=='course':cfg['legacy_course']=value
                    else:cfg['mode']={'route_demo':'demo'}.get(value,value)
            elif key in DEFAULTS:
                if value!=legacy.get(key):settings[key]=value
            else:raise ValueError('插件返回未知配置：'+key)
        cfg['legacy_settings']=settings
        if 'controller' in updates:
            cfg['mode']={'route_demo':'demo','manual':'manual','user_code':'user_code'}.get(updates['controller'],updates['controller'])
        if 'course' in updates:cfg['legacy_course']=updates['course']
        if cfg['drive_model'] not in ('differential','front_steer'):raise ValueError('未知车辆模型')
        if cfg['mode'] not in ('demo','manual','user_code','native_c','sensor_reference'):raise ValueError('未知控制模式')
        if cfg['drive_model']=='differential' and cfg['mode'] in ('native_c','sensor_reference'):
            raise ValueError('参考 C 和磁传感器模式只适用于原版车型')
        return cfg

    def reset(self,updates=None):
        cfg=self._config(updates or {})
        model=cfg['drive_model']
        if model=='differential':
            native={k:cfg[k] for k in self.differential.config}
            self.differential.reset(native)
            cfg.update(self.differential.config)
            self.track=self.differential.track
        else:
            self._make_legacy()
            validation={k:cfg[k] for k in self.differential.config}
            self.differential.reset_config({**validation,'mode':'demo'})
            mode={'demo':'route_demo','manual':'manual','user_code':'user_code'}.get(cfg['mode'],cfg['mode'])
            left,right=cfg['manual_left_m_s'],cfg['manual_right_m_s']
            speed=(left+right)/2
            angle=math.degrees(math.atan((right-left)/.145*.2/max(abs(speed),.05)))
            native=dict(self.legacy.cfg,wheelbase=cfg['wheelbase_m'],track_width=cfg['track_width_m'],controller=mode,course=cfg['legacy_course'],gate_mode=cfg['gate_mode'],
                        motor_max_speed=cfg['max_wheel_speed_m_s'],counts_per_m=cfg['counts_per_m'],seed=cfg['seed'],
                        speed_scale=max(.2,min(3.5,cfg['speed_m_s']/1.35)),manual_speed=max(-2,min(3,speed)),
                        manual_steer_deg=max(-35,min(35,angle)),camera_h=cfg['camera_height_m'],
                        camera_pitch_deg=cfg['camera_pitch_deg'],camera_hfov_deg=cfg['camera_hfov_deg'],
                        camera_delay_ms=cfg['camera_delay_ms'],motor_time_ms=max(20,cfg['motor_tau_s']*1000))
            native.update(cfg['legacy_settings'])
            if native['controller']=='native_c' and self.legacy.core.library is None:self.legacy.core.rebuild()
            self.legacy.reset(native)
            cfg.update(wheelbase_m=self.legacy.cfg['wheelbase'],track_width_m=self.legacy.cfg['track_width'],
                       seed=self.legacy.cfg['seed'],counts_per_m=self.legacy.cfg['counts_per_m'],
                       motor_tau_s=self.legacy.cfg['motor_time_ms']/1000)
            self.track=self._legacy_track()
        if self.replay:self.replay.reset()
        self.drive_model=model;self.config=cfg
        self.samples=[]
        self._vision=None;self._frame_id=0;self._last_pixels=None;self._frame_new=False
        self._emit('reset')
        return self.snapshot()

    def _legacy_track(self):
        from track import Track
        from shapely.geometry import LineString
        course=self.legacy.course
        road=getattr(course,'visible_shape',None)
        if road is None:road=LineString(course.points).buffer(self.legacy.cfg['road_width']/2)
        shapes=[road] if road.geom_type=='Polygon' else list(road.geoms)
        features=[dict(kind='gate',id=g['id'],label=g['name'],centre=g['centre'],
                       heading_rad=g['heading'],length_m=.1,width_m=self.legacy.cfg['gate_width']) for g in self.legacy.gates]
        return Track.from_data(dict(title='原版多电磁门 · 舵机转向',units='m',
            route=dict(points=course.points.tolist(),closed=True),road_width_m=self.legacy.cfg['road_width'],
            room=dict(vertices=getattr(course,'room',[])),
            road=dict(polygons=[dict(exterior=list(p.exterior.coords),holes=[list(r.coords) for r in p.interiors]) for p in shapes]),
            start=dict(x_m=self.legacy.x,y_m=self.legacy.y,yaw_deg=math.degrees(self.legacy.yaw)),features=features),
            name='legacy-course.json')

    def controller_config(self):
        return {k:self.config[k] for k in ('wheelbase_m','track_width_m','rear_wheel_diameter_m',
                                          'front_wheel_diameter_m','counts_per_m','max_wheel_speed_m_s')}

    def run_workspace(self,files,updates):
        cfg=self._config(updates)
        if cfg['drive_model']!=self.drive_model:self.reset({**cfg,'mode':'demo'})
        if self.drive_model=='differential':
            result=self.differential.run_workspace(files,{k:cfg[k] for k in self.differential.config})
            self.config.update(self.differential.config)
        else:
            from workspace_controller import compile_workspace
            candidate,diagnostics=compile_workspace(files)
            bridge=LegacyWorkspace(self,candidate)
            previous=self.legacy.user_controller
            self.legacy.user_controller=bridge
            try:self.reset({**cfg,'mode':'user_code'})
            except Exception:
                self.legacy.user_controller=previous;bridge.close();raise
            if previous:previous.close()
            self.legacy.controller_error=''
            result={'diagnostics':diagnostics}
        return {'state':self.snapshot(),'diagnostics':result.get('diagnostics','')}

    def import_python(self,filename,source):
        if self.drive_model=='differential':
            self.differential.import_python(filename,source);self.config.update(self.differential.config)
        else:self.legacy.import_controller(filename,source);self.config['mode']='user_code'
        if self.replay:self.replay.reset()
        return self.snapshot()

    def camera_filter(self,sim,frame,valid,error):
        if self.runtime and self.runtime.has_filter('camera'):
            original=frame[np.ix_(np.arange(60)*frame.shape[0]//60,np.arange(80)*frame.shape[1]//80)]
            value=self._apply('camera',dict(error=error,line=valid,gap=False,mask=original.tolist()))
            mask=np.asarray(value['mask'],dtype=float)
            if mask.shape!=(60,80) or not np.isfinite(mask).all():raise ValueError('相机插件须返回60×80有限灰度数组')
            if not np.array_equal(mask,original):
                frame=np.clip(mask,0,255).astype(np.uint8)[np.ix_(np.arange(frame.shape[0])*60//frame.shape[0],np.arange(frame.shape[1])*80//frame.shape[1])]
            valid,error=bool(value['line']),float(value['error'])
        self._last_pixels=frame.tobytes()
        return frame,valid,error

    def sensor_filter(self,sim,value):
        if not self.runtime or not self.runtime.has_filter('sensors'):return value
        if 'wheel_l' in value:return self._apply('sensors',value)
        legacy={**value,'adc_l':0,'adc_r':0,'wheel_l':value['wheel_l_counts'],
                'wheel_r':value['wheel_r_counts'],'gyro_z':value['gyro_z_deg_s'],'visual_error':value['line_error']}
        result=self._apply('sensors',legacy)
        return {**value,'wheel_l_counts':result['wheel_l'],'wheel_r_counts':result['wheel_r'],
                'gyro_z_deg_s':result['gyro_z'],'line_error':result['visual_error']}

    def control_filter(self,sim,value):
        if not self.runtime or not self.runtime.has_filter('control'):return value
        maximum=self.config['max_wheel_speed_m_s']
        legacy=dict(steer=2975,left_pwm=value['left_speed_m_s']/maximum*10000,
                    right_pwm=value['right_speed_m_s']/maximum*10000,fan_command=500+value.get('fan',0)*500,
                    enabled=int(value['enabled']),gate=0,fault=0)
        output=self._apply('control',legacy)
        for key in ('left_pwm','right_pwm','fan_command'):
            if not isinstance(output[key],(int,float)) or not math.isfinite(output[key]):raise ValueError('插件控制输出必须是有限数值')
        return dict(left_speed_m_s=max(-10000,min(10000,output['left_pwm']))/10000*maximum,
                    right_speed_m_s=max(-10000,min(10000,output['right_pwm']))/10000*maximum,
                    enabled=bool(output['enabled']) and not output['fault'],fan=(output['fan_command']-500)/500)

    def step(self,ticks=10):
        ticks=max(1,min(400,int(ticks)))
        for _ in range(ticks):
            if self._status() in TERMINAL:break
            if self.replay:self.replay.start()
            self._emit('before_step')
            try:self.kernel.step(1)
            except Exception as error:
                self.stop();self._plugin_events.append({'event':str(error),'t':self.time})
                raise
            if self.runtime and self.runtime.has_filter('motion'):
                motion=dict(x=self.x,y=self.y,yaw=self.yaw,vl=self.vl,vr=self.vr)
                if self._apply('motion',motion)!=motion:
                    self.stop();raise ValueError('运动修正需通过轮速控制接口，不能绕过车型碰撞模型')
            status=self._status()
            result=self._apply('rules',dict(status=status,penalty_seconds=self.penalty_seconds))
            if status in ('collision','stopped','timeout','off_track') and result['status']!=status:
                raise ValueError('评分插件不能清除停止或碰撞状态')
            if result['status'] not in TERMINAL|{'ready','running','passed'}:raise ValueError('插件返回未知比赛状态')
            penalty=float(result['penalty_seconds'])
            if not math.isfinite(penalty) or penalty<0:raise ValueError('罚时必须是非负有限数值')
            self.penalty_seconds=penalty
            if result['status'] in ('passed','completed'):self.kernel.status='completed' if self.drive_model=='differential' else 'passed'
            elif result['status']=='stopped':self.kernel.status='stopped'
            self._emit('after_step')
            if self.kernel.tick%10==0:self.samples.append(self.telemetry())
            if self.replay:
                self.replay.frame(self._last_pixels if self.workspace_vision else None)
                self.replay.sample(self.time,self.vl,self.vr,math.degrees(self.yawrate),final=self._status() in TERMINAL)
                if self._status() in TERMINAL:self.replay.close(self._status())
            if self._status()=='completed':self._emit('lap',1)
        self._emit('tick',ticks)
        return self.snapshot()

    def _status(self):
        status=self.kernel.status
        return 'completed' if status=='passed' else status

    def telemetry(self):
        if self.drive_model=='differential':return self.differential.telemetry()
        row=self.legacy.telemetry()
        return dict(time_s=self.time,x_m=self.x,y_m=self.y,yaw_deg=math.degrees(self.yaw),
                    left_m_s=self.vl,right_m_s=self.vr,speed_m_s=(self.vl+self.vr)/2,
                    yawrate_deg_s=math.degrees(self.yawrate),line_valid=bool(row['line_valid']),
                    line_error=row['visual_error'],fan_command=max(0,(row['fan_command']-500)/500),
                    adc_l=row['adc_l'],adc_r=row['adc_r'],steer_deg=row['steer_deg'],passed_gates=len(self.legacy.gate_passes))

    def legacy_snapshot(self,native=None):
        state=self.telemetry()
        return {**state,**dict(t=self.time,x=self.x,y=self.y,speed=state['speed_m_s'],config=self.cfg,
                status=self._status(),adc_l=state.get('adc_l',0),adc_r=state.get('adc_r',0),
                trace=self.kernel.trace,events=self.events,controller_error=self.controller_error)}

    def snapshot(self):
        if self.drive_model=='differential':native=self.differential.snapshot()
        else:
            old=self.legacy.snapshot()
            native=dict(status=self._status(),error=old['controller_error'],trace=old['trace'],
                        camera_gray=self._gray().reshape(-1).tolist(),user_controller=old['user_controller'],
                        vision=self._vision,collision=None,collision_test=None,progress_m=max(0,self.progress-self.legacy.start_progress),
                        route_length_m=self.track.length,obstacle_contacts=[],active_obstacle_contacts=[],
                        demonstration_warning='原版舵机模型与矩形线圈电磁接收；不等于实车验证。')
        native.update(config=dict(self.config),state=self.telemetry(),recording=bool(self.replay and self.replay.run),
                      recording_error=self.replay.error if self.replay else '',drive_model=self.drive_model,
                      penalty_seconds=self.penalty_seconds,total_seconds=self.time+self.penalty_seconds)
        if self.runtime and self.runtime.has_filter('snapshot'):
            base=self.legacy_snapshot(native)
            augmented=self._apply('snapshot',base)
            native.update({key:value for key,value in augmented.items() if key not in base})
        return native

    def stop(self):
        if self.drive_model=='differential':self.differential.stop()
        else:
            self.legacy.status='stopped';self.legacy.vl=self.legacy.vr=self.legacy.yawrate=0.
        if self.replay:self.replay.close('stopped')
        return self.snapshot()
    def csv(self):return self._apply('export',self.kernel.csv())
    def prepare_collision_test(self,scenario,speed):
        if self.drive_model!='differential':raise ValueError('砖障连续碰撞验证适用于三轮车型；原版保留门框碰撞判定')
        self.differential.prepare_collision_test(scenario,speed)
        self.config.update(self.differential.config)
        if self.replay:self.replay.reset()
        return self.snapshot()
    def load_plugin(self,item):
        if item['kind']!='track':raise ValueError('本体可安装场地包；当前统一车型适配器载入白道格式，其他场地需相应场地引擎')
        if self.drive_model!='differential':raise ValueError('白道插件目前由三轮赛道适配器载入，请切换三轮车型')
        from track import Track
        data=dict(units='m',title=item['name'],route=dict(points=item['track']['points'],closed=True),
                  road_width_m=item['track']['width_m'],features=[])
        track=Track.from_data(data,name=item['id']+'.json')
        from differential import Simulator
        candidate=Simulator(track);candidate._owner=self;candidate.plugin_bridge=self
        previous=self.differential
        self.differential=candidate;self.track=track
        try:result=self.reset({'mode':'demo'})
        except Exception:self.differential=previous;self.track=previous.track;candidate.close();raise
        previous.close();self._selected_track=item['id']
        return result
    def close(self):
        if self.replay:self.replay.close('shutdown')
        self.differential.close()
        if self.legacy:self.legacy.close()
