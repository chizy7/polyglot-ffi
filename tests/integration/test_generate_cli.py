"""Exercise generate errors through the public command-line interface."""

from pathlib import Path

import pytest
from click.testing import CliRunner

from polyglot_ffi.cli.main import cli


@pytest.mark.parametrize(
    ("config_text", "diagnostic"),
    [
        ('[project\nname = "x"\n', "TOML syntax error"),
        ('[project]\nname = "x"\n', "Invalid configuration"),
    ],
)
@pytest.mark.parametrize("explicit_source", [False, True])
def test_generate_reports_invalid_config(
    tmp_path, monkeypatch, config_text, diagnostic, explicit_source
):
    runner = CliRunner()
    monkeypatch.chdir(tmp_path)
    Path("polyglot.toml").write_text(config_text, encoding="utf-8")
    Path("example.mli").write_text("val greet : string -> string\n", encoding="utf-8")
    args = ["generate", "example.mli"] if explicit_source else ["generate"]
    result = runner.invoke(cli, args)

    assert result.exit_code == 1, result.output
    assert diagnostic in result.output
    assert "polyglot.toml" in result.output
    assert "Suggestions:" in result.output
    assert "source_file is required" not in result.output
    assert "Parsing source file" not in result.output
    assert not Path("generated").exists()


def test_generate_keeps_the_parse_error_location(tmp_path, monkeypatch):
    runner = CliRunner()
    monkeypatch.chdir(tmp_path)
    Path("example.mli").write_text("\nval greet : string -> unsupported?!\n", encoding="utf-8")
    result = runner.invoke(cli, ["generate", "example.mli"])

    assert result.exit_code == 1, result.output
    assert "Unsupported type" in result.output
    assert result.output.count("example.mli:2") == 1
    assert "at line 2" not in result.output
    assert "Parse error:" not in result.output
    assert not Path("generated").exists()


def test_generate_accepts_explicit_source_without_a_config(tmp_path, monkeypatch):
    runner = CliRunner()
    monkeypatch.chdir(tmp_path)
    Path("example.mli").write_text("val greet : string -> string\n", encoding="utf-8")
    result = runner.invoke(cli, ["generate", "example.mli", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert "Dry run" in result.output
    assert not Path("generated").exists()


VALID_CONFIG = """\
[project]
name = "example"
version = "0.1.0"

[source]
language = "ocaml"
dir = "."
files = {files}
libraries = ["str"]

[[targets]]
language = "python"
enabled = true
"""


@pytest.mark.parametrize("explicit_source", [False, True])
def test_generate_uses_libraries_from_config(tmp_path, monkeypatch, explicit_source):
    runner = CliRunner()
    monkeypatch.chdir(tmp_path)
    Path("polyglot.toml").write_text(VALID_CONFIG.format(files='["example.mli"]'), encoding="utf-8")
    Path("example.mli").write_text("val greet : string -> string\n", encoding="utf-8")
    args = ["generate", "example.mli"] if explicit_source else ["generate"]
    result = runner.invoke(cli, args)

    assert result.exit_code == 0, result.output
    dune = Path("generated/dune").read_text(encoding="utf-8")
    assert "(libraries ctypes str)" in dune


def test_generate_reports_pattern_without_match(tmp_path, monkeypatch):
    runner = CliRunner()
    monkeypatch.chdir(tmp_path)
    Path("polyglot.toml").write_text(VALID_CONFIG.format(files='["*.mli"]'), encoding="utf-8")
    result = runner.invoke(cli, ["generate"])

    assert result.exit_code == 1, result.output
    assert "No source file matches *.mli" in result.output


def test_generate_reports_brackets_in_errors_and_paths(tmp_path, monkeypatch):
    """Square brackets in a type or a path are printed, not read as rich markup."""
    runner = CliRunner()
    monkeypatch.chdir(tmp_path)
    Path("bad.mli").write_text("val f : [/red] -> int\n", encoding="utf-8")
    result = runner.invoke(cli, ["generate", "bad.mli"])

    assert result.exit_code == 1, result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert "[/red]" in result.output

    Path("good.mli").write_text("val f : int -> int\n", encoding="utf-8")
    result = runner.invoke(cli, ["generate", "good.mli", "-o", "[bold]out", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert "[bold]out" in result.output


def test_generate_reports_config_without_source_files(tmp_path, monkeypatch):
    runner = CliRunner()
    monkeypatch.chdir(tmp_path)
    Path("polyglot.toml").write_text(VALID_CONFIG.format(files="[]"), encoding="utf-8")
    result = runner.invoke(cli, ["generate"])

    assert result.exit_code == 1, result.output
    assert "No source files are configured" in result.output
    assert "polyglot.toml" in result.output
    assert "Suggestions:" in result.output
    assert "source_file is required" not in result.output
    assert "Parsing source file" not in result.output
    assert not Path("generated").exists()


def test_generate_rejects_types_it_cannot_marshal(tmp_path, monkeypatch):
    runner = CliRunner()
    monkeypatch.chdir(tmp_path)
    Path("example.mli").write_text("val ok : int -> int\nval id : 'a -> 'a\n", encoding="utf-8")
    result = runner.invoke(cli, ["generate", "example.mli"])

    assert result.exit_code == 1, result.output
    assert "Cannot generate bindings for 'id'" in result.output
    assert "type variable 'a" in result.output
    assert "Suggestions:" in result.output
    assert not Path("generated").exists()


def test_generate_reports_what_it_skipped(tmp_path, monkeypatch):
    runner = CliRunner()
    monkeypatch.chdir(tmp_path)
    Path("example.mli").write_text(
        "module M : sig\n  val inner : int -> int\nend\n"
        "val version : string\n"
        "val ok : int -> int\n",
        encoding="utf-8",
    )
    result = runner.invoke(cli, ["generate", "example.mli"])

    assert result.exit_code == 0, result.output
    assert "Generated 1 function(s)" in result.output
    assert "Warning: line 1: 'module M' is not supported" in result.output
    assert "Warning: line 4: 'version' is a value, not a function; skipped" in result.output
    assert "def inner" not in Path("generated/example_py.py").read_text(encoding="utf-8")


def test_generate_warns_when_nothing_can_be_bound(tmp_path, monkeypatch):
    runner = CliRunner()
    monkeypatch.chdir(tmp_path)
    Path("example.mli").write_text("(* val f : int -> int *)\ntype t = A | B\n", encoding="utf-8")
    result = runner.invoke(cli, ["generate", "example.mli"])

    assert result.exit_code == 0, result.output
    assert "Generated 0 function(s)" in result.output
    assert "Warning: no functions found" in result.output


def test_verbose_generation_prints_each_warning_once(tmp_path, monkeypatch):
    runner = CliRunner()
    monkeypatch.chdir(tmp_path)
    Path("example.mli").write_text("val version : string\nval ok : int -> int\n", encoding="utf-8")
    result = runner.invoke(cli, ["-v", "generate", "example.mli"])

    assert result.exit_code == 0, result.output
    assert result.output.count("'version' is a value, not a function") == 1


def test_generate_bindings_returns_warnings(tmp_path):
    from polyglot_ffi.commands.generate import generate_bindings

    source = tmp_path / "example.mli"
    source.write_text("val version : string\n", encoding="utf-8")
    (tmp_path / "example.ml").write_text('let version = "1"\n', encoding="utf-8")
    result = generate_bindings(
        source_file=str(source),
        output_dir=str(tmp_path / "out"),
        module_name="example",
        target_langs=["python"],
        dry_run=True,
        force=False,
        verbose=True,
    )

    assert result["warnings"] == [
        "line 1: 'version' is a value, not a function; skipped",
        "no functions found: the file declares no 'val' that can be bound, "
        "so the generated bindings are empty",
    ]


def test_watch_reports_warnings(capsys):
    from polyglot_ffi.commands.watch import report_warnings

    report_warnings({"files": [], "warnings": ["line 1: 'x [y]' is skipped"]})
    report_warnings({"files": []})

    assert capsys.readouterr().out.strip() == "Warning: line 1: 'x [y]' is skipped"
