"""
Tests for the configuration-driven commands: what `generate` and `watch`
decide to generate, and where.
"""

from pathlib import Path

import pytest
from click.testing import CliRunner

from polyglot_ffi.cli.main import cli
from polyglot_ffi.commands.generate import generate_bindings
from polyglot_ffi.commands.watch import Regenerator, SourceFileHandler
from polyglot_ffi.core.config import load_config, validate_config
from polyglot_ffi.core.jobs import (
    GenerationJob,
    configured_sources,
    is_generated_file,
    output_dirs,
    resolve_jobs,
    run_build,
)
from polyglot_ffi.utils.errors import ConfigurationError, GenerationError

MLI = "val add : int -> int -> int\n"


def write_project(
    root: Path,
    files: str = '["first.mli"]',
    targets: str = '[[targets]]\nlanguage = "python"\noutput_dir = "generated/python"\n',
    source: str = 'dir = "src"\n',
    extra: str = "",
) -> Path:
    """Write a polyglot.toml and the sources first.mli and second.mli (with .ml) in src/."""
    (root / "src").mkdir(exist_ok=True)
    for name in ("first", "second"):
        (root / "src" / f"{name}.mli").write_text(MLI, encoding="utf-8")
        (root / "src" / f"{name}.ml").write_text("let add x y = x + y\n", encoding="utf-8")
    config = root / "polyglot.toml"
    config.write_text(
        f'[project]\nname = "demo"\n\n[source]\nlanguage = "ocaml"\n{source}files = {files}\n\n'
        f"{targets}\n{extra}",
        encoding="utf-8",
    )
    return config


@pytest.fixture
def project(tmp_path, monkeypatch):
    """An empty project directory, which is also the current directory."""
    root = tmp_path.resolve() / "project"
    root.mkdir()
    monkeypatch.chdir(root)
    return root


def run(*args: str, input: str | None = None):
    return CliRunner().invoke(cli, list(args), obj={}, input=input)


def flat(output: str) -> str:
    """Console output without its line wrapping, which depends on the path lengths."""
    return " ".join(output.split())


class TestResolveJobs:
    def test_without_a_config_a_file_goes_to_generated_for_python(self, project):
        assert resolve_jobs(source_file="x.mli") == [
            GenerationJob(Path("x.mli"), Path("generated"), None, ("python",))
        ]

    def test_without_a_config_or_a_file_there_is_nothing_to_do(self, project):
        with pytest.raises(ConfigurationError, match="No source file provided"):
            resolve_jobs()

    def test_config_gives_source_output_directory_and_libraries(self, project):
        write_project(project, source='dir = "src"\nlibraries = ["str", "unix"]\n')

        assert resolve_jobs() == [
            GenerationJob(
                Path("src/first.mli"), Path("generated/python"), None, ("python",), ("str", "unix")
            )
        ]

    def test_every_configured_file_is_a_job_in_its_own_directory(self, project):
        write_project(project, files='["first.mli", "second.mli"]')

        jobs = resolve_jobs()

        assert [(j.source_file.as_posix(), j.output_dir.as_posix()) for j in jobs] == [
            ("src/first.mli", "generated/python/first"),
            ("src/second.mli", "generated/python/second"),
        ]

    def test_command_line_overrides_the_config(self, project):
        write_project(project, source='dir = "src"\nlibraries = ["str"]\n')

        (job,) = resolve_jobs(source_file="other.mli", output="out", name="thing")

        assert job == GenerationJob(Path("other.mli"), Path("out"), "thing", ("python",), ("str",))

    def test_a_file_on_the_command_line_uses_the_configured_output(self, project):
        write_project(project)

        (job,) = resolve_jobs(source_file="src/second.mli")

        assert job.output_dir == Path("generated/python")

    def test_source_directory_defaults_to_src(self, project):
        write_project(project, source="")

        assert resolve_jobs()[0].source_file == Path("src/first.mli")

    def test_disabled_targets_are_not_generated(self, project):
        write_project(
            project,
            targets='[[targets]]\nlanguage = "python"\nenabled = false\n',
        )

        with pytest.raises(ConfigurationError) as error:
            resolve_jobs()
        assert error.value.message == "No target languages are enabled"

        # Naming the target on the command line turns it on for this run
        (job,) = resolve_jobs(targets=("python",))
        assert job.targets == ("python",)
        assert job.output_dir == Path("generated")

    @pytest.mark.parametrize("language", ["rust", "c"])
    def test_enabled_target_without_a_generator_is_an_error(self, project, language):
        write_project(
            project,
            targets=f'[[targets]]\nlanguage = "python"\n\n[[targets]]\nlanguage = "{language}"\n',
        )

        with pytest.raises(ConfigurationError) as error:
            resolve_jobs()
        assert error.value.message == f"No generator for target '{language}'"
        assert f"Set 'enabled = false' for the {language} target" in error.value.suggestions[1]

    def test_disabled_target_without_a_generator_is_ignored(self, project):
        write_project(
            project,
            targets=(
                '[[targets]]\nlanguage = "python"\n\n'
                '[[targets]]\nlanguage = "rust"\nenabled = false\n'
            ),
        )

        assert [job.targets for job in resolve_jobs()] == [("python",)]

    @pytest.mark.parametrize("target", ["rust", "cobol"])
    def test_unknown_target_on_the_command_line_is_an_error(self, project, target):
        with pytest.raises(ConfigurationError) as error:
            resolve_jobs(source_file="x.mli", targets=(target,))
        assert error.value.message == f"No generator for target '{target}'"
        assert error.value.suggestions == ["Supported targets: python"]

    def test_targets_are_case_insensitive_and_not_repeated(self, project):
        (job,) = resolve_jobs(source_file="x.mli", targets=("Python", "python"))

        assert job.targets == ("python",)

    def test_no_configured_files_is_an_error(self, project):
        write_project(project, files="[]")

        with pytest.raises(ConfigurationError, match="No source files are configured"):
            resolve_jobs()

    def test_name_needs_a_single_source(self, project):
        write_project(project, files='["first.mli", "second.mli"]')

        with pytest.raises(ConfigurationError, match="--name cannot be used"):
            resolve_jobs(name="thing")

    def test_project_directory_can_be_given(self, project, tmp_path, monkeypatch):
        write_project(project)
        monkeypatch.chdir(tmp_path)

        assert resolve_jobs(project)[0].source_file == Path("src/first.mli")
        assert output_dirs(project) == [project / "generated/python"]


class TestConfiguredSources:
    def sources(self, project, files, exclude="[]"):
        config = write_project(project, files=files, source=f'dir = "src"\nexclude = {exclude}\n')
        return [path.as_posix() for path in configured_sources(load_config(config))]

    def test_patterns_are_expanded_in_order(self, project):
        assert self.sources(project, '["*.mli"]') == ["src/first.mli", "src/second.mli"]

    def test_a_file_is_listed_once(self, project):
        assert self.sources(project, '["second.mli", "*.mli"]') == [
            "src/second.mli",
            "src/first.mli",
        ]

    def test_exclude_removes_files_by_name_or_pattern(self, project):
        assert self.sources(project, '["*.mli"]', '["second.mli"]') == ["src/first.mli"]
        assert self.sources(project, '["*.mli"]', '["f*"]') == ["src/second.mli"]
        assert self.sources(project, '["first.mli"]', '["*.mli"]') == []

    def test_exclude_matches_paths_below_the_source_directory(self, project):
        (project / "src" / "internal").mkdir(parents=True)
        (project / "src" / "internal" / "hidden.mli").write_text(MLI)

        assert self.sources(project, '["**/*.mli"]', '["internal/*"]') == [
            "src/first.mli",
            "src/second.mli",
        ]

    def test_a_missing_file_is_kept_so_that_it_is_reported(self, project):
        assert self.sources(project, '["missing.mli"]') == ["src/missing.mli"]


class TestValidateConfig:
    def warnings(self, project, **settings):
        return validate_config(load_config(write_project(project, **settings)))

    def test_a_working_config_has_no_warnings(self, project):
        assert self.warnings(project, files='["first.mli", "s*.mli", "none*.mli"]') == []

    def test_source_directory_defaults_to_src(self, project):
        assert self.warnings(project, source="") == []

    def test_missing_files_and_directories(self, project):
        assert self.warnings(project, files='["gone.mli"]') == [
            f"Source file not found: {Path('src/gone.mli')}"
        ]
        assert self.warnings(project, source='dir = "lib"\n') == [
            "Source directory does not exist: lib",
            f"Source file not found: {Path('lib/first.mli')}",
        ]

    def test_settings_without_effect_are_reported(self, project):
        warnings = self.warnings(
            project,
            targets='[[targets]]\nlanguage = "python"\n\n[[targets]]\nlanguage = "rust"\n',
            extra='[type_mappings.thing]\nocaml = "thing"\npython = "Thing"\n',
        )

        assert warnings == [
            "Target 'rust' has no generator yet; supported: python",
            "[type_mappings] is not used yet and has no effect",
        ]


class TestGenerateCommand:
    def test_issue_71_disabled_target_generates_nothing(self, project):
        write_project(
            project,
            files='["first.mli", "second.mli"]',
            targets='[[targets]]\nlanguage = "python"\nenabled = false\n',
        )

        result = run("generate")

        assert result.exit_code == 1
        assert "No target languages are enabled" in result.output
        assert not (project / "generated").exists()

    def test_generates_every_file_into_the_configured_directory(self, project):
        write_project(project, files='["first.mli", "second.mli"]')

        result = run("generate")

        assert result.exit_code == 0, result.output
        for module in ("first", "second"):
            directory = project / "generated" / "python" / module
            assert (directory / f"{module}_py.py").exists()
            dune = (directory / "dune").read_text(encoding="utf-8")
            assert f"(copy_files# ../../../src/{module}.ml)" in dune
        assert "Generated 2 function(s)" in result.output

    def test_single_file_goes_straight_into_the_output_directory(self, project):
        write_project(project, source='dir = "src"\nlibraries = ["str"]\n')

        result = run("generate")

        assert result.exit_code == 0, result.output
        dune = (project / "generated" / "python" / "dune").read_text(encoding="utf-8")
        assert "(copy_files# ../../src/first.ml)" in dune
        assert "-package threads.posix,str " in dune

    def test_output_option_overrides_the_config(self, project):
        write_project(project)

        result = run("generate", "-o", "out")

        assert result.exit_code == 0, result.output
        assert (project / "out" / "first_py.py").exists()
        assert not (project / "generated").exists()

    @pytest.mark.parametrize("target", ["rust", "cobol"])
    def test_unknown_target_fails_instead_of_reporting_success(self, project, target):
        (project / "x.mli").write_text(MLI)

        result = run("generate", "x.mli", "--target", target)

        assert result.exit_code == 1
        assert f"No generator for target '{target}'" in result.output
        assert "successfully" not in result.output
        assert not (project / "generated").exists()

    def test_enabled_target_without_generator_fails(self, project):
        write_project(project, targets='[[targets]]\nlanguage = "rust"\n')

        result = run("generate")

        assert result.exit_code == 1
        assert "No generator for target 'rust'" in result.output

    def test_dry_run_writes_nothing(self, project):
        write_project(project)

        result = run("generate", "--dry-run")

        assert result.exit_code == 0, result.output
        assert "first_py.py" in result.output
        assert not (project / "generated").exists()

    def test_no_file_and_no_config(self, project):
        result = run("generate")

        assert result.exit_code == 1
        assert "No source file provided and no polyglot.toml found" in result.output

    def test_config_warnings_are_shown(self, project):
        write_project(project, files='["first.mli", "gone.mli"]')

        result = run("generate")

        assert result.exit_code == 1
        assert "Source file not found" in result.output

    def test_warnings_name_the_file_when_there_are_several(self, project):
        write_project(project, files='["first.mli", "second.mli"]')
        (project / "src" / "second.mli").write_text(MLI + "val version : string\n")

        result = run("generate")

        assert result.exit_code == 0, result.output
        assert "second.mli: line 2: 'version' is a value" in flat(result.output)


class TestForce:
    def generate(self, project, force=False, dry_run=False):
        return generate_bindings(
            source_file=str(project / "src" / "first.mli"),
            output_dir=str(project / "out"),
            module_name=None,
            target_langs=["python"],
            dry_run=dry_run,
            force=force,
            verbose=False,
        )

    def test_generated_files_are_replaced_without_force(self, project):
        write_project(project)
        self.generate(project)
        (project / "src" / "first.mli").write_text(MLI + "val sub : int -> int -> int\n")

        self.generate(project)

        assert "def sub(" in (project / "out" / "first_py.py").read_text(encoding="utf-8")

    def test_a_hand_written_file_is_not_overwritten(self, project):
        write_project(project)
        (project / "out").mkdir()
        (project / "out" / "dune").write_text("(my own rules)")

        with pytest.raises(GenerationError) as error:
            self.generate(project)

        assert "did not generate" in error.value.message
        assert str(project / "out" / "dune") in error.value.message
        # Nothing was written, not even the files that were free
        assert [p.name for p in (project / "out").iterdir()] == ["dune"]

    def test_force_overwrites(self, project):
        write_project(project)
        (project / "out").mkdir()
        (project / "out" / "dune").write_text("(my own rules)")

        self.generate(project, force=True)

        assert is_generated_file(project / "out" / "dune")

    def test_dry_run_does_not_check_or_write(self, project):
        write_project(project)
        (project / "out").mkdir()
        (project / "out" / "dune").write_text("(my own rules)")

        result = self.generate(project, dry_run=True)

        assert len(result["files"]) == 7
        assert (project / "out" / "dune").read_text() == "(my own rules)"

    def test_force_option_on_the_command_line(self, project):
        write_project(project)
        (project / "generated" / "python").mkdir(parents=True)
        (project / "generated" / "python" / "dune").write_text("(my own rules)")

        refused = run("generate")
        assert refused.exit_code == 1
        assert "Refusing to overwrite" in refused.output

        assert run("generate", "--force").exit_code == 0

    def test_unknown_target_is_rejected(self, project):
        write_project(project)

        with pytest.raises(GenerationError, match="No generator for target 'rust'"):
            generate_bindings(
                source_file=str(project / "src" / "first.mli"),
                output_dir=str(project / "out"),
                module_name=None,
                target_langs=["python", "rust"],
                dry_run=False,
                force=False,
                verbose=False,
            )
        assert not (project / "out").exists()

    def test_is_generated_file(self, project):
        (project / "ours").write_text("(lang dune 3.16)\n; Generated by polyglot-ffi\n")
        (project / "theirs").write_text("x" * 500 + "Generated by polyglot-ffi")
        (project / "binary").write_bytes(b"\xff\xfe\x00")

        assert is_generated_file(project / "ours")
        assert not is_generated_file(project / "theirs")
        for header in (
            "# Generated by polyglot-ffi\n# demo_py.py\n",
            "/* Generated by polyglot-ffi */\n",
            "(* Generated by polyglot-ffi *)\r\nopen Ctypes\r\n",
            "; Generated by polyglot-ffi\n(library)\n",
        ):
            (project / "file").write_text(header)
            assert is_generated_file(project / "file"), header
        # Mentioning the words is not the same as carrying the comment
        for text in (
            "# Bindings\n\nGenerated by polyglot-ffi. Do not edit.\n",
            "This directory is `Generated by polyglot-ffi`\n",
            "# Generated by polyglot-ffi and then edited by hand\n",
            "\n" * 6 + "# Generated by polyglot-ffi\n",
        ):
            (project / "file").write_text(text)
            assert not is_generated_file(project / "file"), text
        assert not is_generated_file(project / "binary")
        assert not is_generated_file(project / "missing")
        assert not is_generated_file(project)


class TestSourceLocation:
    def test_missing_implementation_is_a_warning(self, project):
        write_project(project)
        (project / "src" / "first.ml").unlink()

        result = generate_bindings(
            source_file="src/first.mli",
            output_dir="out",
            module_name=None,
            target_langs=["python"],
            dry_run=True,
            force=False,
            verbose=False,
        )

        (warning,) = result["warnings"]
        assert warning.startswith(f"{Path('src/first.ml')} not found")

    def test_sources_in_the_output_directory_are_not_copied(self, project):
        (project / "first.mli").write_text(MLI)

        result = generate_bindings(
            source_file="first.mli",
            output_dir=".",
            module_name=None,
            target_langs=["python"],
            dry_run=False,
            force=False,
            verbose=False,
        )

        assert result["warnings"] == []
        assert "copy_files" not in (project / "dune").read_text(encoding="utf-8")

    def test_source_on_another_drive_is_referenced_by_absolute_path(self, project, mocker):
        from polyglot_ffi.commands import generate

        mocker.patch.object(generate.os.path, "relpath", side_effect=ValueError("no common drive"))

        location = generate._relative_source_dir(project / "src" / "x.mli", project / "out")

        assert location == (project / "src").as_posix()


class TestBuild:
    def test_dune_runs_in_the_output_directory(self, project, mocker):
        completed = mocker.Mock(returncode=0, stdout="", stderr="")
        runner = mocker.patch("polyglot_ffi.core.jobs.subprocess.run", return_value=completed)

        assert run_build(Path("generated")) == (True, "dune build (in generated)")
        runner.assert_called_once_with(
            ["dune", "build"], cwd=Path("generated"), capture_output=True, text=True
        )

    def test_custom_command_runs_in_the_project(self, project, mocker):
        completed = mocker.Mock(returncode=0, stdout="", stderr="")
        runner = mocker.patch("polyglot_ffi.core.jobs.subprocess.run", return_value=completed)

        assert run_build(Path("generated"), "make lib", quiet=False) == (True, "make lib")
        runner.assert_called_once_with("make lib", shell=True, capture_output=False, text=True)

    def test_failure_reports_the_output(self, project, mocker):
        completed = mocker.Mock(returncode=1, stdout="", stderr="Error: no rule\n")
        mocker.patch("polyglot_ffi.core.jobs.subprocess.run", return_value=completed)

        assert run_build(Path("out")) == (False, "dune build (in out) failed:\nError: no rule")
        assert run_build(Path("out"), "make", quiet=False) == (False, "make failed")

    def test_missing_dune(self, project, mocker):
        mocker.patch("polyglot_ffi.core.jobs.subprocess.run", side_effect=FileNotFoundError)

        succeeded, detail = run_build(Path("out"))

        assert not succeeded
        assert "dune not found" in detail

    def test_auto_build_builds_after_generating(self, project, mocker):
        write_project(project, extra="[build]\nauto_build = true\n")
        build = mocker.patch("polyglot_ffi.core.jobs.run_build", return_value=(True, "built it"))

        result = run("generate")

        assert result.exit_code == 0, result.output
        build.assert_called_once_with(Path("generated/python"), None)
        assert "Built: built it" in result.output

    def test_build_command_runs_once_for_the_project(self, project, mocker):
        write_project(
            project,
            files='["first.mli", "second.mli"]',
            extra='[build]\nauto_build = true\nbuild_command = "make all"\n',
        )
        build = mocker.patch("polyglot_ffi.core.jobs.run_build", return_value=(True, "make all"))

        assert run("generate").exit_code == 0
        build.assert_called_once_with(Path("generated/python/first"), "make all")

    def test_failed_build_fails_the_command(self, project, mocker):
        write_project(project, extra="[build]\nauto_build = true\n")
        mocker.patch("polyglot_ffi.core.jobs.run_build", return_value=(False, "dune [x] failed"))

        result = run("generate")

        assert result.exit_code == 1
        assert "Build failed: dune [x] failed" in result.output

    def test_no_build_without_auto_build_or_on_a_dry_run(self, project, mocker):
        build = mocker.patch("polyglot_ffi.core.jobs.run_build")

        write_project(project)
        assert run("generate").exit_code == 0
        write_project(project, extra="[build]\nauto_build = true\n")
        assert run("generate", "--dry-run").exit_code == 0

        build.assert_not_called()


class TestRegenerator:
    """Watch mode generates what `generate` does (issue 73)."""

    def test_jobs_are_those_of_generate(self, project):
        write_project(project, files='["first.mli", "second.mli"]')

        regenerator = Regenerator(project)

        assert regenerator.jobs == resolve_jobs()
        assert regenerator.watched_files == {
            project / "polyglot.toml",
            project / "src" / "first.mli",
            project / "src" / "second.mli",
        }
        assert regenerator.watched_dirs == {project, project / "src"}

    def test_a_source_change_regenerates_that_file_with_the_config(self, project):
        write_project(project, source='dir = "src"\nlibraries = ["str"]\n')
        regenerator = Regenerator(project)

        (result,) = regenerator.regenerate(project / "src" / "first.mli")

        assert Path(result["output_dir"]) == Path("generated/python")
        dune = (project / "generated" / "python" / "dune").read_text(encoding="utf-8")
        assert "-package threads.posix,str " in dune
        assert "(libraries ctypes str)" in dune

    def test_a_config_change_reloads_and_regenerates_everything(self, project):
        write_project(project)
        regenerator = Regenerator(project)
        write_project(project, files='["first.mli", "second.mli"]', source='dir = "src"\n')

        results = regenerator.regenerate(project / "polyglot.toml")

        assert [Path(r["output_dir"]).name for r in results] == ["first", "second"]
        assert project / "src" / "second.mli" in regenerator.watched_files
        assert (project / "generated" / "python" / "second" / "second_py.py").exists()

    def test_a_broken_config_is_an_error_and_the_next_change_recovers(self, project):
        config = write_project(project)
        regenerator = Regenerator(project)
        good = config.read_text(encoding="utf-8")

        config.write_text("[project", encoding="utf-8")
        with pytest.raises(ConfigurationError):
            regenerator.regenerate(config)

        config.write_text(good, encoding="utf-8")
        assert len(regenerator.regenerate(config)) == 1

    def test_an_unrelated_file_regenerates_nothing(self, project):
        write_project(project)
        regenerator = Regenerator(project)

        assert regenerator.regenerate(project / "src" / "second.mli") == []
        assert not (project / "generated").exists()

    def test_explicit_files_replace_the_configured_ones(self, project):
        write_project(project)

        regenerator = Regenerator(project, [project / "src" / "second.mli"])

        assert [job.source_file.name for job in regenerator.jobs] == ["second.mli"]
        assert regenerator.jobs[0].output_dir == Path("generated/python")
        assert project / "polyglot.toml" in regenerator.watched_files

    def test_without_a_config_explicit_files_use_the_defaults(self, project):
        (project / "x.mli").write_text(MLI)

        regenerator = Regenerator(project, [project / "x.mli"])

        assert regenerator.watched_files == {project / "x.mli"}
        (result,) = regenerator.regenerate(project / "x.mli")
        assert Path(result["output_dir"]) == Path("generated")

    def test_a_directory_is_watched_with_everything_below_it(self, project):
        (project / "lib" / "deep").mkdir(parents=True)
        (project / "lib" / "a.mli").write_text(MLI)
        (project / "lib" / "deep" / "b.mli").write_text(MLI)

        regenerator = Regenerator(project, [project / "lib"])

        assert sorted(job.source_file.name for job in regenerator.jobs) == ["a.mli", "b.mli"]
        assert regenerator.is_watched(project / "lib" / "a.mli")
        assert project / "lib" in regenerator.watched_dirs

        # A file created later is picked up
        new = project / "lib" / "deep" / "third.mli"
        new.write_text(MLI)
        assert regenerator.is_watched(new)
        assert not regenerator.is_watched(project / "lib" / "notes.txt")
        assert not regenerator.is_watched(project / "elsewhere.mli")
        # Everything is regenerated: each module has its own directory
        results = regenerator.regenerate(new)
        assert sorted(Path(r["output_dir"]).as_posix() for r in results) == [
            "generated/a",
            "generated/b",
            "generated/third",
        ]
        assert new in regenerator.watched_files
        assert len(regenerator.regenerate(new)) == 1

    def test_nothing_to_watch(self, project):
        regenerator = Regenerator(project)

        assert regenerator.jobs == []
        assert regenerator.watched_files == set()

    def test_build_runs_where_the_bindings_were_generated(self, project, mocker):
        write_project(project, files='["first.mli", "second.mli"]')
        build = mocker.patch("polyglot_ffi.commands.watch.run_build", return_value=(True, "ok"))
        regenerator = Regenerator(project, build=True)

        results = regenerator.regenerate(project / "polyglot.toml")
        assert regenerator.run_builds(results) == [(True, "ok"), (True, "ok")]

        assert [call.args for call in build.call_args_list] == [
            (Path("generated/python/first"), None),
            (Path("generated/python/second"), None),
        ]

    def test_build_command_from_the_config_runs_once(self, project, mocker):
        write_project(
            project,
            files='["first.mli", "second.mli"]',
            extra='[build]\nbuild_command = "make"\n',
        )
        build = mocker.patch("polyglot_ffi.commands.watch.run_build", return_value=(True, "make"))
        regenerator = Regenerator(project, verbose=True)

        regenerator.run_builds(regenerator.regenerate(project / "polyglot.toml"))

        build.assert_called_once_with(Path("generated/python/first"), "make", quiet=False)


class TestSourceFileHandlerEvents:
    """Editors save in different ways; each has to count as a change."""

    def handler(self, project, **options):
        changed: list[Path] = []
        watched = project / "x.mli"
        watched.write_text(MLI)
        return SourceFileHandler({watched}, changed.append, **options), changed, watched

    def event(self, mocker, **fields):
        fields.setdefault("is_directory", False)
        fields.setdefault("dest_path", "")
        return mocker.Mock(**fields)

    def test_created_file(self, project, mocker):
        handler, changed, watched = self.handler(project)

        handler.on_created(self.event(mocker, src_path=str(watched)))
        handler.on_created(self.event(mocker, src_path=str(watched), is_directory=True))

        assert changed == [watched]

    def test_rename_onto_a_watched_file(self, project, mocker):
        handler, changed, watched = self.handler(project)

        handler.on_moved(
            self.event(mocker, src_path=str(project / ".x.swp"), dest_path=str(watched))
        )
        handler.on_moved(
            self.event(mocker, src_path=str(watched), dest_path=str(project / "x.bak"))
        )
        handler.on_moved(self.event(mocker, src_path=str(watched), is_directory=True))

        assert changed == [watched]

    def test_path_given_as_bytes(self, project, mocker):
        handler, changed, watched = self.handler(project)

        handler.on_modified(self.event(mocker, src_path=str(watched).encode()))

        assert changed == [watched]

    def test_is_watched_accepts_new_files(self, project, mocker):
        handler, changed, watched = self.handler(
            project, is_watched=lambda path: path.suffix == ".mli"
        )
        new = project / "new.mli"

        handler.on_created(self.event(mocker, src_path=str(new)))
        handler.on_created(self.event(mocker, src_path=str(project / "notes.txt")))

        assert changed == [new]

    def test_one_save_reported_twice_is_one_change(self, project, mocker):
        handler, changed, watched = self.handler(project, time_provider=lambda: 100.0)

        handler.on_created(self.event(mocker, src_path=str(watched)))
        handler.on_modified(self.event(mocker, src_path=str(watched)))

        assert changed == [watched]

    def test_events_queued_during_a_slow_callback_are_the_same_save(self, project, mocker):
        """A build takes seconds; the save's other events arrive when it returns."""
        clock = [100.0]
        changed: list[Path] = []
        watched = project / "x.mli"
        watched.write_text(MLI)

        def slow_callback(path: Path) -> None:
            changed.append(path)
            clock[0] += 30.0  # the build

        handler = SourceFileHandler({watched}, slow_callback, time_provider=lambda: clock[0])
        event = self.event(mocker, src_path=str(watched))

        handler.on_created(event)
        handler.on_modified(event)
        assert changed == [watched]

        # Much later, an event for the unchanged file counts again
        clock[0] += 5.0
        handler.on_modified(event)
        assert changed == [watched, watched]

    def test_an_edit_made_during_a_slow_callback_is_not_lost(self, project, mocker):
        clock = [100.0]
        changed: list[Path] = []
        watched = project / "x.mli"
        watched.write_text(MLI)

        def slow_callback(path: Path) -> None:
            changed.append(path)
            clock[0] += 30.0
            if len(changed) == 1:
                watched.write_text(MLI + "val sub : int -> int -> int\n")

        handler = SourceFileHandler({watched}, slow_callback, time_provider=lambda: clock[0])
        event = self.event(mocker, src_path=str(watched))

        handler.on_modified(event)
        handler.on_modified(event)

        assert changed == [watched, watched]

    def test_a_failing_callback_still_ends_the_save(self, project, mocker):
        clock = [100.0]
        calls: list[Path] = []
        watched = project / "x.mli"
        watched.write_text(MLI)

        def failing_callback(path: Path) -> None:
            calls.append(path)
            clock[0] += 30.0
            raise RuntimeError("boom")

        handler = SourceFileHandler({watched}, failing_callback, time_provider=lambda: clock[0])
        event = self.event(mocker, src_path=str(watched))

        with pytest.raises(RuntimeError):
            handler.on_modified(event)
        handler.on_modified(event)

        assert calls == [watched]


class FakeObserver:
    """Stands in for the watchdog observer: records what is watched, starts nothing."""

    instances: list["FakeObserver"] = []

    def __init__(self):
        self.scheduled: list[tuple[str, bool]] = []
        self.handler = None
        self.started = self.stopped = self.joined = False
        FakeObserver.instances.append(self)

    def schedule(self, handler, path, recursive=False):
        self.handler = handler
        self.scheduled.append((path, recursive))
        return (path, recursive)

    def unschedule(self, watch):
        self.scheduled.remove(watch)

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def join(self):
        self.joined = True


class TestWatchFiles:
    """The watch loop, with the observer and the clock replaced."""

    @pytest.fixture
    def watch(self, mocker, capsys):
        """Run watch_files; `during` is called with the event handler while it watches."""
        from polyglot_ffi.commands import watch as watch_module

        FakeObserver.instances = []
        mocker.patch.object(watch_module, "Observer", FakeObserver)

        def start(paths=(), during=None, **options):
            def sleep(seconds):
                if during is not None:
                    during(FakeObserver.instances[-1].handler)
                raise KeyboardInterrupt

            mocker.patch.object(watch_module.time, "sleep", side_effect=sleep)
            watch_module.watch_files([Path(p) for p in paths], **options)
            observer = FakeObserver.instances[-1] if FakeObserver.instances else None
            return observer, capsys.readouterr().out

        return start

    def test_nothing_to_watch(self, project, watch, capsys):
        with pytest.raises(SystemExit) as stopped:
            watch()

        assert stopped.value.code == 1
        assert "No files to watch" in capsys.readouterr().out

    def test_invalid_config_is_reported(self, project, watch, capsys):
        (project / "polyglot.toml").write_text("[project")

        with pytest.raises(SystemExit) as stopped:
            watch()

        assert stopped.value.code == 1
        assert "TOML syntax error" in capsys.readouterr().out

    def test_watches_the_configured_files_until_interrupted(self, project, watch):
        write_project(project)

        observer, output = watch()

        assert observer.started and observer.stopped and observer.joined
        assert sorted(observer.scheduled) == [(str(project), False), (str(project / "src"), False)]
        assert "Watching 2 file(s)" in output
        assert "Total regenerations: 0" in output

    def test_directories_are_watched_recursively(self, project, watch):
        (project / "lib").mkdir()

        observer, output = watch(paths=[project / "lib"])

        assert observer.scheduled == [(str(project / "lib"), True)]
        assert "**/*.mli" in output.replace("\n", "")

    def test_a_change_regenerates_and_reports_warnings(self, project, watch):
        write_project(project)
        source = project / "src" / "first.mli"
        source.write_text(MLI + "val version : string\n")

        observer, output = watch(during=lambda handler: handler.on_change_callback(source))

        assert (project / "generated" / "python" / "first_py.py").exists()
        assert "Change detected: first.mli" in output
        assert "Regenerated 7 file(s)" in output
        assert "'version' is a value" in output
        assert "Successes: 1" in output

    def test_a_config_change_updates_what_is_watched(self, project, watch):
        config = write_project(project)

        def edit_config(handler):
            write_project(project, files='["first.mli", "second.mli"]')
            handler.on_change_callback(config)
            assert project / "src" / "second.mli" in handler.watched_files

        observer, output = watch(during=edit_config)

        assert "Regenerated 14 file(s)" in output

    def test_build_results_are_reported(self, project, watch, mocker):
        write_project(project, files='["first.mli", "second.mli"]')
        mocker.patch(
            "polyglot_ffi.commands.watch.run_build",
            side_effect=[(True, "dune build (in a)"), (False, "dune build (in b) failed")],
        )

        observer, output = watch(
            build=True,
            during=lambda handler: handler.on_change_callback(project / "polyglot.toml"),
        )

        assert "Build successful: dune build (in a)" in output
        assert "Build failed: dune build (in b) failed" in output

    def test_generation_errors_do_not_stop_the_watch(self, project, watch):
        write_project(project)
        source = project / "src" / "first.mli"

        def break_things(handler):
            source.write_text("val f : 'a -> 'a\n")
            handler.on_change_callback(source)
            source.unlink()
            handler.on_change_callback(source)

        observer, output = watch(during=break_things)

        assert "type variable 'a" in output
        assert "Generation failed: Source file not found" in output
        assert "Failures: 2" in output
        assert observer.joined


class TestCleanCommand:
    def generate(self, project):
        write_project(project)
        assert run("generate").exit_code == 0
        return project / "generated" / "python"

    def test_asks_and_keeps_everything_on_no(self, project):
        output_dir = self.generate(project)

        result = run("clean", input="n\n")

        assert result.exit_code == 0
        assert "Remove 7 item(s)?" in result.output
        assert "Nothing removed" in result.output
        assert len(list(output_dir.iterdir())) == 7

    def test_removes_on_yes(self, project):
        output_dir = self.generate(project)

        result = run("clean", input="y\n")

        assert result.exit_code == 0
        assert "Cleaned 7 item(s)" in result.output
        assert list(output_dir.iterdir()) == []

    def test_yes_option_does_not_ask(self, project):
        self.generate(project)

        result = run("clean", "--all", "--yes")

        assert result.exit_code == 0
        assert "item(s)?" not in result.output
        assert not (project / "generated").exists()

    def test_no_answer_aborts(self, project):
        output_dir = self.generate(project)

        result = run("clean", input="")

        assert result.exit_code == 1
        assert len(list(output_dir.iterdir())) == 7

    def test_dry_run_does_not_ask(self, project):
        output_dir = self.generate(project)

        result = run("clean", "--dry-run")

        assert result.exit_code == 0
        assert "Dry run complete - 7 item(s) would be removed" in result.output
        assert len(list(output_dir.iterdir())) == 7

    def test_unsafe_output_directory_is_an_error(self, project):
        write_project(project, targets='[[targets]]\nlanguage = "python"\noutput_dir = "."\n')

        result = run("clean", "--all", "--yes", "-v")

        assert result.exit_code == 1
        assert "it is the project directory itself" in flat(result.output)
        assert (project / "src" / "first.mli").exists()

    def test_unexpected_error_is_reported(self, project, mocker):
        mocker.patch("polyglot_ffi.commands.clean.clean_project", side_effect=RuntimeError("boom"))

        result = run("clean", "--yes")

        assert result.exit_code == 1
        assert "Error: boom" in result.output


class TestInitCommand:
    def test_creates_a_project_for_python(self, project):
        result = run("init", "demo")

        assert result.exit_code == 0, result.output
        assert 'output_dir = "generated"' in (project / "demo" / "polyglot.toml").read_text()

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            (["demo", "--lang", "go"], "Unsupported target language: go. Supported: python"),
            (["demo", "--lang", "rust"], "Unsupported target language: rust"),
            (["demo", "--template", "fancy"], "Unknown template: fancy"),
            (["a/b"], "must be a name, not a path"),
            (["123abc"], "cannot start with a digit"),
        ],
    )
    def test_invalid_requests_create_nothing(self, project, arguments, message):
        result = run("init", *arguments)

        assert result.exit_code == 1
        assert message in " ".join(result.output.split())
        assert list(project.iterdir()) == []

    def test_interactive_setup_offers_only_what_can_be_generated(self, project):
        result = run("init", "--interactive", input="asked\n")

        assert result.exit_code == 0, result.output
        assert "Target language: python" in result.output
        assert "rust" not in result.output and "go," not in result.output
        assert (project / "asked" / "src" / "asked.mli").exists()

    def test_interactive_setup_with_a_choice_of_languages(self, project, mocker):
        """When a second generator exists, the prompt offers it."""
        mocker.patch("polyglot_ffi.core.config.GENERATOR_TARGETS", ("python", "rust"))

        result = run("init", "--interactive", input="asked\npython\n")

        assert "Target language (python, rust)" in result.output
        assert result.exit_code == 0, result.output


class TestReviewFindings:
    """Cases raised in review of the configuration-driven commands."""

    def test_nothing_is_written_if_any_job_would_overwrite(self, project):
        """The refusal covers every job, not only the one with the foreign file."""
        write_project(project, files='["first.mli", "second.mli"]')
        blocked = project / "generated" / "python" / "second"
        blocked.mkdir(parents=True)
        (blocked / "dune").write_text("(my own rules)")

        result = run("generate")

        assert result.exit_code == 1
        assert "Refusing to overwrite" in result.output
        assert not (project / "generated" / "python" / "first").exists()
        assert [p.name for p in blocked.iterdir()] == ["dune"]

    def test_nothing_is_written_if_any_job_cannot_be_parsed(self, project):
        write_project(project, files='["first.mli", "second.mli"]')
        (project / "src" / "second.mli").write_text("val f : 'a -> 'a\n")

        assert run("generate").exit_code == 1
        assert not (project / "generated").exists()

    def test_generate_jobs_dry_run_and_force(self, project):
        from polyglot_ffi.commands.generate import generate_jobs

        write_project(project, files='["first.mli", "second.mli"]')
        jobs = resolve_jobs()
        blocked = project / "generated" / "python" / "second"
        blocked.mkdir(parents=True)
        (blocked / "dune").write_text("(my own rules)")

        results = generate_jobs(jobs, dry_run=True, force=False, verbose=False)
        assert [len(result["files"]) for result in results] == [7, 7]
        assert (blocked / "dune").read_text() == "(my own rules)"

        generate_jobs(jobs, dry_run=False, force=True, verbose=False)
        assert is_generated_file(blocked / "dune")
        assert (project / "generated" / "python" / "first" / "first_py.py").exists()

    def test_modules_with_the_same_name_are_rejected(self, project):
        write_project(project, files='["client/api.mli", "server/api.mli"]')

        with pytest.raises(ConfigurationError) as error:
            resolve_jobs()

        message = error.value.message.replace("\\", "/")
        assert "src/client/api.mli and src/server/api.mli would both be generated" in message
        assert run("generate").exit_code == 1
        assert not (project / "generated").exists()

    def test_names_that_sanitize_to_the_same_module_are_rejected(self, project):
        write_project(project, files='["my-lib.mli", "my_lib.mli"]')

        with pytest.raises(ConfigurationError, match="would both be generated into"):
            resolve_jobs()

    def test_a_file_listed_twice_is_one_job(self, project):
        assert len(resolve_jobs(source_file=["x.mli", Path("x.mli")])) == 1

    def test_several_files_on_the_command_line_get_a_directory_each(self, project):
        jobs = resolve_jobs(source_file=["a.mli", "b.mli"])

        assert [job.output_dir.as_posix() for job in jobs] == ["generated/a", "generated/b"]

    def test_module_name_option_does_not_rename_the_sources(self, project):
        """`-n renamed` names the bindings; OCaml still compiles api.ml."""
        (project / "src").mkdir()
        (project / "src" / "api.mli").write_text(MLI)
        (project / "src" / "api.ml").write_text("let add x y = x + y\n")

        result = run("generate", "src/api.mli", "-n", "renamed")

        assert result.exit_code == 0, result.output
        assert "Warning" not in result.output
        dune = (project / "generated" / "dune").read_text(encoding="utf-8")
        assert "(copy_files# ../src/api.ml)" in dune
        assert "(copy_files# ../src/api.mli)" in dune
        assert "(deps api.ml api.mli renamed_stubs.c renamed_stubs.h)" in dune
        assert "-o librenamed%{ext_dll}" in dune
        assert "api.ml renamed_stubs.c" in dune
        assert "renamed.ml" not in dune
        assert (project / "generated" / "renamed_py.py").exists()

    def test_source_file_that_is_not_a_module_name_is_a_warning(self, project):
        (project / "my-lib.mli").write_text(MLI)
        (project / "my_lib.ml").write_text("let add x y = x + y\n")

        result = generate_bindings(
            source_file="my-lib.mli",
            output_dir="out",
            module_name=None,
            target_langs=["python"],
            dry_run=True,
            force=False,
            verbose=False,
        )

        (warning,) = result["warnings"]
        assert warning.startswith("'my-lib' is not a valid OCaml module name")
        assert "my_lib.mli and my_lib.ml" in warning

    def test_source_name_that_cannot_be_a_module_falls_back_to_the_given_name(self, project):
        (project / "1st.mli").write_text(MLI)

        result = generate_bindings(
            source_file="1st.mli",
            output_dir="out",
            module_name="first",
            target_langs=["python"],
            dry_run=False,
            force=False,
            verbose=False,
        )

        assert "'1st' is not a valid OCaml module name" in result["warnings"][0]
        assert "(copy_files# ../first.ml)" in (project / "out" / "dune").read_text()

    def test_generate_build_option(self, project, mocker):
        write_project(project)
        build = mocker.patch("polyglot_ffi.core.jobs.run_build", return_value=(True, "built"))

        assert run("generate", "--build").exit_code == 0
        build.assert_called_once_with(Path("generated/python"), None)

        # Without a configuration too
        build.reset_mock()
        (project / "polyglot.toml").unlink()
        assert run("generate", "src/first.mli", "--build").exit_code == 0
        build.assert_called_once_with(Path("generated"), None)


class TestCleanReviewFindings:
    def build_output(self, directory: Path) -> None:
        """What `dune build` leaves: copies of the generated files, and the library."""
        copies = directory / "_build" / "default"
        copies.mkdir(parents=True)
        (copies / "dune").write_text("; Generated by polyglot-ffi\n")
        (copies / "first_stubs.c").write_text("/* Generated by polyglot-ffi */\n")
        (directory / "libfirst.so").write_text("library")
        (directory / "__pycache__").mkdir()

    def test_all_after_a_plain_clean_still_finds_the_build_output(self, project):
        write_project(project)
        assert run("generate").exit_code == 0
        output_dir = project / "generated" / "python"
        self.build_output(output_dir)

        assert run("clean", "--yes").exit_code == 0
        assert sorted(p.name for p in output_dir.iterdir()) == [
            "__pycache__",
            "_build",
            "libfirst.so",
        ]

        result = run("clean", "--all", "--yes")

        assert result.exit_code == 0
        assert "Cleaned 3 item(s)" in result.output
        assert not (project / "generated").exists()

    def test_another_build_in_the_output_directory_is_left_alone(self, project):
        write_project(project)
        output_dir = project / "generated" / "python"
        (output_dir / "_build" / "default").mkdir(parents=True)
        (output_dir / "_build" / "default" / "dune").write_text("(my own rules)")
        (output_dir / "libvendored.so").write_text("library")

        result = run("clean", "--all", "--yes")

        assert "No generated files found" in result.output
        assert (output_dir / "_build").exists()
        assert (output_dir / "libvendored.so").exists()

    def test_a_file_that_quotes_the_comment_is_not_removed(self, project):
        """A README or a hand-written file may mention or even start with the words."""
        write_project(project)
        assert run("generate").exit_code == 0
        output_dir = project / "generated" / "python"
        (output_dir / "README.md").write_text("# Generated by polyglot-ffi\n\nDo not edit.\n")
        (output_dir / "notes.txt").write_text("Generated by polyglot-ffi, see README\n")
        (output_dir / "helper.py").write_text("# Generated by polyglot-ffi\n")

        result = run("clean", "--all", "--yes")

        assert result.exit_code == 0
        assert sorted(p.name for p in output_dir.iterdir()) == [
            "README.md",
            "helper.py",
            "notes.txt",
        ]


class TestWatchReviewFindings:
    def test_a_file_written_just_after_it_was_created_is_not_missed(self, project, mocker):
        """An editor may create the file empty and write its content a moment later."""
        clock = [100.0]
        seen: list[str] = []
        watched = project / "x.mli"
        watched.write_text("")
        handler = SourceFileHandler(
            {watched}, lambda path: seen.append(path.read_text()), time_provider=lambda: clock[0]
        )
        event = mocker.Mock(src_path=str(watched), dest_path="", is_directory=False)

        handler.on_created(event)
        clock[0] += 0.01
        watched.write_text(MLI)
        handler.on_modified(event)
        handler.on_modified(event)  # the same save, reported again

        assert seen == ["", MLI]

    def test_build_and_output_directories_are_not_sources(self, project):
        (project / "src").mkdir()
        (project / "src" / "x.mli").write_text(MLI)
        for copy in ("_build/default/x.mli", "generated/x.mli", ".git/x.mli", "src/_build/x.mli"):
            (project / copy).parent.mkdir(parents=True, exist_ok=True)
            (project / copy).write_text(MLI)

        regenerator = Regenerator(project, [project])

        assert [job.source_file for job in regenerator.jobs] == [project / "src" / "x.mli"]
        for copy in ("_build/default/x.mli", "_build/new.mli", "generated/x.mli", ".git/x.mli"):
            assert not regenerator.is_watched(project / copy), copy
            assert regenerator.regenerate(project / copy) == []
        assert regenerator.is_watched(project / "src" / "new.mli")

    def test_configured_output_directories_are_not_sources(self, project):
        write_project(
            project, targets='[[targets]]\nlanguage = "python"\noutput_dir = "bindings"\n'
        )
        (project / "bindings").mkdir()
        (project / "bindings" / "copy.mli").write_text(MLI)

        regenerator = Regenerator(project, [project / "src", project / "bindings"])

        assert sorted(job.source_file.name for job in regenerator.jobs) == [
            "first.mli",
            "second.mli",
        ]
        assert not regenerator.is_watched(project / "bindings" / "copy.mli")

    def test_a_file_named_twice_is_watched_once(self, project):
        (project / "lib").mkdir()
        (project / "lib" / "a.mli").write_text(MLI)

        regenerator = Regenerator(project, [project / "lib", Path("lib/a.mli")])

        assert len(regenerator.jobs) == 1

    def test_a_new_file_that_cannot_be_added_is_forgotten(self, project):
        (project / "lib" / "one").mkdir(parents=True)
        (project / "lib" / "two").mkdir()
        (project / "lib" / "one" / "api.mli").write_text(MLI)
        regenerator = Regenerator(project, [project / "lib"])
        clash = project / "lib" / "two" / "api.mli"
        clash.write_text(MLI)

        with pytest.raises(ConfigurationError, match="would both be generated into"):
            regenerator.regenerate(clash)

        assert len(regenerator.jobs) == 1
        assert len(regenerator.regenerate(project / "lib" / "one" / "api.mli")) == 1

    def test_subscriptions_follow_the_configuration(self, project, mocker, capsys):
        """After `dir` changes from src to lib, edits in lib have to be seen."""
        from polyglot_ffi.commands import watch as watch_module

        FakeObserver.instances = []
        mocker.patch.object(watch_module, "Observer", FakeObserver)
        config = write_project(project)
        (project / "lib").mkdir()
        (project / "lib" / "first.mli").write_text(MLI)
        (project / "lib" / "first.ml").write_text("let add x y = x + y\n")
        scheduled: list[list[tuple[str, bool]]] = []

        def sleep(seconds):
            observer = FakeObserver.instances[-1]
            scheduled.append(sorted(observer.scheduled))
            write_project(project, source='dir = "lib"\n')
            observer.handler.on_change_callback(config)
            scheduled.append(sorted(observer.scheduled))
            raise KeyboardInterrupt

        mocker.patch.object(watch_module.time, "sleep", side_effect=sleep)
        watch_module.watch_files([])

        assert scheduled == [
            [(str(project), False), (str(project / "src"), False)],
            [(str(project), False), (str(project / "lib"), False)],
        ]


class TestDuneQuoting:
    @pytest.mark.parametrize(
        ("directory", "expected"),
        [
            ("../src", "(copy_files# ../src/api.ml)"),
            ("../ocaml sources", '(copy_files# "../ocaml sources/api.ml")'),
            ('../we"ird', '(copy_files# "../we\\"ird/api.ml")'),
            ("C:/a(b)", '(copy_files# "C:/a(b)/api.ml")'),
            ("../%{x}", '(copy_files# "../\\%{x}/api.ml")'),
        ],
    )
    def test_source_paths_are_quoted_when_needed(self, directory, expected):
        from polyglot_ffi.generators.dune_gen import DuneGenerator

        assert expected in DuneGenerator().generate_dune("api", source_dir=directory)
