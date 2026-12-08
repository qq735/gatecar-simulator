def setup(host):
    def camera(sim, frame):
        if 2 <= sim.time < 2.5:
            frame.update(line=False, error=0., mask=[[0]*80 for _ in range(60)])
        return frame

    def sensors(sim, values):
        values['wheel_l'] *= .98
        values['wheel_r'] *= 1.02
        if 4 <= sim.time < 4.5:
            values['adc_l'] = values['adc_r'] = 0
        return values

    host.filter('camera', camera)
    host.filter('sensors', sensors)
