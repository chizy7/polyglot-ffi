"""
Builds that used to fail or misbehave: awkward names, OCaml output, start-up errors.

Skipped when the OCaml toolchain is missing.
"""

import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from polyglot_ffi.commands.generate import generate_bindings


def _have_toolchain() -> bool:
    if sys.platform == "win32" or not shutil.which("dune") or not shutil.which("ocamlfind"):
        return False
    probe = subprocess.run(
        ["ocamlfind", "query", "ctypes", "ctypes.foreign"], capture_output=True, text=True
    )
    return probe.returncode == 0


pytestmark = pytest.mark.skipif(not _have_toolchain(), reason="OCaml toolchain not installed")


def build(root: Path, module: str, mli: str, ml: str) -> Path:
    """Generate and build bindings for a module; return the directory holding them."""
    (root / f"{module}.mli").write_text(textwrap.dedent(mli), encoding="utf-8")
    (root / f"{module}.ml").write_text(textwrap.dedent(ml), encoding="utf-8")
    out = root / "generated"
    generate_bindings(
        source_file=str(root / f"{module}.mli"),
        output_dir=str(out),
        module_name=module,
        target_langs=["python"],
        dry_run=False,
        force=True,
        verbose=False,
    )
    result = subprocess.run(["dune", "build"], cwd=out, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return out


def python(directory: Path, code: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)],
        cwd=directory,
        capture_output=True,
        text=True,
        timeout=300,
    )


def test_names_the_generated_code_uses_itself(tmp_path):
    """
    A capitalised module, functions named like Ctypes values, labels that are
    C keywords or OCaml runtime macros: all build and can be called.
    """
    out = build(
        tmp_path,
        "MyLib",
        """
        val bool : string -> bool
        val returning : int -> int
        val int64_t : float -> float
        val ptr : int -> bool
        val check : typeof:string -> asm:int -> local_roots:int -> int
        """,
        """
        let bool s = s = "yes"
        let returning x = x + 1
        let int64_t f = f *. 2.
        let ptr n = n > 0
        let check ~typeof ~asm ~local_roots = String.length typeof + asm + local_roots
        let () =
          Callback.register "bool" bool;
          Callback.register "returning" returning;
          Callback.register "int64_t" int64_t;
          Callback.register "ptr" ptr;
          Callback.register "check" check
        """,
    )

    result = python(
        out,
        """
        import MyLib_py as m
        print(m.bool_("yes"), m.returning(1), m.int64_t(1.5), m.ptr(3))
        print(m.check(typeof_="ab", asm_=1, local_roots_=2))
        """,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["True", "2", "3.0", "True", "5"]


def test_ocaml_output_is_flushed_when_python_exits(tmp_path):
    out = build(
        tmp_path,
        "talk",
        "val say : string -> unit\n",
        """
        let say s = print_string s
        let () = at_exit (fun () -> print_string "at_exit ran\\n")
        let () = Callback.register "say" say
        """,
    )

    result = python(out, "import talk_py as m\nm.say('from OCaml\\n')\n")

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["from OCaml", "at_exit ran"]


def test_an_exception_while_the_ocaml_code_starts_is_an_import_error(tmp_path):
    out = build(
        tmp_path,
        "broken",
        "val f : int -> int\n",
        """
        let f x = x
        let () = Callback.register "f" f
        let () = failwith "cannot start"
        """,
    )

    result = python(
        out,
        """
        try:
            import broken_py
        except ImportError as error:
            print("ImportError:", error)
        print("still running")
        """,
    )

    assert result.returncode == 0, result.stderr
    assert 'the OCaml code failed to start: Failure("cannot start")' in result.stdout
    assert result.stdout.splitlines()[-1] == "still running"
