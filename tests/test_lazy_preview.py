import os
import subprocess
import sys


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_importing_main_does_not_load_qt_webengine():
    # Qt WebEngine (Chromium) is the slowest part of starting the app; it must only load when
    # the preview is first shown. A subprocess, because other tests may already have loaded it.
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, main; print(any(m.startswith('PySide6.QtWebEngine') for m in sys.modules))",
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines()[-1] == "False"
