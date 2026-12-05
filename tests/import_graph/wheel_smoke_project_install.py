"""Product-wheel smoke for ``yoke project install`` copy mode.

The engine wheel (yoke-core) installs alongside the client; install,
refresh, and uninstall stay pure product-client flows with the engine
present but inert.
"""

from yoke_contracts.project_contract.install_manifest import install_manifest_path
from yoke_contracts.venv_layout import venv_console_script, venv_python as venv_interpreter
from yoke_contracts.machine_config.directories import create_private_directory

from pathlib import Path
import json

from runtime.api.fixtures.project_install_wheel_smoke import (
    _assert_installed,
    _BundleServer,
    _bundle,
    _product_env,
    _run,
    _write_https_config,
)


def smoke(
    tmp_path: Path,
    product_wheelhouse: Path,
    product_venv: Path,
) -> None:
    venv_dir = product_venv
    venv_python = venv_interpreter(venv_dir)
    yoke = venv_console_script(venv_dir, "yoke")
    assert yoke.is_file()

    checkout = tmp_path / "external-project"
    checkout.mkdir()
    _run(["git", "init", "-b", "trunk"], cwd=checkout)

    machine_home = tmp_path / "home" / ".yoke"
    create_private_directory(machine_home)
    token_file = machine_home / "token"
    token_file.write_text("product-token\n", encoding="utf-8")
    env = _product_env(machine_home, venv_dir)

    # Engine present: the wheel channel ships yoke-core to every machine.
    _run(
        [
            str(venv_python),
            "-c",
            "import importlib.util; "
            "assert importlib.util.find_spec('yoke_core') is not None; "
            "from yoke_cli.project_install.released_bundle_files import _catalogue; "
            "assert _catalogue()",
        ],
        cwd=checkout,
        env=env,
    )

    with _BundleServer(_bundle()) as server:
        config = _write_https_config(machine_home, token_file, server.url)
        install_help = _run(
            [str(yoke), "project", "install", "--help"],
            cwd=checkout,
            env=env,
        )
        assert "--source-link" not in install_help.stdout
        assert "source-link" not in install_help.stdout
        assert "source-dev" not in install_help.stdout

        install = _run(
            [
                str(yoke),
                "project",
                "install",
                str(checkout),
                "--project-id",
                "7",
                "--config",
                str(config),
                "--json",
            ],
            cwd=checkout,
            env=env,
            timeout=90,
        )
        install_payload = json.loads(install.stdout)
        assert install_payload["operation"] == "install"
        assert install_payload["mode"] == "copy"
        assert install_payload["source"] == server.url
        assert install_payload["machine_config_newly_registered"] is True
        assert "source-link" not in install.stdout
        assert "source-dev" not in install.stdout
        assert "source-link" not in install.stderr
        assert "source-dev" not in install.stderr
        assert server.requests == [
            ("/v1/projects/7/install-bundle", "Bearer product-token")
        ]

        _assert_installed(checkout, config)

        (checkout / ".yoke/lint-config").write_text(
            "lint_main_commit=allow\n", encoding="utf-8"
        )
        server.bundle = _bundle(
            files=[
                {
                    "path": ".agents/skills/yoke/onboard/SKILL.md",
                    "content": "# onboard\n",
                }
            ]
        )
        refresh = _run(
            [
                str(yoke),
                "project",
                "refresh",
                str(checkout),
                "--config",
                str(config),
                "--json",
            ],
            cwd=checkout,
            env=env,
            timeout=90,
        )
        assert sorted(json.loads(refresh.stdout)["files_pruned"]) == [
            ".agents/skills/yoke/idea/SKILL.md",
            ".claude/agents/yoke-engineer.md",
        ]
        assert not (checkout / ".claude/skills/yoke/idea/SKILL.md").exists()
        assert (checkout / ".yoke/lint-config").read_text(
            encoding="utf-8"
        ) == "lint_main_commit=allow\n"

        # Install and refresh left Git alone: the checkout is clean and
        # nothing was committed.
        assert not _run(
            ["git", "status", "--porcelain", "--untracked-files=all"], cwd=checkout
        ).stdout.strip()

        uninstall = _run(
            [
                str(yoke),
                "project",
                "uninstall",
                str(checkout),
                "--json",
                "--config",
                str(config),
            ],
            cwd=checkout,
            env=env,
            timeout=90,
        )
        payload = json.loads(uninstall.stdout)
        # Uninstall commits nothing, so it never reads the default branch.
        assert not [
            request
            for request in server.function_requests
            if request["function"] == "projects.get"
        ]
        assert "commit" not in payload
        # Only the operator's kept files surface once Yoke's excludes go.
        assert _run(
            ["git", "status", "--porcelain", "--untracked-files=all"], cwd=checkout
        ).stdout.splitlines() == ["?? .yoke/lint-config"]
        assert payload["files_removed"] == [".agents/skills/yoke/onboard/SKILL.md"]
        assert payload["contract_files_preserved_modified"] == [".yoke/lint-config"]
        assert payload["strategy_files_removed"] == [".yoke/strategy/MISSION.md"]
        assert payload["strategy_files_preserved"] == []
        assert payload["git_hooks_removed"] == []
        assert all(hook.name.endswith(".sample") for hook in (checkout / ".git/hooks").glob("*"))
        assert not install_manifest_path(checkout).exists()
        assert not (checkout / ".codex/hooks.json").exists()
        assert not (checkout / ".claude/settings.json").exists()
        assert (checkout / ".yoke/lint-config").is_file()
        assert not (checkout / ".yoke/strategy/MISSION.md").exists()
