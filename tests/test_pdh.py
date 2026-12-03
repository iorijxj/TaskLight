import os
import time

import pytest

from tasklight import pdh
from tasklight.pdh import DiskSample, GpuSample


def _gpu(pid, eng, engtype="3D", luid="0x00000000_0x00026C27", phys=0):
    return f"pid_{pid}_luid_{luid}_phys_{phys}_eng_{eng}_engtype_{engtype}"


def test_parse_disk_label_extracts_drive_letters():
    assert pdh.parse_disk_label("2 C:") == "C:"
    assert pdh.parse_disk_label("1 D: E:") == "D: E:"
    assert pdh.parse_disk_label("0 F:") == "F:"


def test_build_disk_samples_excludes_total_and_clamps():
    idle = {"2 C:": 12.0, "0 F:": 130.0, "_Total": 50.0}
    queue = {"2 C:": 0.03}
    samples = pdh.build_disk_samples(idle, queue)
    assert samples == [
        DiskSample("C:", 88.0, 0.03),
        DiskSample("F:", 0.0, 0.0),
    ]


def test_build_disk_samples_clamps_negative_idle():
    assert pdh.build_disk_samples({"0 C:": -5.0}, {})[0].active_pct == 100.0


def test_parse_gpu_instance():
    pid, key = pdh.parse_gpu_instance(_gpu(10220, 2))
    assert pid == 10220
    assert key == ("0x00000000_0x00026C27", 0, 2)
    assert pdh.parse_gpu_instance("garbage") is None


def test_aggregate_gpu_sums_per_engine_then_takes_max():
    values = {
        _gpu(1, 0): 30.0,
        _gpu(2, 0): 25.0,   # 引擎 0 合计 55
        _gpu(3, 1): 40.0,   # 引擎 1 合计 40
    }
    sample = pdh.aggregate_gpu(values)
    assert sample.util_pct == 55.0
    # pid 1 合计 30，pid 3 合计 40 -> top 是 3
    assert sample.top_pid == 3


def test_aggregate_gpu_top_pid_sums_across_engines():
    values = {_gpu(1, 0): 20.0, _gpu(1, 1): 20.0, _gpu(2, 2): 30.0}
    assert pdh.aggregate_gpu(values).top_pid == 1


def test_aggregate_gpu_clamps_to_100():
    values = {_gpu(1, 0): 80.0, _gpu(2, 0): 70.0}
    assert pdh.aggregate_gpu(values).util_pct == 100.0


def test_aggregate_gpu_all_zero_or_empty():
    assert pdh.aggregate_gpu({_gpu(1, 0): 0.0}) == GpuSample(0.0, None)
    assert pdh.aggregate_gpu({}) == GpuSample(0.0, None)


def test_read_functions_degrade_on_none_query():
    assert pdh.read_disks(None) == []
    assert pdh.read_gpu(None) == GpuSample(0.0, None)


@pytest.mark.skipif(
    not os.environ.get("TASKLIGHT_INTEGRATION"),
    reason="真实 PDH 调用，设置 TASKLIGHT_INTEGRATION=1 才运行",
)
def test_real_pdh_reads_quickly():
    q = pdh.open_default()
    assert q is not None
    try:
        time.sleep(1)
        start = time.perf_counter()
        disks = pdh.read_disks(q)
        gpu = pdh.read_gpu(q)
        elapsed = time.perf_counter() - start
        assert disks
        assert 0 <= gpu.util_pct <= 100
        assert elapsed < 0.05
    finally:
        q.close()
