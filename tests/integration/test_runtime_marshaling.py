"""
Build real bindings with OCaml and call them from Python.

These tests generate bindings for a small OCaml library, compile them with
dune, and check the values that cross the boundary in both directions. They
are skipped when the OCaml toolchain (dune, ocamlfind, ctypes) is missing.
"""

import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from polyglot_ffi.commands.generate import generate_bindings

MLI = """\
val add : int -> int -> int
val add5 : int -> int -> int -> int -> int -> int
val half : float -> float
val negate : bool -> bool
val echo : string -> string
val log : string -> unit
val answer : unit -> int
val unit_mid : int -> unit -> int
val unit_first : unit -> int -> int

val opt_int : int option -> int
val opt_str : string option -> string
val find_int : int -> int option
val find_bool : int -> bool option
val find_float : int -> float option
val find_str : int -> string option
val opt_opt : int -> int option option

val sum : int list -> int
val range : int -> int list
val bools : bool list -> bool list
val floats : float list -> float list
val names : string list -> string list
val zip : int list -> string list -> (int * string) list
val nested : int -> int list list
val deep : int list list list -> int
val opt_list : int -> int list option
val list_opt : unit -> int option list
val tuple_list_in : (string * int) list -> int
val units : unit list -> unit list

val swap : int * string -> string * int
val tup3 : int * bool * float -> float * bool * int
val nest_tuple : (int * (string * bool)) -> ((bool * string) * int)
val tuple_with_list : int -> int * string list
val tuple_with_opt : int -> int * string option
val complex : (string * int list) option list -> (string * int list) option list
"""

ML = """\
let add a b = a + b
let add5 a b c d e = a + b + c + d + e
let half x = x /. 2.0
let negate b = not b
let echo s = s
let log _ = ()
let answer () = 42
let unit_mid n () = n + 1
let unit_first () n = n + 2

let opt_int = function None -> -1 | Some n -> n
let opt_str = function None -> "none" | Some s -> "some:" ^ s
let find_int n = if n < 0 then None else Some n
let find_bool n = if n < 0 then None else Some (n > 0)
let find_float n = if n < 0 then None else Some (float_of_int n)
let find_str n = if n < 0 then None else Some (string_of_int n)
let opt_opt n = if n < 0 then None else if n = 0 then Some None else Some (Some n)

let sum l = List.fold_left ( + ) 0 l
let range n = List.init n (fun i -> i)
let bools l = List.map not l
let floats l = List.map (fun x -> x *. 2.0) l
let names l = List.map String.uppercase_ascii l
let zip a b = List.combine a b
let nested n = List.init n (fun i -> List.init i (fun j -> j))
let deep l = List.fold_left ( + ) 0 (List.concat (List.concat l))
let opt_list n = if n < 0 then None else Some (List.init n (fun i -> i))
let list_opt () = [ Some 1; None; Some 0 ]
let units l = () :: l
let tuple_list_in l = List.fold_left (fun acc (s, n) -> acc + String.length s + n) 0 l

let swap (n, s) = (s, n)
let tup3 (n, b, f) = (f, b, n)
let nest_tuple (n, (s, b)) = ((b, s), n)
let tuple_with_list n = (n, List.init n string_of_int)
let tuple_with_opt n = (n, if n < 0 then None else Some (string_of_int n))
let complex l = List.rev l

let () =
  Callback.register "add" add;
  Callback.register "add5" add5;
  Callback.register "half" half;
  Callback.register "negate" negate;
  Callback.register "echo" echo;
  Callback.register "log" log;
  Callback.register "answer" answer;
  Callback.register "unit_mid" unit_mid;
  Callback.register "unit_first" unit_first;
  Callback.register "opt_int" opt_int;
  Callback.register "opt_str" opt_str;
  Callback.register "find_int" find_int;
  Callback.register "find_bool" find_bool;
  Callback.register "find_float" find_float;
  Callback.register "find_str" find_str;
  Callback.register "opt_opt" opt_opt;
  Callback.register "sum" sum;
  Callback.register "range" range;
  Callback.register "bools" bools;
  Callback.register "floats" floats;
  Callback.register "names" names;
  Callback.register "zip" zip;
  Callback.register "nested" nested;
  Callback.register "deep" deep;
  Callback.register "opt_list" opt_list;
  Callback.register "list_opt" list_opt;
  Callback.register "tuple_list_in" tuple_list_in;
  Callback.register "units" units;
  Callback.register "swap" swap;
  Callback.register "tup3" tup3;
  Callback.register "nest_tuple" nest_tuple;
  Callback.register "tuple_with_list" tuple_with_list;
  Callback.register "tuple_with_opt" tuple_with_opt;
  Callback.register "complex" complex
"""

# (expression, expected value). Evaluated in a subprocess with the module as `m`.
CASES = [
    # Scalars. OCaml ints are 63 bits wide.
    ("m.add(2, 3)", 5),
    ("m.add(2**31 - 1, 1)", 2**31),
    ("m.add(2**62 - 1, 0)", 2**62 - 1),
    ("m.add(-(2**62), 0)", -(2**62)),
    ("m.add5(1, 2, 3, 4, 5)", 15),
    ("m.half(3.0)", 1.5),
    ("m.half(3)", 1.5),
    ("m.negate(True)", False),
    ("m.negate(False)", True),
    ("m.log('x')", None),
    ("m.answer()", 42),
    ("m.unit_mid(1)", 2),
    ("m.unit_first(1)", 3),
    # Strings, including empty, non-ASCII and embedded NUL
    ("m.echo('hello')", "hello"),
    ("m.echo('')", ""),
    ("m.echo('h\\u00e9llo \\u4e16\\u754c')", "h\u00e9llo \u4e16\u754c"),
    ("m.echo('a\\x00b')", "a\x00b"),
    # Options as parameters and results
    ("m.opt_int(5)", 5),
    ("m.opt_int(0)", 0),
    ("m.opt_int(None)", -1),
    ("m.opt_str('x')", "some:x"),
    ("m.opt_str('')", "some:"),
    ("m.opt_str(None)", "none"),
    ("m.find_int(7)", 7),
    ("m.find_int(0)", 0),
    ("m.find_int(-1)", None),
    ("m.find_bool(1)", True),
    ("m.find_bool(0)", False),
    ("m.find_bool(-1)", None),
    ("m.find_float(0)", 0.0),
    ("m.find_float(-1)", None),
    ("m.find_str(12)", "12"),
    ("m.find_str(-1)", None),
    ("m.opt_opt(-1)", None),
    ("m.opt_opt(3)", 3),
    # Lists
    ("m.sum([1, 2, 3])", 6),
    ("m.sum([])", 0),
    ("m.sum([2**40, -1])", 2**40 - 1),
    ("m.range(4)", [0, 1, 2, 3]),
    ("m.range(0)", []),
    ("m.bools([True, False, True])", [False, True, False]),
    ("m.floats([1.0, 2.5])", [2.0, 5.0]),
    ("m.names(['a', '', 'bc'])", ["A", "", "BC"]),
    ("m.zip([1, 2], ['a', 'b'])", [(1, "a"), (2, "b")]),
    ("m.nested(3)", [[], [0], [0, 1]]),
    ("m.deep([[[1, 2], []], [[3]], []])", 6),
    ("m.opt_list(2)", [0, 1]),
    ("m.opt_list(0)", []),
    ("m.opt_list(-1)", None),
    ("m.list_opt()", [1, None, 0]),
    ("m.tuple_list_in([('a', 1), ('bc', 2)])", 6),
    ("m.tuple_list_in([])", 0),
    ("m.units([None, None])", [None, None, None]),
    # Tuples, including zero, false and negative elements
    ("m.swap((1, 'a'))", ("a", 1)),
    ("m.swap((0, ''))", ("", 0)),
    ("m.swap((-1, 'a'))", ("a", -1)),
    ("m.tup3((0, False, 0.0))", (0.0, False, 0)),
    ("m.tup3((-5, True, -1.5))", (-1.5, True, -5)),
    ("m.nest_tuple((1, ('ab', True)))", ((True, "ab"), 1)),
    ("m.tuple_with_list(3)", (3, ["0", "1", "2"])),
    ("m.tuple_with_list(0)", (0, [])),
    ("m.tuple_with_opt(3)", (3, "3")),
    ("m.tuple_with_opt(-1)", (-1, None)),
    (
        "m.complex([('a', [1, 2]), None, ('', [])])",
        [("", []), None, ("a", [1, 2])],
    ),
    # Large values survive the OCaml garbage collector running mid-conversion
    ("len(m.names([str(i) * 20 for i in range(100000)]))", 100000),
    ("m.sum(m.range(200000))", 199999 * 200000 // 2),
    ("m.complex([('k' * 50, list(range(50)))] * 20000)[-1]", ("k" * 50, list(range(50)))),
]

# (expression, text expected in the error). The call must fail before reaching OCaml.
REJECTED = [
    ("m.add(2**62, 0)", "does not fit in an OCaml int"),
    ("m.add(1.5, 0)", "expected int"),
    ("m.sum([1, 'a'])", "expected int"),
    ("m.echo(b'bytes')", "expected str"),
    ("m.swap((1,))", "expected a tuple of 2 elements"),
    ("m.bools([1, 0])", "expected bool"),
]


def _have_toolchain() -> bool:
    if sys.platform == "win32" or not shutil.which("dune") or not shutil.which("ocamlfind"):
        return False
    probe = subprocess.run(
        ["ocamlfind", "query", "ctypes", "ctypes.foreign"], capture_output=True, text=True
    )
    return probe.returncode == 0


pytestmark = pytest.mark.skipif(not _have_toolchain(), reason="OCaml toolchain not installed")


@pytest.fixture(scope="module")
def bindings(tmp_path_factory) -> Path:
    """Generate and build the bindings once; return the directory holding them."""
    root = tmp_path_factory.mktemp("marshal")
    (root / "shapes.mli").write_text(MLI, encoding="utf-8")
    out = root / "generated"
    generate_bindings(
        source_file=str(root / "shapes.mli"),
        output_dir=str(out),
        module_name="shapes",
        target_langs=["python"],
        dry_run=False,
        force=True,
        verbose=False,
    )
    (out / "shapes.mli").write_text(MLI, encoding="utf-8")
    (out / "shapes.ml").write_text(ML, encoding="utf-8")
    build = subprocess.run(["dune", "build"], cwd=out, capture_output=True, text=True)
    assert build.returncode == 0, build.stderr
    return out


def _evaluate(bindings: Path, body: str) -> subprocess.CompletedProcess:
    """Run Python code against the built module in a fresh interpreter."""
    code = "import shapes_py as m\n" + textwrap.dedent(body)
    return subprocess.run(
        [sys.executable, "-c", code], cwd=bindings, capture_output=True, text=True, timeout=300
    )


def test_stubs_compile_without_warnings(bindings):
    """The generated C is clean under -Wall -Wextra."""
    where = subprocess.run(["ocamlfind", "ocamlc", "-where"], capture_output=True, text=True)
    compiler = shutil.which("cc") or shutil.which("gcc")
    assert compiler, "no C compiler found"
    result = subprocess.run(
        [compiler, "-fsyntax-only", "-Wall", "-Wextra", "-Werror"]
        + ["-I", where.stdout.strip(), "shapes_stubs.c"],
        cwd=bindings,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(("expression", "expected"), CASES, ids=[c[0][:60] for c in CASES])
def test_values_round_trip(bindings, expression, expected):
    result = _evaluate(bindings, f"print(repr({expression}))")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == repr(expected)


@pytest.mark.parametrize(("expression", "message"), REJECTED, ids=[c[0] for c in REJECTED])
def test_bad_arguments_are_rejected(bindings, expression, message):
    result = _evaluate(
        bindings,
        f"""
        try:
            {expression}
        except m.ShapesError as error:
            print(error)
        else:
            print("no error")
        """,
    )
    assert result.returncode == 0, result.stderr
    assert message in result.stdout


def test_returned_values_are_freed(bindings):
    """Repeated calls that return strings, lists and tuples do not grow the process."""
    result = _evaluate(
        bindings,
        """
        import resource

        def rss():
            return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

        def work(rounds):
            for _ in range(rounds):
                m.echo("x" * 10000)
                m.names(["abc"] * 500)
                m.tuple_with_list(200)
                m.complex([("key", [1, 2, 3])] * 200)
                m.find_str(5)

        work(200)
        before = rss()
        work(3000)
        after = rss()
        unit = 1 if sys.platform == "darwin" else 1024
        print((after - before) * unit)
        """.replace("import resource", "import resource, sys"),
    )
    assert result.returncode == 0, result.stderr
    grown = int(result.stdout.strip())
    # Without frees this workload leaks several hundred megabytes.
    assert grown < 20 * 1024 * 1024, f"memory grew by {grown} bytes"
