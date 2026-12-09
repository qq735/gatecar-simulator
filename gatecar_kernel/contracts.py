"""Engine-independent, synchronous plugin contracts (Python standard library only)."""
from dataclasses import dataclass
import re
from typing import Callable

VERSION = '2.0.0'
NAME = re.compile(r'[a-z][a-z0-9_.-]{0,95}')
SEMVER = re.compile(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)')
RANGE = re.compile(r'(>=|<=|==|>|<)?\s*((?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*))')


class KernelError(RuntimeError):
    pass


class DependencyError(KernelError):
    pass


def name(value):
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise ValueError('Invalid service/plugin/scope name: '+str(value))
    return value


def version(value):
    if not isinstance(value, str) or not SEMVER.fullmatch(value):
        raise ValueError('Expected major.minor.patch: '+str(value))
    return tuple(map(int, value.split('.')))


def satisfies(current, requirement):
    match = RANGE.fullmatch(requirement) if isinstance(requirement, str) else None
    if match is None:
        raise ValueError('Expected one version comparator: '+str(requirement))
    a, b = version(current), version(match[2])
    return {'==': a == b, '>=': a >= b, '<=': a <= b, '>': a > b, '<': a < b}[match[1] or '==']


@dataclass(frozen=True)
class Service:
    name: str
    version: str = '1.0.0'

    def __post_init__(self):
        name(self.name)
        version(self.version)


@dataclass(frozen=True)
class Dependency:
    name: str
    version: str = '>=1.0.0'
    optional: bool = False

    def __post_init__(self):
        name(self.name)
        satisfies('0.0.0', self.version)
        if type(self.optional) is not bool:
            raise ValueError('optional must be boolean')


@dataclass(frozen=True)
class Plugin:
    id: str
    setup: Callable
    version: str = '1.0.0'
    provides: tuple[Service, ...] = ()
    inject: tuple[Dependency, ...] = ()

    def __post_init__(self):
        name(self.id)
        version(self.version)
        if not callable(self.setup):
            raise ValueError('setup must be callable')
        object.__setattr__(self, 'provides', tuple(self.provides))
        object.__setattr__(self, 'inject', tuple(self.inject))
        for entries, kind in ((self.provides, Service), (self.inject, Dependency)):
            if any(not isinstance(x, kind) for x in entries) or len({x.name for x in entries}) != len(entries):
                raise ValueError('Duplicate or invalid service declarations')
