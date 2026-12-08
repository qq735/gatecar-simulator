"""Application resources are read-only; user state lives beside the EXE."""
from pathlib import Path
import os,sys

RESOURCE_ROOT=Path(__file__).resolve().parent
DATA_ROOT=Path(os.environ['GATECAR_DATA_HOME']).resolve() if os.environ.get('GATECAR_DATA_HOME') else (Path(sys.executable).resolve().parent/'GateCar-data' if getattr(sys,'frozen',False) else RESOURCE_ROOT)
BUILD_ROOT=DATA_ROOT/'build'
