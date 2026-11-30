"""The proxy fixture's machine connection settings and its test-user routing probe."""

import json
import struct
from types import SimpleNamespace

import pytest

from yoke_contracts.machine_fixture_verify import MachineFixtureFailed
from yoke_contracts.machine_qa_failures import HostControlLocalError
from yoke_harness.native_windows import machine_fixture_accounts as accounts
from yoke_harness.native_windows import machine_fixture_routing as routing
from yoke_harness.native_windows import machine_fixtures as fixtures
from runtime.api.domain.native_windows_machine_fixture_test_support import FakeSystemRunner

pytestmark = pytest.mark.windows

CA = "A" * 40
SETUP = {
    "fixture": routing.PROXY_FIXTURE,
    "operation": "setup",
    "ok": True,
    "state": {"ca_thumbprint": CA},
}
ROUTED = {"user": r"LAB\yokeqa", "issuer": "O=mitmproxy, CN=mitmproxy", "issuer_thumbprint": CA}
DIRECT = {"user": r"LAB\yokeqa", "issuer": "CN=Amazon RSA 2048 M01", "issuer_thumbprint": "B" * 40}


class _Control(FakeSystemRunner):
    golden_baseline_path = r"C:\YokeQa\goldens\g1"

    def __init__(self, observed=None, *, returncode=0, stdout=None, stderr="", refusal=None):
        super().__init__()
        self.result = SimpleNamespace(
            returncode=returncode,
            stdout=json.dumps(observed) if stdout is None else stdout,
            stderr=stderr,
        )
        self.refusal = refusal

    def run_system_script(self, script, *, timeout):
        operation = "setup" if "operation='setup'" in script else "undo"
        self.calls.append(operation)
        return [SETUP | {"operation": operation}]

    def _run(self, script, *, timeout):
        self.calls.append("routing")
        self.script = script
        if self.refusal:
            raise self.refusal
        return self.result


def test_connection_settings_encode_a_manual_proxy_with_its_bypass():
    blob = accounts.wininet_connection_settings("127.0.0.1:18080", "<local>")
    version, _counter, flags, length = struct.unpack_from("<4I", blob)
    assert (version, flags) == (0x46, 0x3)
    proxy_end = 16 + length
    assert blob[16:proxy_end] == b"127.0.0.1:18080"
    (bypass_length,) = struct.unpack_from("<I", blob, proxy_end)
    bypass_end = proxy_end + 4 + bypass_length
    assert blob[proxy_end + 4 : bypass_end] == b"<local>"
    # An empty PAC URL, then the reserved bytes.
    assert blob[bypass_end:] == bytes(4 + 32)


def test_setup_writes_the_connection_blob_and_verifies_its_bytes():
    blob = accounts.wininet_connection_settings(accounts.PROXY_ADDRESS, "<local>")
    literal = ",".join(str(byte) for byte in blob)
    assert f"$connectionBytes=[byte[]]({literal})" in accounts.PROXY_SETUP
    assert "-Name DefaultConnectionSettings -PropertyType Binary" in accounts.PROXY_SETUP
    assert "!$verify.wininet_connections" in accounts.PROXY_SETUP


def test_undo_removes_both_wininet_values_and_keeps_the_shared_key():
    assert accounts.WININET_CONNECTION_VALUES == ("DefaultConnectionSettings", "SavedLegacySettings")
    assert "'DefaultConnectionSettings','SavedLegacySettings'" in accounts.PROXY_UNDO
    assert "Remove-ItemProperty -LiteralPath $connections -Name $name" in accounts.PROXY_UNDO
    assert "Remove-Item -LiteralPath $connections" not in accounts.PROXY_UNDO
    assert "$verify.wininet_connections.Count" in accounts.PROXY_UNDO


def test_the_probe_is_a_default_request_with_no_explicit_proxy():
    assert routing.ROUTING_URL.startswith("https://")
    assert routing.ROUTING_URL in routing.ROUTING_SCRIPT
    assert "proxy=" not in routing.ROUTING_SCRIPT.casefold()
    assert accounts.PROXY_ADDRESS not in routing.ROUTING_SCRIPT


def test_proxy_setup_passes_only_after_the_test_user_is_routed():
    control = _Control(ROUTED)
    records = fixtures.apply_fixture(control, routing.PROXY_FIXTURE, undo=False)
    assert control.calls == ["setup", "routing"]
    assert control.script == routing.ROUTING_SCRIPT
    assert records == [
        SETUP,
        {
            "fixture": routing.PROXY_FIXTURE,
            "operation": routing.ROUTING_OPERATION,
            "ok": True,
            "state": ROUTED,
        },
    ]


def test_proxy_undo_runs_no_routing_probe():
    control = _Control(DIRECT)
    fixtures.apply_fixture(control, routing.PROXY_FIXTURE, undo=True)
    assert control.calls == ["undo"]


@pytest.mark.parametrize(
    ("control", "named"),
    [
        (_Control(DIRECT), "Amazon"),
        # The right name is not enough: the signer must be this fixture's CA.
        (_Control(ROUTED | {"issuer_thumbprint": "C" * 40}), "not the fixture CA"),
        (_Control(ROUTED | {"issuer_thumbprint": None}), "not the fixture CA"),
        (_Control(returncode=1, stderr="Unable to connect"), "Unable to connect"),
        (_Control(stdout="<b>"), "no certificate record"),
        (
            _Control(
                refusal=HostControlLocalError(
                    code="native_windows_test_user_required",
                    phase="host_facts_ssh",
                    detail="admin token",
                    recovery_hint="undo the grant",
                )
            ),
            "undo the grant",
        ),
    ],
)
def test_unproved_routing_fails_the_fixture_and_keeps_both_records(control, named):
    with pytest.raises(MachineFixtureFailed) as error:
        fixtures.apply_fixture(control, routing.PROXY_FIXTURE, undo=False)
    setup, probe = error.value.records
    assert setup == SETUP
    assert probe["operation"] == routing.ROUTING_OPERATION and probe["ok"] is False
    assert probe["error"].startswith("proxy_fixture_not_routed") and named in probe["error"]
    assert "--undo" in error.value.recovery_hint


def test_a_setup_record_without_a_thumbprint_proves_nothing():
    with pytest.raises(MachineFixtureFailed):
        routing.prove_default_routing(
            _Control(ROUTED | {"issuer_thumbprint": None}), [SETUP | {"state": {}}]
        )
