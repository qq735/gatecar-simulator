"""Small one-file desktop stand-in for the Windows installer integration test."""
import json
import os
from pathlib import Path
import sys
import time

from gatecar_updates.manager import Updater, digest


def main():
    data = Path(sys.argv[sys.argv.index('--data-dir') + 1])
    runtime = Path(sys._MEIPASS)
    if '--prepare-test-update' in sys.argv:
        (data / 'old-runtime.txt').write_text(str(runtime), encoding='utf-8')
        # The updater must work even if its caller is using a bundled resource as cwd.
        os.chdir(runtime)
        updater = Updater(data, app_data_root=data, desktop=True)
        package = data / 'package.exe'
        updater._launch_installer({'path': package, 'sha256': digest(package), 'version': '1.2.3'})
        return 0

    if '--update-health' in sys.argv:
        marker = Path(sys.argv[sys.argv.index('--update-health') + 1])
        (data / 'new-runtime.txt').write_text(str(runtime), encoding='utf-8')
        if (data / 'simulate-unhealthy').exists():
            return 3
        marker.write_text(json.dumps({'ok': True, 'version': '1.2.3'}))
        time.sleep(2)  # Give the installer time to observe a healthy, live application.
    else:
        (data / 'rollback-runtime.txt').write_text(str(runtime), encoding='utf-8')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
