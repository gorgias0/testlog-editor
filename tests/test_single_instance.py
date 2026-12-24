import os
import subprocess
import sys
import tempfile
import time
import uuid

from single_instance import instance_key


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# One process: acquire, report, then (depending on the mode) serve activation requests for a
# while, exit cleanly, or die without cleaning up (os._exit leaves the lock and socket behind).
INSTANCE = r"""
import os, sys, time
from PySide6.QtCore import QCoreApplication
from single_instance import SingleInstance
key, lock_dir, mode, start_at = sys.argv[1], sys.argv[2], sys.argv[3], float(sys.argv[4])
app = QCoreApplication(sys.argv)
while time.time() < start_at:
    time.sleep(0.001)
instance = SingleInstance(key, lock_dir=lock_dir)
received = []
instance.activation_requested.connect(received.append)
primary = instance.acquire("token-" + mode, wait_ms=3000)
print("primary" if primary else "secondary", flush=True)
if mode == "crash" and primary:
    os._exit(1)
if primary:
    end = time.time() + float(os.environ.get("SERVE_SECONDS", "3"))
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)
    print("received", received, flush=True)
"""


def _start(key, lock_dir, mode, start_at, serve_seconds=3):
    return subprocess.Popen(
        [sys.executable, "-c", INSTANCE, key, lock_dir, mode, str(start_at)],
        cwd=REPO_ROOT,
        env=dict(os.environ, QT_QPA_PLATFORM="offscreen", SERVE_SECONDS=str(serve_seconds)),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _key():
    return f"testlog-editor-test-{uuid.uuid4().hex[:12]}"


def test_instance_key_depends_on_user_and_settings_file():
    key = instance_key("daniel", "/home/daniel/.config/TestLog Editor/TestLog Editor.conf")
    assert key == instance_key("daniel", "/home/daniel/.config/TestLog Editor/TestLog Editor.conf")
    assert key != instance_key("daniel", "/tmp/scratch/cfg/TestLog Editor/TestLog Editor.conf")
    assert key != instance_key("other", "/home/daniel/.config/TestLog Editor/TestLog Editor.conf")
    assert key.startswith("testlog-editor-") and len(key) == len("testlog-editor-") + 16


def test_launches_at_the_same_moment_give_exactly_one_running_app():
    key = _key()
    with tempfile.TemporaryDirectory() as lock_dir:
        start_at = time.time() + 1.5  # all three wait for the same moment after starting Python
        processes = [_start(key, lock_dir, f"p{i}", start_at) for i in range(3)]
        outputs = [p.communicate(timeout=60)[0].split() for p in processes]
    roles = [out[0] for out in outputs]
    assert sorted(roles) == ["primary", "secondary", "secondary"], outputs
    # The two later launches reached the first one with their tokens.
    primary_output = " ".join(outputs[roles.index("primary")])
    assert primary_output.count("token-p") == 2, primary_output


def test_a_crashed_app_does_not_block_the_next_launch():
    key = _key()
    with tempfile.TemporaryDirectory() as lock_dir:
        crashed = _start(key, lock_dir, "crash", time.time())
        assert crashed.communicate(timeout=60)[0].strip() == "primary"
        assert crashed.returncode == 1
        assert any(name.endswith(".lock") for name in os.listdir(lock_dir))  # left behind
        after = _start(key, lock_dir, "after", time.time(), serve_seconds=0)
        assert after.communicate(timeout=60)[0].split()[0] == "primary"


def test_second_launch_waits_for_a_first_one_that_is_still_starting():
    # The first holds the lock at once but only answers after it has processed events; the
    # second, started right after, must not give up or start a second app.
    key = _key()
    with tempfile.TemporaryDirectory() as lock_dir:
        first = _start(key, lock_dir, "first", time.time())
        time.sleep(0.8)
        second = _start(key, lock_dir, "second", time.time())
        assert second.communicate(timeout=60)[0].strip() == "secondary"
        out = first.communicate(timeout=60)[0]
    assert out.split()[0] == "primary" and "token-second" in out, out
