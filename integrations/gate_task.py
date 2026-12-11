"""Seeded electromagnetic gate task; scene truth never enters controller input."""
import math
import random


class GateTask:
    def __init__(self,features,options,seed,pose):
        self.gates=[f for f in features if f['kind']=='gate']
        if not self.gates:raise ValueError('电磁门任务至少需要一扇门')
        self.rng=random.Random(seed);self.options=dict(options)
        self.interval=self._range('switch_interval_s',(3,7),.1,180)
        self.blackout_range=self._range('blackout_s',(.5,2.5),.5,2.5)
        for key in ('blackout_probability','hold_probability'):
            value=options.get(key,.25)
            if type(value) not in (int,float) or not 0<=value<=1:raise ValueError('无效的任务概率：'+key)
        self.active=self.rng.randrange(len(self.gates));self.resume_gate=self.active
        self.next_change=self.rng.uniform(*self.interval);self.blackout_until=None
        self.visited=set();self.passes=[];self.events=[];self.penalty_s=0.;self.inactive_streak=0
        self.last_pose=list(pose);self.completed=False
        self.pending={};self.last_cross={}

    def _range(self,key,default,low,high):
        values=self.options.get(key,default)
        if not isinstance(values,(list,tuple)) or len(values)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) for v in values) or not low<=values[0]<=values[1]<=high:
            raise ValueError('无效的任务时间范围：'+key)
        return values

    def _event(self,time,kind,**values):
        self.events.append(dict(time_s=round(time,5),event=kind,**values))
        self.events=self.events[-256:]

    def _choose(self,time,allow_hold=True):
        previous=self.active if self.active is not None else self.resume_gate
        hold=allow_hold and self.rng.random()<self.options.get('hold_probability',.25)
        others=[i for i in range(len(self.gates)) if i!=previous]
        self.active=previous if hold or not others else self.rng.choice(others)
        self.resume_gate=self.active;self.next_change=time+self.rng.uniform(*self.interval)
        self._event(time,'hold' if self.active==previous else 'switch',gate_id=self.gates[self.active]['id'])

    def before_sample(self,time):
        if self.completed:return
        if self.blackout_until is not None:
            if time<self.blackout_until:return
            self.active=self.resume_gate;self.blackout_until=None
            self.next_change=time+self.rng.uniform(*self.interval)
            self._event(time,'resume',gate_id=self.gates[self.active]['id'])
        if time+1e-9<self.next_change:return
        if self.rng.random()<self.options.get('blackout_probability',.25):
            self.resume_gate=self.active;self.active=None
            self.blackout_until=time+self.rng.uniform(*self.blackout_range)
            self._event(time,'blackout',duration_s=self.blackout_until-time)
        else:self._choose(time,allow_hold=False)

    @staticmethod
    def local(gate,pose):
        a=gate.get('heading_rad',0);dx=pose[0]-gate['centre'][0];dy=pose[1]-gate['centre'][1]
        return dx*math.cos(a)+dy*math.sin(a),-dx*math.sin(a)+dy*math.cos(a)

    def advance(self,time,pose,half_length=.20,half_width=.095):
        # Latch the powered state at the gate plane, count only after the rear
        # clears. A transmitter may switch in the meantime.
        for index,gate in enumerate(self.gates):
            old_u,old_v=self.local(gate,self.last_pose);u,v=self.local(gate,pose)
            relative=pose[2]-gate.get('heading_rad',0)
            lateral=half_width*abs(math.cos(relative))+half_length*abs(math.sin(relative))
            longitudinal=half_length*abs(math.cos(relative))+half_width*abs(math.sin(relative))
            crossed=(old_u<0<=u) or (old_u>0>=u)
            if crossed and abs(v)+lateral<gate['width_m']/2 and time-self.last_cross.get(index,-1e6)>.3:
                self.pending[index]=(1 if u>old_u else -1,index==self.active)
            pending=self.pending.get(index)
            if pending:
                direction,powered=pending
                if abs(v)+lateral>=gate['width_m']/2 or direction*u<-.01:
                    del self.pending[index]
                elif direction*u>longitudinal+.025:
                    del self.pending[index];self.last_cross[index]=time
                    self.passes.append(dict(gate_id=gate['id'],time_s=round(time,5),powered=powered))
                    self._event(time,'pass',gate_id=gate['id'],powered=powered)
                    if powered:
                        self.visited.add(gate['id']);self.inactive_streak=0
                        self._choose(time)
                    else:
                        self.inactive_streak+=1
                        if self.inactive_streak>=2:self.penalty_s+=30;self._event(time,'inactive-penalty',seconds=30)
                    self.completed=len(self.visited)==len(self.gates)
        self.last_pose=list(pose)

    def snapshot(self):
        return dict(active_gate_id=None if self.active is None else self.gates[self.active]['id'],
            blackout=self.active is None,blackout_until_s=self.blackout_until,visited_gate_ids=sorted(self.visited),
            required_gates=len(self.gates),powered_passes=sum(p['powered'] for p in self.passes),
            total_passes=len(self.passes),penalty_s=self.penalty_s,completed=self.completed,events=list(self.events))
