def setup(ctx):
    increment = ctx.require('demo.counter')
    ctx.provide('demo.read', increment)
    ctx.log('counter dependency is ready')
