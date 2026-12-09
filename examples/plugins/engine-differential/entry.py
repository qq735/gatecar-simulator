from gatecar_plugins.engines.native import differential_definition


def setup(ctx):
    ctx.provide('engine.differential', differential_definition(ctx.require('storage.replays')))
