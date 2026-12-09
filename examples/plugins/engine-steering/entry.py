from gatecar_plugins.engines.native import steering_definition


def setup(ctx):
    ctx.provide('engine.steering', steering_definition(ctx.require('storage.replays')))
