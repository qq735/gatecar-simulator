def setup(host):
    def config(sim, data):
        data['motor_max_speed'] = 3.
        return data

    def control(sim, output):
        output['left_pwm'] = max(-3500, min(3500, output['left_pwm']))
        output['right_pwm'] = max(-3500, min(3500, output['right_pwm']))
        return output

    def route(sim, points):
        # Keep gate order and interpolate the existing route.
        result = []
        for first, second in zip(points, points[1:]):
            result.extend([first, [(first[0]+second[0])/2, (first[1]+second[1])/2]])
        return result + [points[-1]]

    host.filter('config', config)
    host.filter('control', control)
    host.filter('route', route)
    host.vehicle('training', '训练车体', 'training.glb')
