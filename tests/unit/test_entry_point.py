"""The version is written once, and the installed command runs `main`."""

import errno
import re
import tomllib
from importlib import metadata
from pathlib import Path

import pytest
from click.testing import CliRunner

import polyglot_ffi
from polyglot_ffi.cli import main as cli_module
from polyglot_ffi.cli.main import cli, main

ROOT = Path(__file__).resolve().parents[2]


class TestVersion:
    def test_pyproject_reads_the_version_from_the_package(self):
        pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

        assert "version" not in pyproject["project"]
        assert pyproject["project"]["dynamic"] == ["version"]
        assert pyproject["tool"]["setuptools"]["dynamic"]["version"] == {
            "attr": "polyglot_ffi.__version__"
        }

    def test_command_reports_the_package_version(self):
        result = CliRunner().invoke(cli, ["--version"])

        assert result.exit_code == 0
        assert result.output.strip() == f"polyglot-ffi, version {polyglot_ffi.__version__}"

    def test_installed_metadata_matches(self):
        assert (
            metadata.version("polyglot-ffi") == polyglot_ffi.__version__
        ), "the installed metadata is out of date: run `pip install -e .` again"

    def test_version_is_written_nowhere_else_in_the_source(self):
        version = re.escape(polyglot_ffi.__version__)
        found = [
            path.relative_to(ROOT).as_posix()
            for path in (ROOT / "src").rglob("*.py")
            if re.search(rf"[\"']{version}[\"']", path.read_text(encoding="utf-8"))
        ]

        assert found == ["src/polyglot_ffi/__init__.py"]

    @pytest.mark.parametrize(
        ("path", "pattern"),
        [
            ("CHANGELOG.md", r"^## \[{v}\] - \d{{4}}-\d\d-\d\d$"),
            ("ROADMAP.md", r"^### Current Version: \*\*v{v}\*\*"),
            ("docs/index.md", r"^### Current Release \(v{v}\)$"),
            ("docs/architecture.md", r"^\*\*Version:\*\* v{v}$"),
            ("docs/type-mapping.md", r"^\*\*Version:\*\* v{v}$"),
            ("docs/quick_reference.md", r"^\*\*Version:\*\* {v}$"),
            ("docs/quickstart.md", r"^# Output: polyglot-ffi, version {v}$"),
            ("docs/installation.md", r"^# Output: polyglot-ffi, version {v}$"),
        ],
    )
    def test_documents_state_the_current_version(self, path, pattern):
        """A release that forgets one of these fails here instead of shipping stale docs."""
        text = (ROOT / path).read_text(encoding="utf-8")
        expected = pattern.format(v=re.escape(polyglot_ffi.__version__))

        assert re.search(expected, text, re.MULTILINE), f"{path} does not match {expected}"

    def test_man_pages_state_the_current_version(self):
        pages = sorted((ROOT / "docs" / "man").glob("*.[15]"))

        assert pages
        for page in pages:
            title = page.read_text(encoding="utf-8").splitlines()[0]
            assert f'"v{polyglot_ffi.__version__}"' in title, page.name


class TestMain:
    def test_installed_command_and_module_run_main(self):
        pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

        assert pyproject["project"]["scripts"] == {"polyglot-ffi": "polyglot_ffi.cli.main:main"}
        module = (ROOT / "src" / "polyglot_ffi" / "__main__.py").read_text(encoding="utf-8")
        assert "from polyglot_ffi.cli.main import main" in module

    def run(self, args, capsys):
        with pytest.raises(SystemExit) as stopped:
            main(args)
        captured = capsys.readouterr()
        return stopped.value.code, captured.out, captured.err

    def test_version_and_help_exit_with_zero(self, capsys):
        assert self.run(["--version"], capsys)[:2] == (
            0,
            f"polyglot-ffi, version {polyglot_ffi.__version__}\n",
        )
        status, out, _ = self.run(["--help"], capsys)
        assert status == 0
        assert out.startswith("Usage: polyglot-ffi [OPTIONS] COMMAND")

    def test_usage_error_exits_with_two(self, capsys):
        status, _, err = self.run(["generate", "--no-such-option"], capsys)

        assert status == 2
        assert "No such option" in err and "--no-such-option" in err

    def test_failing_command_keeps_its_status(self, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)

        status, out, _ = self.run(["generate"], capsys)

        assert status == 1
        assert "No source file provided" in out

    def test_successful_command_exits_with_zero(self, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)
        Path("api.mli").write_text("val f : int -> int\n", encoding="utf-8")

        status, out, _ = self.run(["generate", "api.mli", "--dry-run"], capsys)

        assert status == 0
        assert "Dry run" in out

    @pytest.mark.parametrize(
        ("raised", "status", "message"),
        [
            (KeyboardInterrupt(), 130, "Interrupted by user"),
            (RuntimeError("boom [x]"), 1, "Unexpected error: boom [x]"),
            (OSError(errno.ENOSPC, "No space left on device"), 1, "No space left on device"),
        ],
    )
    def test_interrupt_and_unexpected_errors(self, mocker, capsys, raised, status, message):
        mocker.patch.object(cli_module.cli, "main", side_effect=raised)

        code, out, _ = self.run([], capsys)

        assert code == status
        assert message in out

    def test_interrupt_as_click_reports_it(self, mocker, capsys):
        import click

        interrupted = click.Abort()
        interrupted.__cause__ = KeyboardInterrupt()
        mocker.patch.object(cli_module.cli, "main", side_effect=interrupted)

        code, out, _ = self.run([], capsys)

        assert (code, "Interrupted by user" in out) == (130, True)

    def test_unanswered_prompt_is_aborted_not_interrupted(self, mocker, capsys):
        import click

        mocker.patch.object(cli_module.cli, "main", side_effect=click.Abort())

        code, _, err = self.run([], capsys)

        assert (code, err) == (1, "Aborted!\n")

    def test_closed_pipe_is_silent(self, mocker, capsys):
        mocker.patch.object(cli_module.cli, "main", side_effect=BrokenPipeError(errno.EPIPE, "x"))

        code, out, err = self.run([], capsys)

        assert (code, out, err) == (1, "", "")
