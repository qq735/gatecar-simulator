"""Official legacy vehicle implementation, retaining V1 application compatibility."""
import base64
import hashlib
import io
import json
import math
from pathlib import Path
import zipfile

import numpy as np
from integrations.plugin_sensors import SensorBridge
from gatecar_plugins.sensors import SensorError
from gatecar_plugins.controllers import ControllerCompatibilityError

DT=.005
TERMINAL={'completed','stopped','collision','timeout','off_track'}
ALIASES={'motor_max_speed':'max_wheel_speed_m_s','wheelbase':'wheelbase_m',
         'track_width':'track_width_m','camera_h':'camera_height_m'}


class UnifiedAdapter:
    name='unified'
    capabilities={'engines':['differential','front_steer'],'active_engine':'differential','track':True,'scene_map':True,'open_field':True,
                  'map':True,'course':True,'route':True,
                  'camera_sizes':[[80,60],[188,120]],'persistent_replay':True,
                  'magnetic':False}

    def __init__(self,get_sim):self.get_sim=get_sim
    def native(self,handler):return self.get_sim(handler)
    def view(self,sim):
        owner=getattr(sim,'_owner',sim)
        return PluginView(owner)
    def load(self,sim,item):return sim.load_plugin(item)
    def restore(self,sim):return sim.clear_plugin()
    def prepare_scene(self,data):
        from integrations.plugin_courses import prepare_scene
        supported={'gate','brick','obstacle','gap','break','interruption','zebra','grid','bump'}
        if not isinstance(data,dict) or any(not isinstance(f,dict) or f.get('kind') not in supported for f in data.get('features',[])):
            raise ValueError('V2 场地包含不支持的场景元素')
        return prepare_scene(data,gate_posts=True)

    def prepare_controller(self,sim,spec,params,model,info):
        from integrations.plugin_controllers import prepare
        return prepare(sim,spec,params,model,info)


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
            camera=owner.sensor_bridge.last_camera
            owner._frame_id=camera['sample_id'] if owner.sensor_bridge.active('camera') and camera else owner._frame_id+1
            owner._last_pixels=frame
        inputs={key:sensors.get(key,0) for key in ('dt_s','time_s','wheelbase_m','track_width_m',
            'counts_per_m','motor_max_speed_m_s','speed_scale','adc_zero','mag_min_sum',
            'adc_l','adc_r','wheel_l','wheel_r','visual_error_deg','frame_new','line_valid','gap_hint','arm','kill')}
        inputs.update(gyro_z_deg_s=-sensors['gyro_z_deg_s'],differential=0,
                      frame_id=owner._frame_id,frame_time_s=owner.camera_capture_time_s,camera_gray=frame if new else None)
        result=self.controller.step(inputs)
        vision=result.get('vision')
        if vision and 'image_rgb' in vision:
            vision={**vision,'image_rgb':base64.b64encode(vision['image_rgb']).decode('ascii')}
        owner._vision=dict(width=188,height=120,frame_id=owner._frame_id,capture_time_s=owner.camera_capture_time_s,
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
        self.sensor_bridge=SensorBridge(self)
        self.drive_model='differential'
        self.config={**self.differential.config,'drive_model':'differential',
                     'legacy_course':'room','gate_mode':'all','penalty_seconds':0.,'legacy_settings':{}}
        self._vision=None;self._frame_id=0;self._last_pixels=None;self._frame_new=False
        self._plugin_events=[];self._selected_track=None;self._selected_data=None
        self.samples=[]
        self.gate_task=None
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
    def camera_capture_time_s(self):
        if self.drive_model=='differential':return self.differential.camera_capture_time_s
        camera=self.sensor_bridge.last_camera
        if self.sensor_bridge.active('camera'):return camera['sampled_at_s'] if camera else 0.
        return self.time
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
                if self.sensor_bridge.active('camera'):
                    self.sensor_bridge.camera_source_id+=1
                    frame={**frame,'_sensor_id':self.sensor_bridge.camera_source_id,'_sensor_time':self.legacy.time}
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
        value=self._apply('sensors',value)
        if self.sensor_bridge.active('gyro') or self.sensor_bridge.active('camera'):
            value=self.sensor_bridge.legacy(value)
            self._frame_new=bool(value['frame_new'])
        return value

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
        # Geometry and configuration validation must not destroy a running setup.
        previous=self.__dict__.copy()
        differential=self.differential.__dict__.copy()
        legacy=self.legacy.__dict__.copy() if self.legacy else None
        runtime=self.runtime
        if runtime:runtime._reset_depth+=1
        self._reset_model=(updates or {}).get('drive_model',self.drive_model)
        try:
            result=self._reset(updates)
            candidate=self.__dict__.pop('_sensor_candidate',None)
            if candidate is not None:self.runtime.sensors.commit(candidate)
            controller=self.__dict__.pop('_controller_candidate',None)
            if controller is not None:self.runtime.controllers.commit(self,controller)
            if self.__dict__.pop('_controller_drop_on_commit',False):
                self.runtime.controllers.forget(self)
                self.runtime.controllers.notice='已切换车型；不兼容的控制器选择已清除。'
            self.sensor_bridge=SensorBridge(self)
            return result
        except Exception:
            controller=self.__dict__.pop('_controller_candidate',None)
            if controller is not None:controller.close()
            candidate=self.__dict__.pop('_sensor_candidate',None)
            if candidate is not None:candidate.close()
            controller_failure=self.__dict__.get('_controller_reset_failure')
            if self.legacy and legacy is None:self.legacy.close()
            self.__dict__.clear();self.__dict__.update(previous)
            self.differential.__dict__.clear();self.differential.__dict__.update(differential)
            if self.legacy and legacy:
                self.legacy.__dict__.clear();self.legacy.__dict__.update(legacy)
                if controller_failure and self.drive_model=='front_steer':
                    self.legacy.status='stopped';self.legacy.vl=self.legacy.vr=self.legacy.yawrate=0.
                    self.legacy.controller_error='控制器复位失败，请修复并重新导入：'+controller_failure
                    self.legacy.output={**self.legacy.output,'enabled':0,'left_pwm':0,'right_pwm':0,'target_l':0,'target_r':0}
            raise
        finally:
            self.__dict__.pop('_reset_model',None)
            self.__dict__.pop('_controller_reset_failure',None)
            self.__dict__.pop('_controller_drop_on_commit',None)
            if runtime:
                runtime._reset_depth-=1
                if not runtime._reset_depth and runtime._host_pending:runtime._host_changed()

    def _filtered_track(self,data):
        from copy import deepcopy
        from integrations.plugin_courses import prepare_scene
        data=self._apply('map',deepcopy(data))
        data=self._apply('course',data)
        if not isinstance(data,dict) or 'route' not in data:raise ValueError('场地过滤器须返回包含 route 的对象')
        data['route']=self._apply('route',data['route'])
        return prepare_scene(data,gate_posts=bool(self._selected_track and self._selected_track.startswith('scene.')),
                             name=(self._selected_track or 'plugin-course')+'.json')

    def _reset(self,updates=None):
        cfg=self._config(updates or {})
        if self.runtime and self.runtime._scene_recovery:
            cfg.update(legacy_settings={},legacy_course='room',gate_mode='all',mode='demo')
        model=cfg['drive_model']
        if self.runtime and self.runtime.controllers.selection and not self.runtime.controllers.suspended:
            try:self._controller_candidate=self.runtime.controllers.prepare(self,model)
            except ControllerCompatibilityError:
                if model==self.drive_model or cfg['mode']=='user_code':raise
                self._controller_drop_on_commit=True
        if self.runtime:self._sensor_candidate=self.runtime.sensors.prepare(model,cfg['seed'])
        if self.runtime and not self.runtime._scene_recovery and model!=self.drive_model:
            self.runtime.scenes.check_model(model)
        custom=self._selected_data is not None or bool(self.runtime and any(self.runtime.has_filter(stage) for stage in ('map','course','route')))
        if model=='differential':
            from collision import CollisionWorld
            track=self._filtered_track(self._selected_data or self.original_track.data) if custom else self.original_track
            self.differential.track=track
            self.differential.world=CollisionWorld(track.room,track.features,solid_boundary=track.data.get('environment')!='open_field')
            self.differential._bricks=self.differential.world.bricks
            native={k:cfg[k] for k in self.differential.config}
            controller=self.__dict__.get('_controller_candidate')
            if controller is not None:
                controller.replaced=self.differential.controller
                self.differential.controller=controller.controller
                self.differential.workspace_active=controller.workspace
                self.differential.import_info=controller.info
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
            override=None
            if custom:
                from integrations.plugin_courses import TrackCourse
                from simulation import make_course,validate
                from types import SimpleNamespace
                native=validate(native)
                data=self._selected_data
                if data is None:
                    course=make_course(native)
                    sx,sy,heading=course.start or (native['start_x'],native['start_y'],0.)
                    preview=SimpleNamespace(course=course,cfg=native,
                        gates=getattr(course,'gates',[dict(course.gate,id='single',name='电磁门')]),
                        x=sx-native['start_y']*math.sin(heading),y=sy+native['start_y']*math.cos(heading),
                        yaw=heading+math.radians(native['start_yaw_deg']))
                    data=self._legacy_track(preview).data
                track=self._filtered_track(data)
                override=TrackCourse(track)
            self.legacy.course_override=override
            controller=self.__dict__.get('_controller_candidate')
            if controller is not None:
                controller.replaced=self.legacy.user_controller
                self.legacy.user_controller=controller.controller
            try:self.legacy.reset(native)
            except Exception as error:
                if native['controller']=='user_code' and not self.__dict__.get('_controller_candidate'):
                    self._controller_reset_failure=str(error) or type(error).__name__
                raise
            cfg.update(wheelbase_m=self.legacy.cfg['wheelbase'],track_width_m=self.legacy.cfg['track_width'],
                       seed=self.legacy.cfg['seed'],counts_per_m=self.legacy.cfg['counts_per_m'],
                       motor_tau_s=self.legacy.cfg['motor_time_ms']/1000)
            self.track=track if custom else self._legacy_track()
        if self.replay:self.replay.reset()
        self.drive_model=model;self.config=cfg
        self.gate_task=None
        if self.track.data.get('mission',{}).get('kind')=='electromagnetic_gates':
            from integrations.gate_task import GateTask
            self.gate_task=GateTask(self.track.features,self.track.data['mission'],int(cfg['seed']),(self.x,self.y,self.yaw))
        if self.legacy is not None:self.legacy.gate_task=self.gate_task if model=='front_steer' else None
        self.samples=[]
        self._vision=None;self._frame_id=0;self._last_pixels=None;self._frame_new=False
        self._emit('reset')
        result=self.snapshot()
        if self.runtime:
            caps={**self.runtime.adapter.capabilities,'active_engine':model,'magnetic':model=='front_steer'}
            self.runtime.plugin_host.update_capabilities(caps)
            self.runtime._sync_plugin_formats()
        return result

    def _legacy_track(self,legacy=None):
        from track import Track
        from shapely.geometry import LineString
        legacy=self.legacy if legacy is None else legacy
        course=legacy.course
        road=getattr(course,'visible_shape',None)
        if road is None:road=LineString(course.points).buffer(legacy.cfg['road_width']/2)
        shapes=[road] if road.geom_type=='Polygon' else list(road.geoms)
        features=[dict(kind='gate',id=g['id'],label=g['name'],centre=g['centre'],
                       heading_rad=g['heading'],length_m=.1,width_m=legacy.cfg['gate_width']) for g in legacy.gates]
        return Track.from_data(dict(title='原版多电磁门 · 舵机转向',units='m',
            route=dict(points=course.points.tolist(),closed=True),road_width_m=legacy.cfg['road_width'],
            room=dict(vertices=getattr(course,'room',[])),
            road=dict(polygons=[dict(exterior=list(p.exterior.coords),holes=[list(r.coords) for r in p.interiors]) for p in shapes]),
            start=dict(x_m=legacy.x,y_m=legacy.y,yaw_deg=math.degrees(legacy.yaw)),features=features),
            name='legacy-course.json')

    def controller_config(self):
        return {k:self.config[k] for k in ('wheelbase_m','track_width_m','rear_wheel_diameter_m',
                                          'front_wheel_diameter_m','counts_per_m','max_wheel_speed_m_s')}

    def run_workspace(self,files,updates):
        if self.runtime:
            with self.runtime.controllers.manual_import(self):return self._run_workspace(files,updates)
        return self._run_workspace(files,updates)

    def _run_workspace(self,files,updates):
        cfg=self._config(updates)
        if cfg['drive_model']!=self.drive_model:self.reset({**cfg,'mode':'demo'})
        if self.drive_model=='differential':
            session=self.runtime.sensors.prepare(self.drive_model,cfg['seed']) if self.runtime else None
            try:result=self.differential.run_workspace(files,{k:cfg[k] for k in self.differential.config})
            except BaseException:
                if session is not None:session.close()
                raise
            self.config.update(self.differential.config)
            self._commit_sensor_reset(session)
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
        if self.runtime:
            with self.runtime.controllers.manual_import(self):return self._import_python(filename,source)
        return self._import_python(filename,source)

    def _import_python(self,filename,source):
        session=self.runtime.sensors.prepare(self.drive_model,self.config['seed']) if self.runtime else None
        try:
            if self.drive_model=='differential':
                self.differential.import_python(filename,source);self.config.update(self.differential.config)
            else:self.legacy.import_controller(filename,source);self.config['mode']='user_code'
        except BaseException:
            if session is not None:session.close()
            raise
        self._commit_sensor_reset(session)
        if self.replay:self.replay.reset()
        return self.snapshot()

    def _commit_sensor_reset(self,session):
        if session is not None:self.runtime.sensors.commit(session)
        self.sensor_bridge=SensorBridge(self)
        self._frame_id=0;self._frame_new=False;self._last_pixels=None

    def release_plugin_controller(self,prepared):
        prepared.close()
        if self.differential.controller is prepared.controller:
            self.differential.controller=None
            self.differential.workspace_active=False
            self.differential.import_info=None
        if self.legacy and self.legacy.user_controller is prepared.controller:self.legacy.user_controller=None

    def stop_plugin_controller(self):
        self.config['mode']='demo'
        self.differential.config['mode']='demo'
        if self.legacy:self.legacy.cfg['controller']='route_demo'
        return self.stop()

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
        if self.runtime and self.runtime.has_filter('sensors'):
            if 'wheel_l' in value:value=self._apply('sensors',value)
            else:
                legacy={**value,'adc_l':0,'adc_r':0,'wheel_l':value['wheel_l_counts'],
                        'wheel_r':value['wheel_r_counts'],'gyro_z':value['gyro_z_deg_s'],'visual_error':value['line_error']}
                result=self._apply('sensors',legacy)
                value={**value,'wheel_l_counts':result['wheel_l'],'wheel_r_counts':result['wheel_r'],
                       'gyro_z_deg_s':result['gyro_z'],'line_error':result['visual_error']}
        if self.sensor_bridge.active('gyro'):
            value={**value,'gyro_z_deg_s':self.sensor_bridge.gyro(value['gyro_z_deg_s'],sim.tick*DT)}
        if self.runtime and self.runtime.sensors.selection:
            value={**value,'sensor_samples':self.runtime.sensors.session.samples()}
        return value

    def before_control(self,sim):
        if sim.config['mode']!='user_code' and self.sensor_bridge.active('gyro'):
            value=math.degrees(sim.yawrate)+float(sim.rng.normal(0,sim.config['gyro_noise_deg_s']))
            self.sensor_bridge.gyro(value,sim.tick*DT)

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
            old_state=None
            if self.drive_model=='front_steer' and getattr(self.legacy,'course_override',None):
                old_state=self.legacy.__dict__.copy()
                old_state['adc_queue']=self.legacy.adc_queue.copy()
                old_state['camera_queue']=self.legacy.camera_queue.copy()
                lengths={key:len(old_state[key]) for key in ('history','trace','events','gate_passes')}
            try:
                self.kernel.step(1)
                if old_state is not None:self._scene_collision(old_state,lengths)
                self.advance_task()
            except Exception as error:
                self.stop();self._plugin_events.append({'event':str(error),'t':self.time})
                if isinstance(error,SensorError):
                    self.kernel.controller_error=str(error)
                    break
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

    def advance_task(self):
        if self.gate_task is None:return
        task=self.gate_task
        task.before_sample(self.time)
        task.advance(self.time,(self.x,self.y,self.yaw))
        self.penalty_seconds=task.penalty_s
        if task.completed and self.kernel.status=='running':
            self.kernel.status='passed' if self.drive_model=='front_steer' else 'completed'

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
        if self.gate_task is not None:native['gate_task']=self.gate_task.snapshot()
        status=self._status()
        reasons={'off_track':'车辆偏离参考路线超过 1 m，本轮已停止。请检查转向输出与相机输入后重跑。',
                 'collision':'检测到车辆与门框、障碍物或墙面的接触，本轮已停止。',
                 'timeout':'本轮达到 180 s 时间上限。'}
        reason=reasons.get(status,'')
        if status=='stopped' and self.drive_model=='front_steer' and self.events:
            reason=self.events[-1].get('fault','')
        native['stop_reason']=native.get('error') or reason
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
        session=self.runtime.sensors.prepare(self.drive_model,self.config['seed']) if self.runtime else None
        try:self.differential.prepare_collision_test(scenario,speed)
        except BaseException:
            if session is not None:session.close()
            raise
        self._commit_sensor_reset(session)
        self.config.update(self.differential.config)
        if self.replay:self.replay.reset()
        return self.snapshot()
    def load_plugin(self,item):
        from integrations.plugin_courses import scene_data
        result=self.load_scene(scene_data(item),item['id'])
        if self.runtime:self.runtime.scenes.forget()
        return result

    def load_scene(self,data,identifier):
        previous=(self._selected_track,self._selected_data)
        self._selected_data=data;self._selected_track=identifier
        try:return self.reset({'mode':'demo'})
        except Exception:
            self._selected_track,self._selected_data=previous
            raise

    def clear_plugin(self):
        previous=(self._selected_track,self._selected_data)
        self._selected_track=self._selected_data=None
        try:
            result=self.reset({'mode':'demo'})
            if self.runtime:self.runtime.scenes.forget()
            return result
        except Exception:
            self._selected_track,self._selected_data=previous
            raise

    def _scene_collision(self,old_state,lengths):
        from shapely.geometry import box
        from shapely.affinity import rotate,translate
        from shapely.ops import unary_union
        from integrations.plugin_courses import obstacle_shapes
        def body(pose):
            return translate(rotate(box(-.20,-.095,.20,.095),pose[2],use_radians=True),pose[0],pose[1])
        old_pose=tuple(old_state[key] for key in ('x','y','yaw'))
        swept=unary_union([body(old_pose),body((self.x,self.y,self.yaw))]).convex_hull
        boundary_hit=self.track.data.get('environment')!='open_field' and not self.track.room.covers(swept)
        if boundary_hit or any(swept.intersects(shape) for shape in obstacle_shapes(self.track)):
            for key,length in lengths.items():del old_state[key][length:]
            self.legacy.__dict__.update(old_state)
            self.legacy.status='collision'
            self.legacy.vl=self.legacy.vr=self.legacy.yawrate=0.
            self.legacy.output={**self.legacy.output,'enabled':0,'left_pwm':0,'right_pwm':0,'target_l':0,'target_r':0}
            self.legacy.events.append(dict(t=self.time,event='插件场地碰撞',fault='房间边界或障碍物'))
    def close(self):
        if self.replay:self.replay.close('shutdown')
        self.differential.close()
        if self.legacy:self.legacy.close()
