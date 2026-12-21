"""
Unit tests for init command.
"""

import tempfile
from pathlib import Path

import pytest

from polyglot_ffi.commands.init import (
    generate_config,
    generate_makefile,
    generate_readme,
    init_project,
)


class TestInitProject:
    """Test project initialization."""

    @pytest.fixture
    def temp_dir(self):
        """Create temporary directory for tests."""
        with tempfile.TemporaryDirectory() as tmpdir:
            yield Path(tmpdir)

    def test_init_basic_project(self, temp_dir, monkeypatch):
        """Test initializing a basic project."""
        monkeypatch.chdir(temp_dir)

        result = init_project(
            name="my_project",
            target_langs=["python"],
            template="library",
            verbose=False,
        )

        assert result["success"]
        assert "my_project" in result["project_path"]

        # Check that project directory was created
        project_path = temp_dir / "my_project"
        assert project_path.exists()
        assert project_path.is_dir()

    def test_init_creates_structure(self, temp_dir, monkeypatch):
        """Test that init creates correct directory structure."""
        monkeypatch.chdir(temp_dir)

        init_project(
            name="test_project",
            target_langs=["python"],
            template="library",
            verbose=False,
        )

        project_path = temp_dir / "test_project"

        # Check directories
        assert (project_path / "src").exists()
        assert (project_path / "src").is_dir()

        # Check files
        assert (project_path / "polyglot.toml").exists()
        assert (project_path / "README.md").exists()
        assert (project_path / "Makefile").exists()
        assert (project_path / ".gitignore").exists()
        assert (project_path / "src" / "test_project.mli").exists()
        assert (project_path / "src" / "test_project.ml").exists()

    def test_init_creates_valid_mli(self, temp_dir, monkeypatch):
        """Test that generated .mli file is valid."""
        monkeypatch.chdir(temp_dir)

        init_project(
            name="example",
            target_langs=["python"],
            template="library",
            verbose=False,
        )

        mli_path = temp_dir / "example" / "src" / "example.mli"
        content = mli_path.read_text()

        # Should contain example functions
        assert "val greet" in content
        assert "string -> string" in content
        assert "val add" in content
        assert "int -> int -> int" in content
        assert "(** " in content  # Documentation comments

    def test_init_creates_valid_ml(self, temp_dir, monkeypatch):
        """Test that generated .ml file is valid."""
        monkeypatch.chdir(temp_dir)

        init_project(
            name="example",
            target_langs=["python"],
            template="library",
            verbose=False,
        )

        ml_path = temp_dir / "example" / "src" / "example.ml"
        content = ml_path.read_text()

        # Should contain implementations
        assert "let greet" in content
        assert "let add" in content
        assert "Callback.register" in content

    def test_init_existing_directory_fails(self, temp_dir, monkeypatch):
        """Test that init fails if directory already exists."""
        monkeypatch.chdir(temp_dir)

        # Create the directory first
        (temp_dir / "existing").mkdir()

        with pytest.raises(ValueError) as exc_info:
            init_project(
                name="existing",
                target_langs=["python"],
                template="library",
                verbose=False,
            )

        assert "already exists" in str(exc_info.value)

    def test_init_returns_files_list(self, temp_dir, monkeypatch):
        """Test that init returns list of created files."""
        monkeypatch.chdir(temp_dir)

        result = init_project(
            name="filetest",
            target_langs=["python"],
            template="library",
            verbose=False,
        )

        assert "files_created" in result
        files = result["files_created"]

        assert "polyglot.toml" in files
        assert "README.md" in files
        assert "Makefile" in files
        assert ".gitignore" in files
        assert "src/filetest.mli" in files
        assert "src/filetest.ml" in files

    def test_init_rejects_targets_without_a_generator(self, temp_dir, monkeypatch):
        """A project that `generate` could do nothing with is not created."""
        monkeypatch.chdir(temp_dir)

        for langs in (["python", "rust"], ["go"], ["cobol"]):
            with pytest.raises(ValueError) as error:
                init_project(name="multi", target_langs=langs, template="library", verbose=False)
            assert "Unsupported target language" in str(error.value)
            assert "Supported: python" in str(error.value)

        assert not (temp_dir / "multi").exists()

    def test_init_rejects_unknown_templates(self, temp_dir, monkeypatch):
        monkeypatch.chdir(temp_dir)

        with pytest.raises(ValueError, match="Unknown template: fancy. Available: library"):
            init_project(name="p", target_langs=["python"], template="fancy", verbose=False)

        assert not (temp_dir / "p").exists()

    @pytest.mark.parametrize(
        "name", ["123abc", "my lib", "my.lib", "a/b", "a\\b", "_x", "", ".", "..", "../up"]
    )
    def test_init_leaves_nothing_behind_for_an_invalid_name(self, temp_dir, monkeypatch, name):
        """The name is checked before anything is created, so a retry is not blocked."""
        project = temp_dir / "project"
        project.mkdir()
        monkeypatch.chdir(project)

        with pytest.raises(ValueError):
            init_project(name=name, target_langs=["python"], template="library", verbose=False)

        assert list(project.iterdir()) == []
        assert [p.name for p in temp_dir.iterdir()] == ["project"]

    def test_init_removes_the_project_if_it_cannot_be_completed(
        self, temp_dir, monkeypatch, mocker
    ):
        monkeypatch.chdir(temp_dir)
        mocker.patch(
            "polyglot_ffi.commands.init.generate_makefile", side_effect=OSError("disk full")
        )

        with pytest.raises(OSError, match="disk full"):
            init_project(name="p", target_langs=["python"], template="library", verbose=False)

        assert not (temp_dir / "p").exists()

    def test_init_accepts_a_language_in_any_case_once(self, temp_dir, monkeypatch):
        monkeypatch.chdir(temp_dir)

        init_project(name="p", target_langs=["Python", "python"], template="library", verbose=False)

        config = (temp_dir / "p" / "polyglot.toml").read_text()
        assert config.count("[[targets]]") == 1
        assert 'language = "python"' in config

    def test_init_with_a_hyphenated_name(self, temp_dir, monkeypatch):
        """The directory keeps the name; files and commands use the module name."""
        monkeypatch.chdir(temp_dir)

        init_project(name="my-lib", target_langs=["python"], template="library", verbose=False)

        project = temp_dir / "my-lib"
        assert (project / "src" / "my_lib.mli").exists()
        makefile = (project / "Makefile").read_text(encoding="utf-8")
        readme = (project / "README.md").read_text(encoding="utf-8")
        assert "import my_lib_py" in makefile
        assert "my-lib.mli" not in makefile + readme
        assert "my-lib_py" not in makefile + readme
        assert "from my_lib_py import greet, add" in readme
        assert "yourorg" not in readme

    def test_init_project_is_valid_and_consistent(self, temp_dir, monkeypatch):
        """The config passes `check`, and the Makefile builds where `generate` writes."""
        from polyglot_ffi.core.config import load_config, validate_config
        from polyglot_ffi.core.jobs import resolve_jobs

        monkeypatch.chdir(temp_dir)
        init_project(name="demo", target_langs=["python"], template="library", verbose=False)
        monkeypatch.chdir(temp_dir / "demo")

        config = load_config(Path("polyglot.toml"))
        assert validate_config(config) == []
        (job,) = resolve_jobs()
        assert job.source_file == Path("src/demo.mli")
        assert job.output_dir == Path("generated")
        makefile = Path("Makefile").read_text(encoding="utf-8")
        assert "OUTPUT_DIR = generated\n" in makefile
        assert "\tpolyglot-ffi generate --build\n" in makefile


class TestGenerateConfig:
    """Test configuration generation."""

    def test_generate_config_basic(self):
        """Test generating basic configuration."""
        config = generate_config("my_project", "my_project", ["python"])

        assert "my_project" in config
        assert "[project]" in config
        assert 'name = "my_project"' in config
        assert "[source]" in config
        assert "[[targets]]" in config

    def test_generate_config_with_multiple_langs(self):
        """Test generating config with multiple target languages."""
        config = generate_config("multi_proj", "multi_proj", ["python", "rust"])

        assert "multi_proj" in config
        # Config should include project name and structure
        assert "[project]" in config

    def test_generate_config_has_bindings_section(self):
        """Test that config includes source and target sections."""
        config = generate_config("test", "test", ["python"])

        assert "[source]" in config
        assert "[[targets]]" in config
        assert 'language = "python"' in config

    def test_generate_config_includes_source_file(self):
        """Test that config references the source .mli file."""
        config = generate_config("mylib", "mylib", ["python"])

        assert "mylib.mli" in config


class TestGenerateReadme:
    """Test README generation."""

    def test_generate_readme_basic(self):
        """Test generating basic README."""
        readme = generate_readme("my_project", ["python"])

        assert "# my_project" in readme
        assert "Polyglot FFI" in readme

    def test_generate_readme_has_quickstart(self):
        """Test that README includes quickstart section."""
        readme = generate_readme("test_proj", ["python"])

        assert "Quick Start" in readme
        assert "polyglot-ffi generate" in readme
        assert "make" in readme

    def test_generate_readme_has_structure(self):
        """Test that README shows project structure."""
        readme = generate_readme("example", ["python"])

        assert "Project Structure" in readme
        assert "polyglot.toml" in readme
        assert "example.mli" in readme
        assert "generated/" in readme

    def test_generate_readme_has_workflow(self):
        """Test that README includes development workflow."""
        readme = generate_readme("workflow_test", ["python"])

        assert "Development Workflow" in readme
        assert "Edit" in readme or "edit" in readme

    def test_generate_readme_includes_examples(self):
        """Test that README includes usage examples."""
        readme = generate_readme("lib_example", ["python"])

        assert "python" in readme.lower() or "Python" in readme
        assert "greet" in readme
        assert "add" in readme

    def test_generate_readme_warns_about_generated(self):
        """Test that README warns not to edit generated files."""
        readme = generate_readme("test", ["python"])

        assert "generated" in readme.lower()
        assert "auto-generated" in readme.lower()


class TestGenerateMakefile:
    """Test Makefile generation."""

    def test_generate_makefile_basic(self):
        """Test generating basic Makefile."""
        makefile = generate_makefile("my_project")

        assert "Makefile for my_project" in makefile
        assert ".PHONY" in makefile

    def test_generate_makefile_has_targets(self):
        """Test that Makefile has all required targets."""
        makefile = generate_makefile("test_proj")

        assert "generate:" in makefile
        assert "build:" in makefile
        assert "clean:" in makefile
        assert "test:" in makefile

    def test_generate_makefile_generate_target(self):
        """The generate target lets polyglot.toml say what to generate."""
        makefile = generate_makefile("example")

        assert "\tpolyglot-ffi generate\n" in makefile

    def test_generate_makefile_build_target(self):
        """Test that build target uses dune."""
        makefile = generate_makefile("buildtest")

        # The command knows the output directory; the Makefile does not repeat it
        assert "\tpolyglot-ffi generate --build\n" in makefile
        assert "dune build" not in makefile

    def test_generate_makefile_clean_target(self):
        """Test that clean target removes generated files."""
        makefile = generate_makefile("cleantest")

        assert "polyglot-ffi clean --all --yes" in makefile
        assert "rm -rf" not in makefile

    def test_generate_makefile_test_target(self):
        """The test target loads the wrapper without naming its functions."""
        makefile = generate_makefile("pytest")

        assert 'python3 -c "import pytest_py;' in makefile
        assert "greet" not in makefile

    def test_generate_makefile_uses_the_module_name(self):
        """A hyphenated project name is not a module name."""
        makefile = generate_makefile("my-lib", "my_lib", "generated")

        assert "Makefile for my-lib" in makefile
        assert "import my_lib_py" in makefile
        assert "my-lib_py" not in makefile
        assert generate_makefile("my-lib") == makefile

    def test_generate_makefile_uses_the_output_directory(self):
        makefile = generate_makefile("lib", "lib", "out/python")

        assert "OUTPUT_DIR = out/python\n" in makefile
        assert makefile.count("cd $(OUTPUT_DIR) && ") == 1
        assert "out/python" not in makefile.replace("OUTPUT_DIR = out/python", "")
