"""Names, paths and source text that used to break generation or the commands."""

from pathlib import Path

import pytest
from click.testing import CliRunner

from polyglot_ffi.cli.main import cli
from polyglot_ffi.commands.clean import find_generated_files
from polyglot_ffi.commands.generate import generate_bindings
from polyglot_ffi.core.config import load_config, validate_config
from polyglot_ffi.core.jobs import output_dirs, resolve_jobs
from polyglot_ffi.generators.ctypes_gen import CtypesGenerator
from polyglot_ffi.generators.dune_gen import DuneGenerator
from polyglot_ffi.parsers.ocaml import parse_mli_file, parse_mli_string
from polyglot_ffi.utils.errors import ConfigurationError
from polyglot_ffi.utils.naming import safe_parameter_name, sanitize_module_name

CONFIG = """\
[project]
name = "demo"

[source]
language = "ocaml"
dir = "src"
files = {files}

[[targets]]
language = "python"
output_dir = "{output_dir}"
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path.resolve() / "project"
    (root / "src").mkdir(parents=True)
    (root / "src" / "api.mli").write_text("val f : int -> int\n", encoding="utf-8")
    monkeypatch.chdir(root)
    return root


def run(*args: str, input: str | None = None):
    return CliRunner().invoke(cli, list(args), obj={}, input=input)


class TestNames:
    def test_function_named_like_a_ctypes_value_does_not_shadow_it(self):
        module = parse_mli_string(
            "val bool : string -> bool\nval returning : int -> int\nval bool_ : int -> bool\n"
        )

        description = CtypesGenerator().generate_function_description(module)

        # The C names are unchanged; only the OCaml bindings are renamed
        assert '  let bool__ =\n    F.foreign "ml_bool"' in description
        assert '  let returning_ =\n    F.foreign "ml_returning"' in description
        assert '  let bool_ =\n    F.foreign "ml_bool_"' in description

    def test_dune_library_name_starts_with_a_lowercase_letter(self):
        generator = DuneGenerator()

        dune = generator.generate_dune("MyLib")
        project = generator.generate_dune_project("MyLib")

        assert "(name myLib_bindings)" in dune
        assert "(external_library_name myLib)" in dune
        # The files keep the module's own name
        assert "libMyLib%{ext_dll}" in dune
        assert "MyLib_stubs.c" in dune
        assert "(name myLib_bindings)" in project

    @pytest.mark.parametrize("name", ["c", "C", "ctypes", "type_description", "types_generated"])
    def test_module_names_of_the_generated_library_are_refused(self, name):
        with pytest.raises(ValueError, match="the generated bindings contain a module"):
            sanitize_module_name(name)

    def test_module_name_must_be_ascii(self):
        with pytest.raises(ValueError, match="it contains 'é'"):
            sanitize_module_name("café")

    @pytest.mark.parametrize("label", ["typeof", "asm", "alignof", "local_roots"])
    def test_labels_that_c_cannot_use_get_an_underscore(self, label):
        assert safe_parameter_name(label) == label + "_"

    def test_reserved_file_name_among_several_is_a_configuration_error(self, project):
        (project / "src" / "c.mli").write_text("val g : int -> int\n", encoding="utf-8")
        Path("polyglot.toml").write_text(
            CONFIG.format(files='["*.mli"]', output_dir="generated"), encoding="utf-8"
        )

        with pytest.raises(ConfigurationError, match="c.mli: Module name 'c' is invalid"):
            resolve_jobs()


class TestParser:
    def test_predefined_abstract_types_are_opaque(self):
        module = parse_mli_string("val f : in_channel -> out_channel -> floatarray\n")

        assert [p.type.name for p in module.functions[0].params] == ["in_channel", "out_channel"]

    def test_injectivity_annotation(self):
        module = parse_mli_string("type !'a box\ntype (+'a, !'b) pair\nval f : int box -> int\n")

        assert module.warnings == []
        assert len(module.functions) == 1

    def test_space_after_the_question_mark_of_an_optional_argument(self):
        module = parse_mli_string("val f : ? x : int -> unit -> int\n")

        assert module.functions[0].params[0].name == "x"

    def test_latin_1_source(self, tmp_path):
        source = tmp_path / "old.mli"
        source.write_bytes(b"(** caf\xe9 *)\nval f : int -> int\n")

        module = parse_mli_file(source)

        assert module.functions[0].doc == "café"

    @pytest.mark.parametrize("newline", [b"\r\n", b"\r"])
    def test_line_numbers_with_other_line_endings(self, tmp_path, newline):
        source = tmp_path / "dos.mli"
        source.write_bytes(newline.join([b"val f : int -> int", b"val version : string", b""]))

        module = parse_mli_file(source)

        assert [w.split(":")[0] for w in module.warnings] == ["line 2"]

    def test_suggestions_are_plain_text(self):
        from polyglot_ffi.utils.errors import ParseError, suggest_syntax_fix

        with pytest.raises(ParseError) as error:
            parse_mli_string("val f : str -> int\n")

        assert "Did you mean 'string'?" in error.value.suggestions
        assert not any(
            "[" in s for s in suggest_syntax_fix("val f int") + suggest_syntax_fix("type t = {")
        )

    def test_utf_8_source_with_a_byte_order_mark(self, tmp_path):
        source = tmp_path / "bom.mli"
        source.write_bytes(b"\xef\xbb\xbfval f : int -> int\n")

        assert [f.name for f in parse_mli_file(source).functions] == ["f"]


class TestConfiguredPaths:
    def test_absolute_source_file(self, project):
        absolute = project / "src" / "api.mli"
        Path("polyglot.toml").write_text(
            CONFIG.format(files=f'["{absolute.as_posix()}"]', output_dir="generated"),
            encoding="utf-8",
        )

        (job,) = resolve_jobs()

        assert job.source_file == Path(absolute.as_posix())
        assert run("generate", "--dry-run").exit_code == 0

    def test_absolute_entry_with_pattern_characters_is_one_file(self, tmp_path, monkeypatch):
        root = tmp_path.resolve() / "project[1]"
        (root / "src").mkdir(parents=True)
        (root / "src" / "api.mli").write_text("val f : int -> int\n", encoding="utf-8")
        monkeypatch.chdir(root)
        absolute = (root / "src" / "api.mli").as_posix()
        Path("polyglot.toml").write_text(
            CONFIG.format(files=f'["{absolute}"]', output_dir="generated"), encoding="utf-8"
        )

        assert validate_config(load_config(Path("polyglot.toml"))) == []
        assert [job.source_file for job in resolve_jobs()] == [Path(absolute)]

    def test_the_same_file_written_two_ways_is_one_source(self, project):
        absolute = (project / "src" / "api.mli").as_posix()
        Path("polyglot.toml").write_text(
            CONFIG.format(files=f'["api.mli", "{absolute}"]', output_dir="generated"),
            encoding="utf-8",
        )

        assert [job.source_file for job in resolve_jobs()] == [Path("src/api.mli")]

    def test_exclude_is_relative_to_an_absolute_source_directory(self, project):
        (project / "src" / "internal").mkdir()
        (project / "src" / "internal" / "hidden.mli").write_text("val g : int -> int\n")
        config = CONFIG.format(files='["**/*.mli"]', output_dir="generated").replace(
            'dir = "src"', f'dir = "{(project / "src").as_posix()}"\nexclude = ["internal/*"]'
        )
        Path("polyglot.toml").write_text(config, encoding="utf-8")

        assert [job.source_file.name for job in resolve_jobs()] == ["api.mli"]

    def test_empty_source_entry(self, project):
        Path("polyglot.toml").write_text(
            CONFIG.format(files='[""]', output_dir="generated"), encoding="utf-8"
        )

        result = run("generate")

        assert result.exit_code == 1
        assert "An entry of 'files' in the source section is empty" in result.output

    def test_empty_output_dir_means_the_default_for_generate_and_clean(self, project):
        Path("polyglot.toml").write_text(
            CONFIG.format(files='["api.mli"]', output_dir=""), encoding="utf-8"
        )

        (job,) = resolve_jobs()

        assert job.output_dir == Path("generated")
        assert output_dirs(project) == [project / "generated"]

    def test_toml_hint_is_printed_as_written(self, project):
        Path("polyglot.toml").write_text('[project\nname = "x"\n', encoding="utf-8")

        result = run("generate")

        assert result.exit_code == 1
        assert "Example: [project] or [[targets]]" in result.output
        with pytest.raises(ConfigurationError) as error:
            load_config(Path("polyglot.toml"))
        assert "Example: [project] or [[targets]]" in error.value.suggestions

    def test_linked_source_finds_the_implementation_behind_the_link(self, project):
        if not hasattr(Path, "symlink_to"):  # pragma: no cover
            pytest.skip("no symbolic links")
        (project / "src" / "api.ml").write_text("let f x = x\n", encoding="utf-8")
        (project / "links").mkdir()
        try:
            (project / "links" / "api.mli").symlink_to(project / "src" / "api.mli")
        except OSError:  # pragma: no cover - Windows without the privilege
            pytest.skip("cannot create symbolic links")

        result = generate_bindings(
            source_file="links/api.mli",
            output_dir="out",
            module_name=None,
            target_langs=["python"],
            dry_run=True,
            force=False,
            verbose=False,
        )

        assert result["warnings"] == []


class TestCommands:
    def test_clean_all_keeps_libraries_it_did_not_build(self, project):
        assert run("generate", "src/api.mli").exit_code == 0
        output = project / "generated"
        (output / "_build").mkdir()
        for name in ("libapi.so", "api_bindings.opam", "libuser.so", "other_bindings.opam"):
            (output / name).write_text("")

        selected = {path.name for path in find_generated_files([output], all_files=True)}

        assert {"libapi.so", "api_bindings.opam", "_build"} <= selected
        assert not {"libuser.so", "other_bindings.opam"} & selected

    def test_check_lang_implies_the_dependency_check(self, project):
        Path("polyglot.toml").write_text(
            CONFIG.format(files='["api.mli"]', output_dir="generated"), encoding="utf-8"
        )

        result = run("check", "--lang", "ocaml")

        assert result.exit_code == 0
        assert "Dependencies:" in result.output
        assert "dune" in result.output
        assert "cargo" not in result.output

    def test_check_refuses_an_unknown_language(self, project):
        result = run("check", "--lang", "cobol")

        assert result.exit_code == 1
        assert "Unknown language 'cobol'" in result.output

    def test_interactive_init_offers_the_name_given(self, project):
        result = run("init", "--interactive", "given-name", input="\n")

        assert result.exit_code == 0, result.output
        assert (project / "given-name" / "polyglot.toml").exists()
        assert not (project / "my-lib").exists()
