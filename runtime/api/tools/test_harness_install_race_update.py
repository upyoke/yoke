"""Two Claude updates to a later release run at once; every Yoke path ends recorded."""

from runtime.api.tools.harness_install_race_test_support import run_race


def test_overlapping_harness_updates_keep_ownership(tmp_path, capsys):
    run_race(tmp_path, update=True, capsys=capsys)
