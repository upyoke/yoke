"""Two harnesses install at once; every Yoke path ends recorded."""

from runtime.api.tools.harness_install_race_test_support import run_race


def test_overlapping_harness_installs_keep_ownership(tmp_path, capsys):
    run_race(tmp_path, update=False, capsys=capsys)
