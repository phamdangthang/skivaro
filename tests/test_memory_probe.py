import os
import subprocess
import sys
import time

import pytest

from agent_eval.benchmark import memory_probe


@pytest.mark.skipif(not sys.platform.startswith("linux") or not os.path.exists("/proc/self/stat"),
                    reason="requires Linux procfs")
def test_samples_own_process_and_live_descendants():
    # The intermediate process stays alive while its child touches 32 MiB.
    grandchild = "import sys; data = bytearray(32 * 1024 * 1024); print('ready', flush=True); sys.stdin.read()"
    child = (
        "import subprocess, sys; "
        f"p = subprocess.Popen([sys.executable, '-c', {grandchild!r}], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True); "
        "print(p.stdout.readline().strip(), flush=True); "
        "sys.stdin.read(); p.stdin.close(); p.wait()"
    )
    with memory_probe.PeakMemorySampler(os.getpid(), interval=0.01) as sampler:
        baseline = sampler.peak_bytes
        assert baseline is not None and baseline > 0
        proc = subprocess.Popen([sys.executable, "-c", child], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, text=True)
        try:
            assert proc.stdout.readline().strip() == "ready"
            deadline = time.monotonic() + 3
            while sampler.peak_bytes < baseline + 24 * 1024 * 1024 and time.monotonic() < deadline:
                time.sleep(0.01)
            assert sampler.peak_bytes >= baseline + 24 * 1024 * 1024
        finally:
            proc.stdin.close()
            proc.wait(timeout=5)
    assert sampler.peak_bytes >= baseline + 24 * 1024 * 1024


def test_unsupported_platform_and_missing_process_are_unavailable(monkeypatch):
    monkeypatch.setattr(memory_probe.sys, "platform", "unsupported")
    with memory_probe.PeakMemorySampler(os.getpid()) as sampler:
        assert sampler.peak_bytes is None
    monkeypatch.setattr(memory_probe.sys, "platform", "linux")
    monkeypatch.setattr(memory_probe, "_stat", lambda pid: None)
    with memory_probe.PeakMemorySampler(os.getpid()) as sampler:
        assert sampler.peak_bytes is None


def test_tree_snapshot_handles_races_and_pid_reuse(tmp_path, monkeypatch):
    def stat(pid, parent, start, rss):
        directory = tmp_path / str(pid)
        directory.mkdir()
        # state, ppid, fields 5..21, starttime, vsize, rss
        fields = ["S", str(parent), *(["0"] * 17), str(start), "0", str(rss)]
        (directory / "stat").write_text(f"{pid} (name with ) spaces) " + " ".join(fields))

    stat(100, 1, 10, 5)
    stat(101, 100, 11, 7)
    stat(102, 101, 12, 9)
    stat(103, 1, 13, 1000)
    (tmp_path / "104").mkdir()  # process disappeared between listing and read
    monkeypatch.setattr(memory_probe, "_PROC", str(tmp_path))
    monkeypatch.setattr(memory_probe.os, "sysconf", lambda name: 4096)
    sampler = memory_probe.PeakMemorySampler(100)
    assert sampler._sample()
    assert sampler.peak_bytes == 21 * 4096
    root = tmp_path / "100" / "stat"
    root.write_text(root.read_text().replace(" 10 0 5", " 99 0 5"))
    assert not sampler._sample()
    assert sampler.peak_bytes == 21 * 4096
