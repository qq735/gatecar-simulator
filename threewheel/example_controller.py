"""差速视觉起点示例：未实现八字、环岛、断路或障碍完整策略。"""
def reset(config):
    return {'track':config['track_width_m'],'last_error':0.0}

def step(sensors,state):
    if not sensors['line_valid']:
        return {'left_speed_m_s':0,'right_speed_m_s':0,'enabled':False}
    # 图像右侧白道更多时应向右转。数学正yaw为逆时针，右转需要左轮更快。
    error=sensors['line_error']
    speed=.30
    omega=-1.7*error
    half=state['track']/2
    return {'left_speed_m_s':speed-omega*half,'right_speed_m_s':speed+omega*half,
            'enabled':True,'fan':0.0}
