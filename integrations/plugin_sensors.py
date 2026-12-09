"""Translate native camera/gyro conventions at the existing controller boundary."""
import numpy as np

from gatecar_plugins.sensors import SAMPLE, UNITS


class SensorBridge:
    def __init__(self,owner):
        self.owner=owner
        self.camera_source_id=0
        self.last_camera=None
        self.last_gyro=0.
        self.gyro_tick=None

    def active(self,sensor):
        return bool(self.owner.runtime and self.owner.runtime.sensors.session.active(sensor))

    def packet(self,sensor,value,identifier,stamp,now):
        return dict(schema=SAMPLE,sensor=sensor,engine=self.owner.drive_model,unit=UNITS[sensor],
                    sample_id=identifier,sampled_at_s=stamp,delivered_at_s=now,valid=True,value=value)

    def camera(self,frame,valid,error,identifier,stamp,now,gap=False):
        packet=None
        if frame is not None:
            height,width=frame.shape
            packet=self.packet('camera',dict(width=width,height=height,pixels=frame.reshape(-1).tolist(),
                               line_valid=bool(valid),line_error=float(error),gap_hint=bool(gap)),identifier,stamp,now)
        result=self.owner.runtime.sensors.session.process('camera',packet,now)
        if result is not None and result['valid']:
            self.last_camera=result
            return result
        return None

    def gyro(self,value,now):
        # Native user/workspace APIs may read a sensor more than once per tick.
        # One sample and one random draw per simulated tick is the contract.
        tick=int(round(now/.005))
        if self.gyro_tick!=tick:
            packet=self.packet('gyro',float(value),tick,now,now)
            result=self.owner.runtime.sensors.session.process('gyro',packet,now)
            if result is not None and result['valid']:self.last_gyro=float(result['value'])
            self.gyro_tick=tick
        return self.last_gyro

    def legacy(self,value):
        owner=self.owner
        now=owner.legacy.time
        if self.active('gyro'):
            value={**value,'gyro_z':-self.gyro(-value['gyro_z'],now)}
        if self.active('camera'):
            source=owner.legacy.current_frame
            raw=np.asarray(source['mask'],dtype=np.uint8).reshape(60,80) if value['frame_new'] else None
            result=self.camera(raw,value['line_valid'],value['visual_error'],source.get('_sensor_id',0),
                               source.get('_sensor_time',now),now,value['gap_hint'])
            if self.last_camera:
                camera=self.last_camera['value']
                owner.legacy.current_frame=dict(mask=camera['pixels'],error=camera['line_error'],
                                               line=camera['line_valid'],gap=camera['gap_hint'])
            else:
                owner.legacy.current_frame=dict(mask=[0]*4800,error=0.,line=False,gap=False)
            camera=owner.legacy.current_frame
            value={**value,'visual_error':camera['error'],'line_valid':int(camera['line']),
                   'gap_hint':int(camera['gap']),'frame_new':int(result is not None)}
        return value
