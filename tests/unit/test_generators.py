"""
Unit tests for code generators.
"""

import sys
from pathlib import Path

import pytest

from polyglot_ffi.generators.c_stubs_gen import CStubGenerator
from polyglot_ffi.generators.ctypes_gen import CtypesGenerator
from polyglot_ffi.generators.dune_gen import DuneGenerator
from polyglot_ffi.generators.python_gen import PythonGenerator
from polyglot_ffi.ir.types import (
    INT,
    STRING,
    IRFunction,
    IRModule,
    IRParameter,
    IRType,
    TypeKind,
)


@pytest.fixture
def simple_module():
    """Create a simple IR module for testing."""
    func = IRFunction(
        name="greet",
        params=[IRParameter(name="name", type=STRING)],
        return_type=STRING,
        doc="Greet someone",
    )

    return IRModule(name="example", functions=[func], type_definitions=[])


@pytest.fixture
def multi_param_module():
    """Create an IR module with multi-parameter function."""
    func = IRFunction(
        name="add",
        params=[IRParameter(name="x", type=INT), IRParameter(name="y", type=INT)],
        return_type=INT,
    )

    return IRModule(name="math", functions=[func], type_definitions=[])


class TestCtypesGenerator:
    """Test OCaml ctypes generator."""

    def test_generate_type_description(self, simple_module):
        """Test generating type_description.ml."""
        gen = CtypesGenerator()
        result = gen.generate_type_description(simple_module)

        assert "module Types" in result
        assert "Ctypes.TYPE" in result

    def test_generate_function_description(self, simple_module):
        """Test generating function_description.ml."""
        gen = CtypesGenerator()
        result = gen.generate_function_description(simple_module)

        assert "open Ctypes" in result
        assert "module Functions" in result
        assert "let greet =" in result
        assert 'F.foreign "ml_greet"' in result
        assert "((ptr void) @-> returning (ptr void))" in result

    def test_multi_parameter_function(self, multi_param_module):
        """Test generating function with multiple parameters."""
        gen = CtypesGenerator()
        result = gen.generate_function_description(multi_param_module)

        assert "let add =" in result
        assert "(int64_t @-> int64_t @-> returning int64_t)" in result

    def test_option_type_mapping(self):
        """Test option type mapping in ctypes."""
        from polyglot_ffi.ir.types import ir_option, ir_primitive

        gen = CtypesGenerator()

        # Every option is a nullable pointer to one slot
        string_option = ir_option(ir_primitive("string"))
        assert gen._get_ctype(string_option) == "(ptr void)"

        int_option = ir_option(ir_primitive("int"))
        assert gen._get_ctype(int_option) == "(ptr void)"

    def test_list_type_mapping(self):
        """Test list type mapping in ctypes."""
        from polyglot_ffi.ir.types import ir_list, ir_primitive

        gen = CtypesGenerator()

        int_list = ir_list(ir_primitive("int"))
        assert gen._get_ctype(int_list) == "(ptr void)"

    def test_list_parameter_is_one_pointer(self):
        """A list is passed as one pointer; the length travels inside it."""
        from polyglot_ffi.ir.types import ir_list, ir_primitive

        gen = CtypesGenerator()

        # Create module with list parameter
        func = IRFunction(
            name="process_list",
            params=[IRParameter(name="items", type=ir_list(ir_primitive("int")))],
            return_type=INT,
        )
        module = IRModule(name="test", functions=[func], type_definitions=[])

        result = gen.generate_function_description(module)
        assert "((ptr void) @-> returning int64_t)" in result

    def test_tuple_type_mapping(self):
        """Test tuple type mapping in ctypes."""
        from polyglot_ffi.ir.types import ir_primitive, ir_tuple

        gen = CtypesGenerator()

        pair = ir_tuple(ir_primitive("int"), ir_primitive("string"))
        assert gen._get_ctype(pair) == "(ptr void)"

    def test_custom_type_mapping(self):
        """Test custom type mapping in ctypes."""
        from polyglot_ffi.ir.types import IRType, TypeKind

        gen = CtypesGenerator()

        custom = IRType(kind=TypeKind.CUSTOM, name="MyType")
        assert gen._get_ctype(custom) == "(ptr void)"

    def test_option_without_params(self):
        """Test option type without parameters."""
        from polyglot_ffi.ir.types import IRType, TypeKind

        gen = CtypesGenerator()

        # An option without an element type cannot be marshaled
        empty_option = IRType(kind=TypeKind.OPTION, name="option", params=None)
        with pytest.raises(ValueError, match="without an element type"):
            gen._get_ctype(empty_option)

    def test_unsupported_type_raises_error(self):
        """Test that unsupported type kinds raise ValueError."""
        from unittest.mock import Mock

        gen = CtypesGenerator()

        # Create a mock IRType with unsupported kind
        mock_type = Mock()
        mock_type.is_primitive.return_value = False
        mock_type.kind = Mock()
        mock_type.kind.name = "UNSUPPORTED"
        mock_type.name = "unknown"

        with pytest.raises(ValueError) as exc_info:
            gen._get_ctype(mock_type)
        assert "Unsupported type for Ctypes generation" in str(exc_info.value)


class TestCStubGenerator:
    """Test C stub generator."""

    def test_generate_stubs(self, simple_module):
        """Test generating C stubs."""
        gen = CStubGenerator()
        result = gen.generate_stubs(simple_module, "example")

        assert "#include <caml/mlvalues.h>" in result
        assert "#include <caml/callback.h>" in result
        assert "void* ml_greet(void* name)" in result
        assert "CAMLparam0()" in result
        assert "caml_alloc_initialized_string" in result
        assert 'closure = caml_named_value("greet");' in result
        assert "ml_result = caml_callbackN_exn(*closure, 1, ml_args);" in result
        assert "String_val" in result
        assert "void polyglot_free_string(void* ptr)" in result

    def test_generate_header(self, simple_module):
        """Test generating C header."""
        gen = CStubGenerator()
        result = gen.generate_header(simple_module, "example")

        assert "#ifndef EXAMPLE_STUBS_H" in result
        assert "#define EXAMPLE_STUBS_H" in result
        assert "void* ml_greet(void* name);" in result
        assert "void polyglot_free_string(void* ptr);" in result
        assert "polyglot_slot" in result

    def test_multi_parameter_stubs(self, multi_param_module):
        """Test generating stubs for multi-parameter function."""
        gen = CStubGenerator()
        result = gen.generate_stubs(multi_param_module, "math")

        assert "int64_t ml_add(int64_t x, int64_t y)" in result
        assert "Val_long(x)" in result
        assert "Val_long(y)" in result
        assert "Long_val(ml_result)" in result
        assert "ml_result = caml_callbackN_exn(*closure, 2, ml_args);" in result


class TestPythonGenerator:
    """Test Python wrapper generator."""

    def test_generate_wrapper(self, simple_module):
        """Test generating Python wrapper."""
        gen = PythonGenerator()
        result = gen.generate(simple_module, "example")

        assert "import ctypes" in result
        assert "class ExampleError(Exception):" in result
        assert "_lib.ml_greet.argtypes" in result
        assert "_lib.ml_greet.restype" in result
        assert "def greet(name: str) -> str:" in result
        assert '_to_ptr(("string",), name, keep)' in result
        assert '_from_ptr(("string",), result)' in result
        assert "_lib.polyglot_free_string(result)" in result
        compile(result, "example_py.py", "exec")

    def test_multi_parameter_wrapper(self, multi_param_module):
        """Test generating wrapper for multi-parameter function."""
        gen = PythonGenerator()
        result = gen.generate(multi_param_module, "math")

        assert "def add(x: int, y: int) -> int:" in result
        assert "ctypes.c_int" in result


class TestDuneGenerator:
    """Test Dune configuration generator."""

    def test_generate_dune(self):
        """Test generating dune file."""
        gen = DuneGenerator()
        result = gen.generate_dune("example")

        assert "(library" in result
        assert "(name example_bindings)" in result
        assert "(libraries ctypes)" in result
        # ctypes.foreign is used via -package in ocamlfind, not in library list
        assert "(ctypes" in result
        assert "example_stubs.h" in result
        assert "(preamble" in result

    def test_generate_dune_with_libraries(self):
        """The user's libraries are passed to ocamlfind, which knows their link flags."""
        gen = DuneGenerator()
        result = gen.generate_dune("example", ["str", "unix", "zarith"])

        assert "(library" in result
        assert "(libraries ctypes str unix zarith)" in result
        assert result.count("-package threads.posix,str,unix,zarith") == 2
        assert "-linkpkg" in result
        # No hardcoded C libraries or compiler
        assert "-lcamlstr" not in result
        assert "-lunix" not in result
        assert "gcc" not in result

    def test_generate_dune_does_not_repeat_libraries(self):
        gen = DuneGenerator()
        result = gen.generate_dune("example", ["threads.posix", "str", "str", "ctypes"])

        assert "-package threads.posix,str,ctypes " in result
        assert "(libraries ctypes threads.posix str)" in result

    def test_generate_dune_builds_one_library_for_every_platform(self):
        """One rule, named with the platform's extension, instead of one per system."""
        result = DuneGenerator().generate_dune("example")

        assert "(targets libexample%{ext_dll})" in result
        # A shared library needs the position-independent runtime (Linux)
        assert "-output-obj -runtime-variant _pic\n    -o libexample%{ext_dll}" in result
        # The ctypes stanza compiles C that includes the header (sandboxed on Linux)
        assert "(deps example_stubs.h)" in result
        assert "enabled_if" not in result
        assert "(deps example.ml example.mli example_stubs.c example_stubs.h)" in result
        assert "-package threads.posix " in result

    def test_generate_dune_reads_sources_from_their_directory(self):
        gen = DuneGenerator()

        result = gen.generate_dune("example", source_dir="../src")
        assert "(copy_files# ../src/example.ml)" in result
        assert "(copy_files# ../src/example.mli)" in result

        for same_directory in (None, "", "."):
            assert "copy_files" not in gen.generate_dune("example", source_dir=same_directory)

    def test_generate_dune_project(self):
        """Test generating dune-project file."""
        gen = DuneGenerator()
        result = gen.generate_dune_project("test_project")

        assert "(lang dune" in result
        assert "test_project" in result or "bindings" in result


class TestLibraryLoading:
    """How the generated wrapper finds and loads the shared library."""

    def load(self, tmp_path, monkeypatch, platform, existing=(), fail=False):
        """Execute a wrapper in a directory holding the named files; return what it loaded."""
        import ctypes
        from unittest.mock import MagicMock

        from polyglot_ffi.parsers.ocaml import parse_mli_string

        wrapper = PythonGenerator().generate(parse_mli_string("val f : int -> int"), "demo")
        for name in existing:
            (tmp_path / name).write_text("")
        loaded = []

        def fake_cdll(path):
            loaded.append(Path(path).name)
            if fail:
                raise OSError("image not found")
            library = MagicMock()
            library.polyglot_take_error.return_value = None  # the OCaml code started
            return library

        monkeypatch.setattr(sys, "platform", platform)
        monkeypatch.setattr(ctypes, "CDLL", fake_cdll)
        namespace = {"__file__": str(tmp_path / "demo_py.py"), "__name__": "demo_py"}
        exec(compile(wrapper, "demo_py.py", "exec"), namespace)
        return loaded

    @pytest.mark.parametrize(
        ("platform", "existing", "expected"),
        [
            ("linux", ["libdemo.so"], "libdemo.so"),
            ("darwin", ["libdemo.so"], "libdemo.so"),
            # A library built from an older dune file
            ("darwin", ["libdemo.dylib"], "libdemo.dylib"),
            ("darwin", ["libdemo.so", "libdemo.dylib"], "libdemo.so"),
            ("win32", ["libdemo.dll"], "libdemo.dll"),
        ],
    )
    def test_loads_the_library_of_the_platform(
        self, tmp_path, monkeypatch, platform, existing, expected
    ):
        assert self.load(tmp_path, monkeypatch, platform, existing) == [expected]

    def test_missing_library_says_how_to_build_it(self, tmp_path, monkeypatch):
        with pytest.raises(ImportError) as error:
            self.load(tmp_path, monkeypatch, "linux", fail=True)

        assert str(error.value) == (
            "demo_py cannot load the OCaml library libdemo.so, which has not been built. "
            f"Build it by running `dune build` in {tmp_path.resolve()}."
        )

    def test_library_that_does_not_load_reports_the_reason(self, tmp_path, monkeypatch):
        with pytest.raises(ImportError) as error:
            self.load(tmp_path, monkeypatch, "linux", ["libdemo.so"], fail=True)

        assert "cannot load the OCaml library libdemo.so: image not found." in str(error.value)


class TestMarshalChecks:
    """Types that cannot be marshaled are rejected when bindings are generated."""

    @pytest.mark.parametrize(
        ("signature", "reason"),
        [
            ("val id : 'a -> 'a", "type variable 'a"),
            ("val first : 'a list -> int", "type variable 'a"),
            ("val pair : int -> int * 'b option", "type variable 'b"),
        ],
    )
    def test_unsupported_types_name_the_function(self, signature, reason):
        from polyglot_ffi.generators import marshal
        from polyglot_ffi.parsers.ocaml import parse_mli_string
        from polyglot_ffi.utils.errors import GenerationError

        module = parse_mli_string(signature)
        name = module.functions[0].name

        with pytest.raises(GenerationError) as error:
            marshal.check_module(module)
        assert f"'{name}'" in error.value.message
        assert reason in error.value.message
        for generate in (
            lambda: CStubGenerator().generate_stubs(module, "m"),
            lambda: CStubGenerator().generate_header(module, "m"),
            lambda: PythonGenerator().generate(module, "m"),
            lambda: CtypesGenerator().generate_function_description(module),
        ):
            with pytest.raises(GenerationError):
                generate()

    @pytest.mark.parametrize(
        "signature",
        [
            "val f : int list option -> int option list",
            "val f : (string * int) list -> int list list list",
            "val f : (int * (string * bool)) -> ((bool * string) * int) option",
            "val f : unit -> (string * float list) option list",
            "val f : user -> status list",
        ],
    )
    def test_nested_containers_are_supported(self, signature):
        from polyglot_ffi.parsers.ocaml import parse_mli_string

        module = parse_mli_string("type user = { id : int }\ntype status = A | B\n" + signature)

        stubs = CStubGenerator().generate_stubs(module, "m")
        wrapper = PythonGenerator().generate(module, "m")
        # Nothing is passed through as an unconverted OCaml value
        assert "(value)input" not in stubs
        assert "caml_callbackN_exn" in stubs
        assert "def f(" in wrapper

    def test_mangled_names_are_unique_per_structure(self):
        from polyglot_ffi.generators import marshal
        from polyglot_ffi.ir.types import ir_list, ir_option, ir_tuple

        types = [
            ir_list(ir_tuple(INT, STRING)),
            ir_tuple(ir_list(INT), STRING),
            ir_tuple(INT, ir_list(STRING)),
            ir_option(ir_list(INT)),
            ir_list(ir_option(INT)),
            ir_tuple(INT, ir_tuple(INT, INT)),
            ir_tuple(ir_tuple(INT, INT), INT),
            ir_tuple(INT, INT, INT),
        ]
        assert len({marshal.mangle(t) for t in types}) == len(types)

    def test_malformed_types_are_rejected(self):
        from polyglot_ffi.generators import marshal
        from polyglot_ffi.ir.types import IRType, TypeKind
        from polyglot_ffi.utils.errors import GenerationError

        one_tuple = IRType(kind=TypeKind.TUPLE, name="tuple", params=[INT])
        assert marshal.unsupported_reason(one_tuple) == "a tuple with fewer than two elements"

        function_type = IRType(kind=TypeKind.FUNCTION, name="function")
        assert "function types" in (marshal.unsupported_reason(function_type) or "")
        with pytest.raises(GenerationError, match="Cannot marshal type"):
            marshal.mangle(function_type)
        with pytest.raises(GenerationError, match="Cannot marshal type"):
            marshal.descriptor(function_type)
        with pytest.raises(ValueError, match="Unsupported type for C generation"):
            CStubGenerator()._get_c_type(function_type)
        with pytest.raises(ValueError, match="Unsupported type for ctypes"):
            PythonGenerator()._get_ctypes(function_type)

    def test_units_and_handles_inside_containers(self):
        """Unit and named types are converted inline when nested in a container."""
        from polyglot_ffi.parsers.ocaml import parse_mli_string

        module = parse_mli_string(
            "type user = { id : int }\n"
            "val f : unit list -> unit list\n"
            "val g : user list -> user option\n"
            "val h : bool list -> float list\n"
            "val k : float list -> int\n"
        )

        stubs = CStubGenerator().generate_stubs(module, "m")
        assert "item = Val_unit;" in stubs
        assert "item = Val_bool(list->items[i].i != 0);" in stubs
        assert "item = caml_copy_double(list->items[i].d);" in stubs
        assert "(polyglot_slot){.d = Double_val(Field(cell, 0))}" in stubs
        assert "(polyglot_slot){.i = 0}" in stubs
        assert "item = *(value*)list->items[i].p;" in stubs
        assert "*box = (polyglot_slot){.p = pg_handle_new(Field(v, 0))};" in stubs

        wrapper = PythonGenerator().generate(module, "m")
        assert '_to_ptr(("list", ("handle", User)), input, keep)' in wrapper
        assert '_from_result(("option", ("handle", User)), result)' in wrapper


class TestBuiltinTypes:
    """int32, int64, nativeint, char and bytes."""

    def module(self):
        from polyglot_ffi.parsers.ocaml import parse_mli_string

        return parse_mli_string(
            "val wide : int64 -> int64\n"
            "val narrow : int32 -> int32\n"
            "val native : nativeint -> nativeint\n"
            "val next : char -> char\n"
            "val rev : bytes -> bytes\n"
            "val all : (int32 * int64 * nativeint * char * bytes) list -> bytes option\n"
        )

    def test_c_signatures(self):
        header = CStubGenerator().generate_header(self.module(), "m")

        assert "int64_t ml_wide(int64_t input);" in header
        assert "int32_t ml_narrow(int32_t input);" in header
        assert "int64_t ml_native(int64_t input);" in header
        assert "int ml_next(int input);" in header
        assert "void* ml_rev(void* input);" in header
        assert "void polyglot_free_bytes(void* ptr);" in header
        assert "void polyglot_free_opt_bytes(void* ptr);" in header

    def test_c_conversions(self):
        stubs = CStubGenerator().generate_stubs(self.module(), "m")

        # Boxed integers are allocated going in and unboxed coming out
        assert "ml_args[0] = caml_copy_int64(input);" in stubs
        assert "int64_t result = Int64_val(ml_result);" in stubs
        assert "ml_args[0] = caml_copy_int32((int32_t)input);" in stubs
        assert "int32_t result = Int32_val(ml_result);" in stubs
        assert "ml_args[0] = caml_copy_nativeint((intnat)input);" in stubs
        assert "int64_t result = (int64_t)Nativeint_val(ml_result);" in stubs
        assert "ml_args[0] = Val_int(input & 0xFF);" in stubs
        assert "int result = Int_val(ml_result);" in stubs
        # Bytes use the same length-prefixed buffer as strings
        assert "static value pg_in_bytes(polyglot_slot s) {" in stubs
        assert "static polyglot_slot pg_out_bytes(value v) {" in stubs
        # Inside a container each value is allocated into a rooted local first
        assert "item = caml_copy_int32((int32_t)items[0].i);" in stubs
        assert "item = caml_copy_int64(items[1].i);" in stubs
        assert "item = Val_int(items[3].i & 0xFF);" in stubs

    def test_python_wrapper(self):
        wrapper = PythonGenerator().generate(self.module(), "m")

        assert "def wide(input: int) -> int:" in wrapper
        assert "def next(input: str) -> str:" in wrapper
        assert "def rev(input: bytes) -> bytes:" in wrapper
        assert '_check_int(input, "int64")' in wrapper
        assert '_check_int(input, "int32")' in wrapper
        assert '_check_int(input, "nativeint")' in wrapper
        assert "_char_code(input)" in wrapper
        assert "return _chr(result)" in wrapper
        assert "_lib.ml_narrow.argtypes = [ctypes.c_int32]" in wrapper
        assert "_lib.ml_narrow.restype = ctypes.c_int32" in wrapper
        assert '_to_ptr(("bytes",), input, keep)' in wrapper
        assert "List[Tuple[int, int, int, str, bytes]]" in wrapper
        assert "Optional[bytes]" in wrapper

    def test_ocaml_ctypes_description(self):
        from polyglot_ffi.generators import CtypesGenerator

        description = CtypesGenerator().generate_function_description(self.module())
        assert "(int32_t @-> returning int32_t)" in description
        assert "((ptr void) @-> returning (ptr void))" in description

    def test_strings_keep_bytes_that_are_not_utf8(self):
        wrapper = PythonGenerator().generate(self.module(), "m")

        assert '.decode("utf-8", "surrogateescape")' in wrapper
        assert 'value.encode("utf-8", "surrogateescape")' in wrapper
        assert '.decode("utf-8")' not in wrapper


class TestNames:
    """Names that would break the generated code are changed, predictably."""

    def functions(self, *names):
        return IRModule(
            name="m",
            functions=[
                IRFunction(name=name, params=[IRParameter("input", INT)], return_type=INT)
                for name in names
            ],
        )

    @pytest.mark.parametrize(
        "name", ["lambda", "pass", "def", "is", "from", "yield", "async", "nonlocal"]
    )
    def test_python_keywords_get_a_trailing_underscore(self, name):
        wrapper = PythonGenerator().generate(self.functions(name), "m")

        assert f"def {name}_(input: int) -> int:" in wrapper
        assert f"def {name}(" not in wrapper
        # The C symbol and the name in error messages are the OCaml ones
        assert f"result = _lib.ml_{name}(_check_int(input))" in wrapper
        assert f'"{name} failed: ' in wrapper
        compile(wrapper, "m_py.py", "exec")

    @pytest.mark.parametrize(
        "name", ["sys", "ctypes", "threading", "int", "str", "bytes", "_lib", "_to_ptr", "_len"]
    )
    def test_names_the_module_uses_get_a_trailing_underscore(self, name):
        wrapper = PythonGenerator().generate(self.functions(name), "m")

        assert f"def {name}_(input: int) -> int:" in wrapper
        assert f"def {name}(input: int)" not in wrapper

    @pytest.mark.parametrize("name", ["range", "len", "list", "print", "match", "type", "_mine"])
    def test_other_names_are_kept(self, name):
        """Builtins may be reused: the runtime reaches them through private aliases."""
        wrapper = PythonGenerator().generate(self.functions(name), "m")

        assert f"def {name}(input: int) -> int:" in wrapper

    def test_renamed_function_does_not_take_another_functions_name(self):
        names = PythonGenerator.python_names(self.functions("lambda", "lambda_", "lambda__"))

        assert names == {"lambda": "lambda___", "lambda_": "lambda_", "lambda__": "lambda__"}

    def test_runtime_init_cannot_clash_with_a_function_called_init(self):
        module = self.functions("init", "free_error", "take_error")
        stubs = CStubGenerator().generate_stubs(module, "m")
        header = CStubGenerator().generate_header(module, "m")

        assert "void polyglot_init(void);" in header
        assert "int64_t ml_init(int64_t input);" in header
        assert stubs.count("ml_init(") == 1
        assert "_lib.polyglot_init()" in PythonGenerator().generate(module, "m")

    @pytest.mark.parametrize(
        ("module_name", "expected"),
        [
            ("shapes", "ShapesError"),
            ("value", "ValueError_"),
            ("type", "TypeError_"),
            ("os", "OsError"),
            ("my-lib", "My_libError"),
        ],
    )
    def test_error_class_does_not_hide_a_builtin_exception(self, module_name, expected):
        assert PythonGenerator.error_class_name(module_name) == expected

        wrapper = PythonGenerator().generate(self.functions("f"), module_name)
        assert f"class {expected}(Exception):" in wrapper
        assert f"raise {expected}(" in wrapper

    def test_types_that_would_share_a_class_name_are_rejected(self):
        from polyglot_ffi.utils.errors import GenerationError

        functions = [
            IRFunction(
                name="f",
                params=[IRParameter("input", IRType(kind=TypeKind.CUSTOM, name="_x"))],
                return_type=IRType(kind=TypeKind.CUSTOM, name="t_x"),
            )
        ]
        with pytest.raises(GenerationError, match="would both become the Python class 'T_x'"):
            PythonGenerator().generate(IRModule(name="m", functions=functions), "m")


class TestNamesFromTheParser:
    """Names that are not identifiers in C or Python."""

    def module(self):
        from polyglot_ffi.parsers.ocaml import parse_mli_string

        return parse_mli_string(
            "type t'\n"
            "val f' : x:int -> ?from:string -> t' -> (string, int) Hashtbl.t\n"
            "val g : Buffer.t -> int array\n"
        )

    def test_c_uses_the_ocaml_name_only_for_the_lookup(self):
        stubs = CStubGenerator().generate_stubs(self.module(), "m")

        assert "void* ml_f_prime(int64_t x, void* from_, void* arg2) {" in stubs
        assert 'closure = caml_named_value("f\'");' in stubs
        assert "OCaml function 'f'' is not registered" in stubs
        assert "Callback.register \\\"f'\\\" f'" in stubs

    def test_python_names_and_handle_classes(self):
        wrapper = PythonGenerator().generate(self.module(), "m")

        assert "def f_prime(x: int, from_: Optional[str], arg2: T_prime) -> Hashtbl_t:" in wrapper
        assert "def g(input: Buffer_t) -> Array:" in wrapper
        for name in ("T_prime", "Hashtbl_t", "Buffer_t", "Array"):
            assert f"class {name}(_Handle):" in wrapper
        compile(wrapper, "m_py.py", "exec")


class TestDocumentation:
    """Documentation from the .mli is written into the generated code (#69)."""

    SOURCE = (
        '(** Shapes: a "demo" module. *)\n'
        "\n"
        "(** A user.\n"
        "\n"
        "    Has a name. *)\n"
        "type user\n"
        "\n"
        "val greet : string -> string\n"
        '(** Greet someone. Ends with a quote: "hi" *)\n'
        "\n"
        '(** A backslash \\n, triple """quotes""" and a comment end */.\n'
        "\n"
        "    @param x the number *)\n"
        "val add : int -> int -> user\n"
        "\n"
        "val plain : int -> int\n"
    )

    def module(self):
        from polyglot_ffi.parsers.ocaml import parse_mli_string

        return parse_mli_string(self.SOURCE)

    def test_python_docstrings_hold_the_text_exactly(self):
        """Whatever the comment contains, Python reads back the same text."""
        import ast

        wrapper = PythonGenerator().generate(self.module(), "shapes")
        tree = ast.parse(wrapper)
        found = {
            node.name: ast.get_docstring(node)
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.ClassDef))
        }

        assert ast.get_docstring(tree) == 'Shapes: a "demo" module.'
        assert found["greet"] == 'Greet someone. Ends with a quote: "hi"'
        assert found["add"] == (
            'A backslash \\n, triple """quotes""" and a comment end */.\n\n@param x the number'
        )
        assert found["plain"] == "Call OCaml plain function"
        assert found["User"] == "A user.\n\nHas a name.\n\nHandle to an OCaml value of type user"

    def test_python_docstring_layout(self):
        wrapper = PythonGenerator().generate(self.module(), "shapes")

        assert '    """Call OCaml plain function"""\n' in wrapper
        assert (
            "class User(_Handle):\n"
            '    """A user.\n'
            "\n"
            "    Has a name.\n"
            "\n"
            "    Handle to an OCaml value of type user\n"
            '    """\n'
        ) in wrapper

    def test_module_without_documentation_has_no_docstring(self):
        import ast

        from polyglot_ffi.parsers.ocaml import parse_mli_string

        wrapper = PythonGenerator().generate(parse_mli_string("val f : int -> int\n"), "m")
        assert ast.get_docstring(ast.parse(wrapper)) is None

    def test_c_header_comments(self):
        header = CStubGenerator().generate_header(self.module(), "shapes")

        assert (
            '\n/* Greet someone. Ends with a quote: "hi" */\nvoid* ml_greet(void* input);\n'
            in header
        )
        assert (
            '\n/* A backslash \\n, triple """quotes""" and a comment end * /.\n'
            " *\n"
            " * @param x the number\n"
            " */\n"
            "void* ml_add(int64_t input, int64_t arg1);\n"
        ) in header
        # An undocumented function gets no comment, and no comment is left open
        assert "\nint64_t ml_plain(int64_t input);" in header
        assert header.count("/*") == header.count("*/")
