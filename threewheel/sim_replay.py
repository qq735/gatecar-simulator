"""Record simulator motion and the frames delivered to the controller."""
import base64
import math

from replay_store import EncoderGyroOdometry


class SimulationReplay:
    def __init__(self, store, simulator):
        self.store = store
        self.sim = simulator
        self.run = None
        self.error = ''
        self.attempted = False
        self.odometry = None
        self.origin = None

    def start(self):
        if self.attempted:
            return
        self.attempted = True
        sim = self.sim
        try:
            mode = {'demo': '理想路线', 'manual': '手动轮速', 'user_code': '用户算法',
                    'native_c':'原版 C 控制器','sensor_reference':'磁传感器参考'}[sim.config['mode']]
            self.run = self.store.begin('simulation', '仿真 · ' + mode,
                                        {'track': sim.track.data.get('title', ''), 'map_sha256': sim.track.source_map_sha256,
                                         'config': dict(sim.config), 'collision_test': sim.collision_test,
                                         'sensor_pipeline': sim.runtime.sensors.session.metadata() if getattr(sim,'runtime',None) else [],
                                         'controller_plugin': sim.runtime.controllers.metadata() if getattr(sim,'runtime',None) else None,
                                         'scene_plugin': sim.runtime.scene_metadata() if getattr(sim,'runtime',None) else None})
            self.origin = (sim.x, sim.y, sim.yaw)
            self.odometry = EncoderGyroOdometry(track_width_m=sim.config['track_width_m'])
            self.sample(0., 0., 0., 0.)
        except (OSError, ValueError, RuntimeError) as exc:
            self.fail(exc)

    def sample(self, time_s, left_m_s, right_m_s, gyro_deg_s, *, final=False):
        if self.run is None or self.run.closed:
            return
        try:
            x, y, angle = self.odometry.update(time_s, left_m_s, right_m_s, gyro_deg_s)
            ox, oy, yaw = self.origin
            cs, sn = math.cos(yaw), math.sin(yaw)
            sim = self.sim
            self.run.sample(time_s, pose=[sim.x, sim.y, math.degrees(sim.yaw)],
                            estimate=[ox+x*cs-y*sn, oy+x*sn+y*cs, math.degrees(yaw)+angle],
                            channels=dict(left_m_s=left_m_s, right_m_s=right_m_s, yaw_deg_s=gyro_deg_s),
                            force=final)
        except (OSError, ValueError, RuntimeError) as exc:
            self.fail(exc)

    def frame(self, raw):
        sim = self.sim
        if self.run is None or self.run.closed or not sim.camera_frame_new:
            return
        try:
            vision = sim.workspace_vision
            width, height = (vision['width'], vision['height']) if vision else (80, 60)
            stamp = sim.camera_capture_time_s
            self.run.frame(stamp, width, height, 'gray8', raw if raw is not None else sim.camera.tobytes())
            rgb = (vision['debug'] or {}).get('image_rgb') if vision else None
            if rgb:
                self.run.frame(stamp, width, height, 'rgb24', base64.b64decode(rgb), kind='processed')
        except (OSError, ValueError, RuntimeError) as exc:
            self.fail(exc)

    def close(self, reason):
        if self.run is not None:
            run, self.run = self.run, None
            try:
                run.close(reason)
            except (OSError, ValueError, RuntimeError) as exc:
                self.error = '保存回放失败：' + str(exc)

    def reset(self):
        self.close('reset')
        self.attempted = False
        self.error = ''

    def fail(self, exc):
        self.close('record_error')
        self.error = '录制回放失败：' + str(exc)
