"""Behavioural tests for .claude/hooks/session-start.sh.

Each test copies the hook into a temp project and runs it with stub `uv` and
`curl` commands first on PATH, which log their calls instead of installing.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("sha256sum") is None,
    reason="the hook needs bash and GNU coreutils",
)

HOOK = Path(".claude/hooks/session-start.sh")
MANIFEST = Path(".venv/.session-start.sha256")

UV_STUB = """#!/bin/bash
echo "uv $*" >> "$STUB_LOG"
case "$1" in
  --version)
    [ -n "${STUB_UV_VERSION:-}" ] || exit 127
    echo "uv $STUB_UV_VERSION"
    ;;
  sync)
    mkdir -p .venv
    exit "${STUB_UV_SYNC_EXIT:-0}"
    ;;
esac
"""

CURL_STUB = """#!/bin/bash
echo "curl $*" >> "$STUB_LOG"
echo ":"
"""


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _project(
    tmp_path: Path,
    constraint: str = 'required-version = ">=0.11.0"',
    *,
    header: str = "[tool.uv]",
) -> Path:
    project = tmp_path / "project"
    (project / HOOK.parent).mkdir(parents=True)
    shutil.copy(_repo_root() / HOOK, project / HOOK)
    (project / "pyproject.toml").write_text(
        f'[project]\nname = "demo"\n\n{header}\n{constraint}\n', encoding="utf-8"
    )
    (project / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    (project / ".python-version").write_text("3.14.0\n", encoding="utf-8")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("uv", UV_STUB), ("curl", CURL_STUB)):
        stub = bin_dir / name
        stub.write_text(body, encoding="utf-8")
        stub.chmod(0o755)
    return project


def _run(
    tmp_path: Path,
    project: Path,
    *,
    remote: bool = True,
    uv_version: str | None = "0.11.32",
    sync_exit: int = 0,
) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(tmp_path / "home"),
        "CLAUDE_PROJECT_DIR": str(project),
        "CLAUDE_ENV_FILE": str(tmp_path / "env"),
        "STUB_LOG": str(tmp_path / "calls.log"),
        "STUB_UV_SYNC_EXIT": str(sync_exit),
    }
    if remote:
        env["CLAUDE_CODE_REMOTE"] = "true"
    if uv_version is not None:
        env["STUB_UV_VERSION"] = uv_version
    return subprocess.run(
        ["bash", str(project / HOOK)],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _calls(tmp_path: Path) -> list[str]:
    log = tmp_path / "calls.log"
    if not log.exists():
        return []
    return log.read_text(encoding="utf-8").splitlines()


def _count(tmp_path: Path, prefix: str) -> int:
    return sum(1 for call in _calls(tmp_path) if call.startswith(prefix))


def test_hook_does_nothing_outside_cloud_sessions(tmp_path: Path) -> None:
    project = _project(tmp_path)

    result = _run(tmp_path, project, remote=False)

    assert result.returncode == 0
    assert _calls(tmp_path) == []
    assert not (tmp_path / "env").exists()
    assert not (project / MANIFEST).exists()


def test_hook_persists_local_bin_on_path(tmp_path: Path) -> None:
    project = _project(tmp_path)

    result = _run(tmp_path, project)

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "env").read_text(encoding="utf-8") == (
        'export PATH="$HOME/.local/bin:$PATH"\n'
    )


@pytest.mark.parametrize(
    "constraint",
    [
        'required-version = ">=0.11.0"',
        'required-version = ">=0.11.0"  # minimum for uv.lock format',
        'required-version=">= 0.11.0"',
        '  required-version = ">=0.11.0"',
        '\trequired-version\t=\t">=0.11.0"',
        'required-version = ">=0.11.0"\n\n[tool.ruff]\nrequired-version = ">=0.6.0"',
    ],
)
def test_hook_keeps_uv_that_meets_required_version(
    tmp_path: Path, constraint: str
) -> None:
    project = _project(tmp_path, constraint)

    result = _run(tmp_path, project, uv_version="0.11.32")

    assert result.returncode == 0, result.stderr
    assert _count(tmp_path, "curl ") == 0


@pytest.mark.parametrize(
    "constraint",
    [
        'required-version = ">=0.11.0"',
        'required-version = ">=0.11.0"  # minimum for uv.lock format',
        'required-version=">= 0.11.0"',
        '  required-version = ">=0.11.0"',
        '\trequired-version\t=\t">=0.11.0"',
        'required-version = ">=0.11.0"\n\n[tool.ruff]\nrequired-version = ">=0.6.0"',
    ],
)
@pytest.mark.parametrize("uv_version", ["0.10.0", None])
def test_hook_installs_uv_when_older_or_missing(
    tmp_path: Path, constraint: str, uv_version: str | None
) -> None:
    project = _project(tmp_path, constraint)

    result = _run(tmp_path, project, uv_version=uv_version)

    assert result.returncode == 0, result.stderr
    curls = [call for call in _calls(tmp_path) if call.startswith("curl ")]
    assert len(curls) == 1
    assert (
        "github.com/astral-sh/uv/releases/latest/download/uv-installer.sh" in (curls[0])
    )


@pytest.mark.parametrize("header", ["[ tool.uv ]", "[tool . uv]", "[\ttool\t.\tuv\t]"])
@pytest.mark.parametrize(("uv_version", "installs"), [("0.11.32", 0), ("0.10.0", 1)])
def test_hook_accepts_whitespace_in_uv_table_header(
    tmp_path: Path, header: str, uv_version: str, installs: int
) -> None:
    project = _project(
        tmp_path,
        'required-version = ">=0.11.0"\n[tool.ruff]\nrequired-version = ">=0.6.0"',
    )
    pyproject = project / "pyproject.toml"
    pyproject.write_text(
        pyproject.read_text(encoding="utf-8").replace("[tool.uv]", header),
        encoding="utf-8",
    )

    result = _run(tmp_path, project, uv_version=uv_version)

    assert result.returncode == 0, result.stderr
    assert _count(tmp_path, "curl ") == installs


def test_hook_whitespace_header_does_not_read_next_table(tmp_path: Path) -> None:
    project = _project(tmp_path, '# none\n[tool.ruff]\nrequired-version = ">=0.11.0"')
    pyproject = project / "pyproject.toml"
    pyproject.write_text(
        pyproject.read_text(encoding="utf-8").replace("[tool.uv]", "[ tool . uv ]"),
        encoding="utf-8",
    )

    result = _run(tmp_path, project)

    assert result.returncode == 1
    assert "cannot parse [tool.uv] required-version" in result.stderr
    assert _calls(tmp_path) == []


@pytest.mark.parametrize(
    "constraint",
    [
        'required-version = "~=0.11"',
        "# no required-version",
        '# none\n\n[tool.ruff]\nrequired-version = ">=0.11.0"',
        '# none\n\n[tool.uv.sources]\nrequired-version = ">=0.11.0"',
    ],
)
def test_hook_fails_when_required_version_cannot_be_parsed(
    tmp_path: Path, constraint: str
) -> None:
    project = _project(tmp_path, constraint)

    result = _run(tmp_path, project)

    assert result.returncode == 1
    assert "cannot parse [tool.uv] required-version" in result.stderr
    assert _calls(tmp_path) == []
    assert not (project / MANIFEST).exists()


@pytest.mark.parametrize(
    "header", ["[ tool.uv ]", "[tool . uv]", '[tool."uv"]', '["tool".uv]']
)
@pytest.mark.parametrize(("uv_version", "installs"), [("0.11.32", 0), ("0.10.0", 1)])
def test_hook_reads_spaced_or_quoted_tool_uv_header(
    tmp_path: Path, header: str, uv_version: str, installs: int
) -> None:
    project = _project(tmp_path, header=header)

    result = _run(tmp_path, project, uv_version=uv_version)

    assert result.returncode == 0, result.stderr
    assert _count(tmp_path, "curl ") == installs


def test_hook_syncs_once_until_a_hashed_file_changes(tmp_path: Path) -> None:
    project = _project(tmp_path)

    assert _run(tmp_path, project).returncode == 0
    assert _count(tmp_path, "uv sync") == 1
    assert (project / MANIFEST).exists()

    assert _run(tmp_path, project).returncode == 0
    assert _count(tmp_path, "uv sync") == 1

    (project / "uv.lock").write_text("version = 2\n", encoding="utf-8")
    assert _run(tmp_path, project).returncode == 0
    assert _count(tmp_path, "uv sync") == 2


def test_hook_failed_sync_leaves_no_manifest(tmp_path: Path) -> None:
    project = _project(tmp_path)
    assert _run(tmp_path, project).returncode == 0

    (project / "uv.lock").write_text("version = 2\n", encoding="utf-8")
    assert _run(tmp_path, project, sync_exit=1).returncode != 0
    assert not (project / MANIFEST).exists()

    assert _run(tmp_path, project).returncode == 0
    assert _count(tmp_path, "uv sync") == 3
    assert (project / MANIFEST).exists()


def test_hook_missing_hashed_file_leaves_no_manifest(tmp_path: Path) -> None:
    project = _project(tmp_path)
    (project / "uv.lock").unlink()

    result = _run(tmp_path, project)

    assert result.returncode != 0
    assert not (project / MANIFEST).exists()

    (project / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    assert _run(tmp_path, project).returncode == 0
    assert _count(tmp_path, "uv sync") == 2
    assert (project / MANIFEST).exists()
    assert not (project / MANIFEST.with_name(MANIFEST.name + ".tmp")).exists()
