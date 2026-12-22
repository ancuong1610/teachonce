"""Tests for the cross-process container lock in app.trial_runner."""

import os
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
from threading import Event, Thread

import pytest

from app import trial_runner


def _backend_env() -> dict[str, str]:
    env = os.environ.copy()
    backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{backend_dir}:{existing}" if existing else backend_dir
    return env


@pytest.mark.skipif(trial_runner.fcntl is None, reason="POSIX flock only")
def test_two_processes_compete_for_container_lock(tmp_path, monkeypatch):
    lock_dir = tmp_path / "locks"
    monkeypatch.setattr(trial_runner, "_container_lock_dir", lambda: str(lock_dir))
    container = "cross-proc-test-container"
    ready_file = tmp_path / "ready"
    release_file = tmp_path / "release"

    holder_code = textwrap.dedent(f"""
        import pathlib, time
        from app import trial_runner
        trial_runner._container_lock_dir = lambda: {str(lock_dir)!r}
        with trial_runner._acquire_container_lock({container!r}, None) as acquired:
            assert acquired
            pathlib.Path({str(ready_file)!r}).write_text("held")
            while not pathlib.Path({str(release_file)!r}).exists():
                time.sleep(0.02)
    """)

    contender_code = textwrap.dedent(f"""
        import sys
        from app import trial_runner
        trial_runner._container_lock_dir = lambda: {str(lock_dir)!r}
        timeout = float(sys.argv[1]) if sys.argv[1] != "none" else None
        with trial_runner._acquire_container_lock({container!r}, timeout) as acquired:
            print("acquired" if acquired else "busy")
    """)

    holder = subprocess.Popen(
        [sys.executable, "-c", holder_code],
        env=_backend_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 5
        while not ready_file.exists():
            assert time.monotonic() < deadline, "holder process did not acquire lock"
            time.sleep(0.02)

        busy = subprocess.run(
            [sys.executable, "-c", contender_code, "0.05"],
            env=_backend_env(),
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        assert busy.stdout.strip() == "busy"

        # Directory is owner-only (0700) and lock filename is hash-derived.
        dir_mode = stat.S_IMODE(os.lstat(lock_dir).st_mode)
        assert dir_mode == 0o700
        entries = list(lock_dir.iterdir())
        assert len(entries) == 1
        assert container not in entries[0].name

        # Release holder and verify contender waiting without timeout acquires next.
        waiter = subprocess.Popen(
            [sys.executable, "-c", contender_code, "none"],
            env=_backend_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        time.sleep(0.05)
        release_file.write_text("go")
        out, err = waiter.communicate(timeout=5)
        assert waiter.returncode == 0, err
        assert out.strip() == "acquired"
    finally:
        release_file.write_text("go")
        holder.communicate(timeout=5)
    assert holder.returncode == 0


@pytest.mark.skipif(trial_runner.fcntl is None, reason="POSIX flock only")
def test_killed_process_releases_flock(tmp_path, monkeypatch):
    lock_dir = tmp_path / "locks"
    monkeypatch.setattr(trial_runner, "_container_lock_dir", lambda: str(lock_dir))
    container = "killed-proc-test-container"
    ready_file = tmp_path / "ready"

    holder_code = textwrap.dedent(f"""
        import pathlib, time
        from app import trial_runner
        trial_runner._container_lock_dir = lambda: {str(lock_dir)!r}
        with trial_runner._acquire_container_lock({container!r}, None) as acquired:
            assert acquired
            pathlib.Path({str(ready_file)!r}).write_text("held")
            time.sleep(30)
    """)

    holder = subprocess.Popen(
        [sys.executable, "-c", holder_code],
        env=_backend_env(),
    )
    try:
        deadline = time.monotonic() + 5
        while not ready_file.exists():
            assert time.monotonic() < deadline
            time.sleep(0.02)
        holder.kill()
        holder.wait(timeout=5)
    finally:
        if holder.poll() is None:
            holder.kill()
            holder.wait(timeout=5)

    with trial_runner._acquire_container_lock(container, 0.2) as acquired:
        assert acquired is True


@pytest.mark.skipif(trial_runner.fcntl is None, reason="POSIX flock only")
def test_lock_released_on_exception(tmp_path, monkeypatch):
    lock_dir = tmp_path / "locks"
    monkeypatch.setattr(trial_runner, "_container_lock_dir", lambda: str(lock_dir))
    container = "exception-release-container"

    with pytest.raises(RuntimeError, match="boom"):
        with trial_runner._acquire_container_lock(container, 0.2) as acquired:
            assert acquired is True
            raise RuntimeError("boom")

    with trial_runner._acquire_container_lock(container, 0.2) as acquired:
        assert acquired is True


@pytest.mark.skipif(trial_runner.fcntl is None, reason="POSIX flock only")
def test_rejects_symlink_and_world_writable_lock_paths(tmp_path, monkeypatch):
    real_dir = tmp_path / "real"
    real_dir.mkdir(mode=0o700)
    symlink_dir = tmp_path / "symlink"
    symlink_dir.symlink_to(real_dir)
    monkeypatch.setattr(trial_runner, "_container_lock_dir", lambda: str(symlink_dir))
    with pytest.raises(trial_runner.TrialSafetyError, match="unsafe_lock_directory"):
        with trial_runner._acquire_container_lock("symlink-dir-test", 0.1):
            pass

    open_dir = tmp_path / "world-writable"
    open_dir.mkdir(mode=0o777)
    os.chmod(open_dir, 0o777)
    monkeypatch.setattr(trial_runner, "_container_lock_dir", lambda: str(open_dir))
    with pytest.raises(trial_runner.TrialSafetyError, match="unsafe_lock_directory"):
        with trial_runner._acquire_container_lock("world-writable-test", 0.1):
            pass

    # Symlink lock file is rejected by O_NOFOLLOW.
    safe_dir = tmp_path / "safe"
    safe_dir.mkdir(mode=0o700)
    monkeypatch.setattr(trial_runner, "_container_lock_dir", lambda: str(safe_dir))
    target = tmp_path / "target"
    target.write_text("x")
    lock_path = trial_runner._container_lock_path("symlink-file-test")
    os.symlink(target, lock_path)
    with pytest.raises(trial_runner.TrialSafetyError, match="unsafe_lock_file"):
        with trial_runner._acquire_container_lock("symlink-file-test", 0.1):
            pass


def test_fallback_without_fcntl_uses_thread_lock(monkeypatch):
    monkeypatch.setattr(trial_runner, "fcntl", None)
    container = "no-fcntl-fallback-container"
    held = Event()
    release = Event()
    results: list[bool] = []

    def holder():
        with trial_runner._acquire_container_lock(container, 1.0) as acquired:
            assert acquired is True
            held.set()
            release.wait(2.0)

    thread = Thread(target=holder)
    thread.start()
    try:
        assert held.wait(2.0)
        with trial_runner._acquire_container_lock(container, 0.02) as acquired:
            results.append(acquired)
    finally:
        release.set()
        thread.join(2.0)
    assert results == [False]
