"""Prove that the standard test user's default HTTPS goes through the proxy fixture.

Registry values and a listening port do not prove that Windows uses them. This
probe runs over the test user's own SSH session, names no proxy, and reads the
certificate Windows accepted for a fixed HTTPS URL.
"""

import json
from typing import Any

from yoke_contracts.machine_fixture_verify import MachineFixtureFailed
from yoke_contracts.machine_qa_failures import (
    HostControlLocalError,
    bounded_machine_qa_diagnostic,
)
from yoke_contracts.windows_powershell import quote
from yoke_harness.native_windows.machine_fixture_accounts import MITMPROXY_URL

PROXY_FIXTURE = "system-proxy-root-ca"
ROUTING_OPERATION = "routing-probe"
# Setup already depends on this host, so the probe adds no network dependency.
ROUTING_URL = MITMPROXY_URL
ROUTING_TIMEOUT_SECONDS = 90
ROUTING_RECOVERY = (
    "Compare the routing-probe issuer with the setup record's ca_subject and "
    "ca_thumbprint, then run `yoke qa mission host-command --fixture "
    "system-proxy-root-ca --undo` or `yoke test-machine reset` before retrying."
)

ROUTING_SCRIPT = f"""
[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12
$request=[Net.HttpWebRequest]::Create({quote(ROUTING_URL)})
$request.Method='HEAD'; $request.Timeout=60000
$response=$request.GetResponse()
try {{
 $leaf=[Security.Cryptography.X509Certificates.X509Certificate2]::new($request.ServicePoint.Certificate)
}} finally {{$response.Dispose()}}
$chain=[Security.Cryptography.X509Certificates.X509Chain]::new()
$chain.ChainPolicy.RevocationMode='NoCheck'
$null=$chain.Build($leaf)
$signer=if($chain.ChainElements.Count -gt 1){{$chain.ChainElements[1].Certificate.Thumbprint}}else{{$null}}
[ordered]@{{user=[Security.Principal.WindowsIdentity]::GetCurrent().Name;url={quote(ROUTING_URL)}
 issuer=$leaf.Issuer;issuer_thumbprint=$signer}} | ConvertTo-Json -Compress
"""


def _observe(control: Any) -> tuple[dict[str, Any], str | None]:
    """The probe's observation, or why there is none."""
    try:
        result = control._run(ROUTING_SCRIPT, timeout=ROUTING_TIMEOUT_SECONDS)
    except HostControlLocalError as exc:
        # A leaked grant-admin token refuses here: it is not the standard user.
        return {}, f"{exc.code}: {exc.detail} {exc.recovery_hint}"
    if result.returncode:
        secrets = getattr(control, "secret_values", ())
        detail = bounded_machine_qa_diagnostic(result.stderr, secrets)
        return {}, f"the default HTTPS request exited {result.returncode}: {detail}"
    try:
        state = json.loads(result.stdout)
    except ValueError:
        state = None
    if not isinstance(state, dict):
        return {}, "the default HTTPS request returned no certificate record"
    return state, None


def prove_default_routing(control: Any, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Add the routing record to the setup's records; raise when it did not pass."""
    thumbprint = next(
        (
            (record.get("state") or {}).get("ca_thumbprint")
            for record in records
            if record.get("fixture") == PROXY_FIXTURE and record.get("operation") == "setup"
        ),
        None,
    )
    state, error = _observe(control)
    if error is None and (not thumbprint or state.get("issuer_thumbprint") != thumbprint):
        error = (
            f"default HTTPS to {ROUTING_URL} was issued by {state.get('issuer')!r}, "
            f"not the fixture CA {thumbprint}"
        )
    record = {
        "fixture": PROXY_FIXTURE,
        "operation": ROUTING_OPERATION,
        "ok": error is None,
        "state": state,
    }
    if error is None:
        return [*records, record]
    record["error"] = f"proxy_fixture_not_routed: {error}"
    raise MachineFixtureFailed(
        records=[*records, record],
        detail=record["error"],
        recovery_hint=ROUTING_RECOVERY,
    )


__all__ = [
    "PROXY_FIXTURE",
    "ROUTING_OPERATION",
    "ROUTING_SCRIPT",
    "ROUTING_URL",
    "prove_default_routing",
]
