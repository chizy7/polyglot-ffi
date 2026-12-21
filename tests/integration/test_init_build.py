"""
End-to-end test of a new project: `init`, then the Makefile it wrote.

Skipped when the OCaml toolchain or make is missing.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from polyglot_ffi.commands.init import init_project


def _have_toolchain() -> bool:
    if sys.platform == "win32":
        return False
    if not all(shutil.which(tool) for tool in ("dune", "ocamlfind", "make")):
        return False
    probe = subprocess.run(["ocamlfind", "query", "ctypes", "str"], capture_output=True, text=True)
    return probe.returncode == 0


pytestmark = pytest.mark.skipif(not _have_toolchain(), reason="OCaml toolchain not installed")


@pytest.fixture
def environment() -> dict[str, str]:
    """An environment in which `polyglot-ffi` and `python3` are the ones under test."""
    bin_dir = str(Path(sys.executable).parent)
    return {**os.environ, "PATH": bin_dir + os.pathsep + os.environ.get("PATH", "")}


def make(project: Path, target: str, environment: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["make", target], cwd=project, env=environment, capture_output=True, text=True, timeout=600
    )


def test_make_test_works_in_a_new_project(tmp_path, monkeypatch, environment):
    """A hyphenated name, a library with C stubs, and no manual copying of sources."""
    monkeypatch.chdir(tmp_path)
    init_project(name="my-lib", target_langs=["python"], template="library", verbose=False)
    project = tmp_path / "my-lib"

    # Use a library that has to be linked (Str), as a real project would
    config = project / "polyglot.toml"
    config.write_text(
        config.read_text(encoding="utf-8").replace(
            '# libraries = ["str", "unix"]', 'libraries = ["str", "unix"]'
        ),
        encoding="utf-8",
    )
    implementation = project / "src" / "my_lib.ml"
    implementation.write_text(
        implementation.read_text(encoding="utf-8").replace(
            '"Hello, " ^ name ^ "!"',
            'Str.global_replace (Str.regexp "o") "0" ("Hello, " ^ name ^ "!")',
        ),
        encoding="utf-8",
    )

    result = make(project, "test", environment)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "loaded my_lib_py" in result.stdout
    # The link step did not warn about repeated or missing libraries
    assert "warning" not in result.stderr.lower(), result.stderr

    generated = project / "generated"
    assert not (generated / "my_lib.ml").exists()
    call = subprocess.run(
        [sys.executable, "-c", "import my_lib_py as m; print(m.greet('World'), m.add(2, 3))"],
        cwd=generated,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert call.stdout.strip() == "Hell0, W0rld! 5", call.stderr

    # An edit to the implementation is picked up without regenerating by hand
    implementation.write_text(
        implementation.read_text(encoding="utf-8").replace("x + y", "x + y + 100"),
        encoding="utf-8",
    )
    assert make(project, "build", environment).returncode == 0
    call = subprocess.run(
        [sys.executable, "-c", "import my_lib_py as m; print(m.add(2, 3))"],
        cwd=generated,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert call.stdout.strip() == "105", call.stderr

    # `make clean` removes what was generated and built, and nothing else
    result = make(project, "clean", environment)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not generated.exists()
    assert sorted(p.name for p in (project / "src").iterdir()) == ["my_lib.ml", "my_lib.mli"]


def test_wrapper_says_how_to_build_a_missing_library(tmp_path, monkeypatch, environment):
    monkeypatch.chdir(tmp_path)
    init_project(name="demo", target_langs=["python"], template="library", verbose=False)
    project = tmp_path / "demo"
    assert make(project, "generate", environment).returncode == 0

    result = subprocess.run(
        [sys.executable, "-c", "import demo_py"],
        cwd=project / "generated",
        capture_output=True,
        text=True,
        timeout=300,
    )

    assert result.returncode != 0
    (message,) = [line for line in result.stderr.splitlines() if line.startswith("ImportError")]
    assert message == (
        "ImportError: demo_py cannot load the OCaml library libdemo.so, which has not been "
        f"built. Build it by running `dune build` in {(project / 'generated').resolve()}."
    )


def test_builds_with_a_renamed_module_from_a_directory_with_a_space(tmp_path, environment):
    """`-n` names the bindings, not the OCaml sources; the source path is quoted for dune."""
    sources = tmp_path / "ocaml sources"
    sources.mkdir()
    (sources / "api.mli").write_text("val add : int -> int -> int\n", encoding="utf-8")
    (sources / "api.ml").write_text(
        'let add x y = x + y\nlet () = Callback.register "add" add\n', encoding="utf-8"
    )

    generated = subprocess.run(
        ["polyglot-ffi", "generate", "ocaml sources/api.mli", "-n", "renamed", "--build"],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=600,
    )

    assert generated.returncode == 0, generated.stdout + generated.stderr
    call = subprocess.run(
        [sys.executable, "-c", "import renamed_py as m; print(m.add(2, 3))"],
        cwd=tmp_path / "generated",
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert call.stdout.strip() == "5", call.stderr
