"""
Unit tests for code generators.
"""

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
        """Test generating dune file with OCaml libraries."""
        gen = DuneGenerator()
        result = gen.generate_dune("example", ["str", "unix"])

        assert "(library" in result
        assert "(libraries ctypes str unix)" in result
        assert "-lcamlstr" in result
        assert "-lunix" in result

    def test_generate_dune_with_unknown_library(self):
        """Test generating dune file with unknown library (no linker flags)."""
        gen = DuneGenerator()
        result = gen.generate_dune("example", ["custom_lib"])

        assert "(libraries ctypes custom_lib)" in result
        # Unknown library won't have linker flags
        assert "-lcamlcustom_lib" not in result

    def test_format_packages_empty(self):
        """Test formatting packages with no libraries."""
        gen = DuneGenerator()
        result = gen._format_packages(None)
        assert result == ""

        result = gen._format_packages([])
        assert result == ""

    def test_format_packages_with_libraries(self):
        """Test formatting packages with libraries."""
        gen = DuneGenerator()
        result = gen._format_packages(["str", "unix"])
        assert result == ",str,unix"

    def test_get_library_link_flags_empty(self):
        """Test getting linker flags with no libraries."""
        gen = DuneGenerator()
        result = gen._get_library_link_flags(None)
        assert result == ""

    def test_get_library_link_flags_with_known_libs(self):
        """Test getting linker flags for known libraries."""
        gen = DuneGenerator()
        result = gen._get_library_link_flags(["str"])
        assert "-lcamlstr" in result

    def test_generate_dune_project(self):
        """Test generating dune-project file."""
        gen = DuneGenerator()
        result = gen.generate_dune_project("test_project")

        assert "(lang dune" in result
        assert "test_project" in result or "bindings" in result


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
