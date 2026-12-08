"""Resource and writable storage locations owned by the plugin module."""
import os
from pathlib import Path
import sys

RESOURCE_ROOT = Path(__file__).resolve().parent
DATA_ROOT = RESOURCE_ROOT.parent / 'build' / 'plugin-default'
BUILD_ROOT = DATA_ROOT
PLUGIN_ROOT = DATA_ROOT / 'plugins'


def profile_root(profile, app_root):
    if os.environ.get('GATECAR_PLUGIN_HOME'):
        return Path(os.environ['GATECAR_PLUGIN_HOME']).expanduser().resolve() / profile
    return Path(app_root) / 'build' / 'plugin-profile'
