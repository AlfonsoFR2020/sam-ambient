from pathlib import Path

from sam_ambient import __version__
from sam_ambient.cli import main
from scripts.check_release import inspect_versions


def test_package_has_version() -> None:
    assert __version__ == inspect_versions(Path(__file__).resolve().parents[2])["pyproject"]


def test_cli_reports_ready(capsys: object) -> None:
    assert main([]) == 0
    assert "chat" in capsys.readouterr().out  # type: ignore[attr-defined]
