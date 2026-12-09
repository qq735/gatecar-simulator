def setup(ctx):
    state = {'count': 0}
    def increment():
        state['count'] += 1
        return state['count']
    ctx.provide('demo.counter', increment)
