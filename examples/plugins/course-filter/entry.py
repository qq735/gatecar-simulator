def setup(host):
    def wider(sim, course):
        course.pop('road', None)
        course['road_width_m'] = .5
        return course
    host.filter('course', wider)
