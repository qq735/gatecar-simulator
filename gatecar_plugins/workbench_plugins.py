"""Installed V2 management over the existing application kernel.

Construction is side-effect free. The first request starts discovery after the
application setup transaction, and no operation waits on the lifecycle lock.
"""
from contextlib import contextmanager

from .v2 import V2Host


class InstalledV2:
    def __init__(self, kernel, legacy_service, shared_state):
        self.kernel = kernel
        self.legacy = legacy_service
        self.shared = shared_state
        self.closed = False
        # A reconstructed workbench is created during setup, before the kernel
        # resumes its waiting consumers. Refresh only metadata here so old
        # setup closures validate the new model before allocating resources.
        # Actual disable/save operations wait for an ordinary request.
        host = self.shared.get('host')
        if host is not None and host.kernel is kernel:
            capabilities = dict(legacy_service.provides().get('engine:capabilities', {}))
            if host.capabilities != capabilities:
                self.shared['capabilities_dirty'] = True
                host.capabilities = capabilities

    @property
    def host(self):
        return self.shared.get('host')

    @property
    def records(self):
        return self.host.records if self.host is not None else {}

    @property
    def invalid(self):
        return self.host.invalid if self.host is not None else {}

    @contextmanager
    def _operation(self):
        if self.closed:
            raise RuntimeError('Installed plugin manager closed')
        # Snapshot V1 data before taking the kernel lock. V1 calls may be inside
        # the session lock; kernel cleanup must never wait on a request that is
        # blocking for a lifecycle lock while holding another resource lock.
        rows = self.legacy.list()
        capabilities = dict(self.legacy.provides().get('engine:capabilities', {}))
        if not self.kernel._lock.acquire(blocking=False):
            raise RuntimeError('Plugin lifecycle busy; retry the request')
        try:
            if self.closed or self.kernel.root.closed:
                raise RuntimeError('Installed plugin manager closed')
            if self.kernel._changing or self.kernel._dispatching:
                raise RuntimeError('Plugin lifecycle busy; retry after application startup')
            if self.host is None:
                owned = self.shared.setdefault('owned', {})
                reserved = {name for name, spec in self.kernel.root.specs.items() if owned.get(name) is not spec}
                self.shared['host'] = V2Host(self.kernel, self.legacy.root, capabilities,
                    legacy_catalog=lambda:rows, reserved_ids=reserved, managed_dependency='application.workbench')
            elif self.host.kernel is not self.kernel:
                raise RuntimeError('Installed plugin state belongs to another kernel')
            self.host.legacy_catalog = lambda:rows
            if self.shared.get('capabilities_dirty') or self.host.capabilities != capabilities:
                self.host.update_capabilities(capabilities)
                self.shared['capabilities_dirty'] = False
            yield self.host
        finally:
            if self.host is not None:
                self.shared['owned'] = dict(self.host.owned_specs)
            self.kernel._lock.release()

    def ensure(self):
        with self._operation() as host:
            return host

    def guard_id(self, identifier):
        with self._operation() as host:
            host.guard_id(identifier)

    def rescan(self):
        with self._operation() as host:
            return host.rescan()

    def list(self):
        with self._operation() as host:
            return host.list()

    def enable(self, identifier):
        with self._operation() as host:
            return host.enable(identifier)

    def disable(self, identifier):
        with self._operation() as host:
            return host.disable(identifier)

    def reload(self, identifier):
        with self._operation() as host:
            return host.reload(identifier)

    def enable_all(self):
        with self._operation() as host:
            return host.enable_all()

    def disable_all(self):
        with self._operation() as host:
            return {identifier:host.disable(identifier) for identifier in list(host.records)}

    def close(self):
        # Managed specs depend on application.workbench. Kernel disposal stops
        # them first. Do not reenter root.remove here or erase persisted intent.
        self.closed = True
