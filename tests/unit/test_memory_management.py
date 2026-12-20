"""
Tests for memory management in the generated code.

Every value returned across the C boundary is allocated with malloc by the C
stub and released by the Python wrapper with the free function that matches
the return type. Values passed in are owned by Python for the whole call.
"""

import pytest

from polyglot_ffi.generators.c_stubs_gen import CStubGenerator
from polyglot_ffi.generators.python_gen import PythonGenerator
from polyglot_ffi.ir.types import (
    BOOL,
    FLOAT,
    INT,
    STRING,
    UNIT,
    IRFunction,
    IRModule,
    IRParameter,
    IRType,
    TypeKind,
    ir_list,
    ir_option,
    ir_tuple,
)


def module_returning(return_type: IRType, name: str = "f") -> IRModule:
    func = IRFunction(name=name, params=[IRParameter("input", UNIT)], return_type=return_type)
    return IRModule(name="test", functions=[func], type_definitions=[])


def module_taking(param_type: IRType, name: str = "f") -> IRModule:
    func = IRFunction(name=name, params=[IRParameter("input", param_type)], return_type=INT)
    return IRModule(name="test", functions=[func], type_definitions=[])


RETURN_TYPES = [
    (STRING, "string"),
    (ir_option(INT), "opt_int"),
    (ir_option(STRING), "opt_string"),
    (ir_list(INT), "list_int"),
    (ir_list(STRING), "list_string"),
    (ir_tuple(INT, STRING), "tup2_int_string"),
    (ir_list(ir_tuple(STRING, FLOAT)), "list_tup2_string_float"),
    (ir_option(ir_list(ir_list(BOOL))), "opt_list_list_bool"),
]


class TestCStubMemoryCleanup:
    """The C stubs export one free function per distinct return type."""

    @pytest.mark.parametrize(("return_type", "mangled"), RETURN_TYPES)
    def test_free_function_is_declared_and_defined(self, return_type, mangled):
        gen = CStubGenerator()
        module = module_returning(return_type)

        assert f"void polyglot_free_{mangled}(void* ptr);" in gen.generate_header(module, "test")
        stubs = gen.generate_stubs(module, "test")
        assert f"void polyglot_free_{mangled}(void* ptr) {{" in stubs
        assert f"static void pg_free_{mangled}(polyglot_slot s) {{" in stubs

    @pytest.mark.parametrize("return_type", [INT, FLOAT, BOOL, UNIT])
    def test_scalar_returns_allocate_nothing(self, return_type):
        gen = CStubGenerator()
        module = module_returning(return_type)

        stubs = gen.generate_stubs(module, "test")
        assert "malloc" not in stubs
        assert "polyglot_free_" not in stubs
        assert "polyglot_free_" not in gen.generate_header(module, "test")

    def test_handles_are_not_freed(self):
        gen = CStubGenerator()
        module = module_returning(IRType(kind=TypeKind.CUSTOM, name="user"))

        assert "polyglot_free_" not in gen.generate_stubs(module, "test")

    def test_one_free_function_per_distinct_type(self):
        gen = CStubGenerator()
        functions = [
            IRFunction(name=name, params=[IRParameter("input", INT)], return_type=ir_list(INT))
            for name in ("a", "b", "c")
        ]
        module = IRModule(name="test", functions=functions, type_definitions=[])

        stubs = gen.generate_stubs(module, "test")
        assert stubs.count("void polyglot_free_list_int(void* ptr) {") == 1
        assert stubs.count("static polyglot_slot pg_out_list_int(value v) {") == 1

    def test_free_releases_nested_allocations(self):
        """Freeing a list of strings frees every string, then the list."""
        gen = CStubGenerator()
        stubs = gen.generate_stubs(module_returning(ir_list(STRING)), "test")

        free_list = stubs[stubs.index("static void pg_free_list_string") :]
        free_list = free_list[: free_list.index("}\n\n") + 1]
        assert "pg_free_string(list->items[i]);" in free_list
        assert "free(s.p);" in free_list

    def test_free_of_tuple_only_frees_owning_elements(self):
        gen = CStubGenerator()
        stubs = gen.generate_stubs(module_returning(ir_tuple(INT, STRING, FLOAT)), "test")

        free_tuple = stubs[stubs.index("static void pg_free_tup3_int_string_float") :]
        free_tuple = free_tuple[: free_tuple.index("}\n\n") + 1]
        assert "pg_free_string(items[1]);" in free_tuple
        assert "items[0]" not in free_tuple
        assert "items[2]" not in free_tuple

    def test_strings_are_copied_with_their_length(self):
        """Strings are copied by length, so embedded NUL bytes survive."""
        gen = CStubGenerator()
        stubs = gen.generate_stubs(module_returning(STRING), "test")

        assert "caml_string_length(v)" in stubs
        assert "memcpy(str->data, String_val(v), len);" in stubs
        assert "strdup" not in stubs


class TestPythonGeneratorMemoryCleanup:
    """The Python wrapper frees every returned pointer, even if decoding fails."""

    @pytest.mark.parametrize(("return_type", "mangled"), RETURN_TYPES)
    def test_result_is_freed_in_finally(self, return_type, mangled):
        wrapper = PythonGenerator().generate(module_returning(return_type), "test")

        assert f"_lib.polyglot_free_{mangled}.argtypes = [ctypes.c_void_p]" in wrapper
        body = wrapper[wrapper.index("def f(") :]
        assert "        finally:\n" in body
        assert f"            _lib.polyglot_free_{mangled}(result)" in body
        compile(wrapper, "test_py.py", "exec")

    @pytest.mark.parametrize("return_type", [INT, FLOAT, BOOL, UNIT])
    def test_scalar_results_are_not_freed(self, return_type):
        wrapper = PythonGenerator().generate(module_returning(return_type), "test")

        assert "polyglot_free_" not in wrapper

    def test_argument_buffers_are_kept_alive_for_the_call(self):
        wrapper = PythonGenerator().generate(module_taking(ir_list(STRING)), "test")

        body = wrapper[wrapper.index("def f(") :]
        assert body.index("keep: list = []") < body.index("_lib.ml_f(")
        assert '_to_ptr(("list", ("string",)), input, keep)' in body

    def test_scalar_arguments_need_no_buffers(self):
        wrapper = PythonGenerator().generate(module_taking(INT), "test")

        assert "keep: list = []" not in wrapper[wrapper.index("def f(") :]


class TestGcSafety:
    """Conversions that allocate on the OCaml heap keep their values rooted."""

    def test_list_conversion_roots_its_locals(self):
        stubs = CStubGenerator().generate_stubs(module_taking(ir_list(STRING)), "test")

        helper = stubs[stubs.index("static value pg_in_list_string") :]
        helper = helper[: helper.index("}\n\n") + 1]
        assert "CAMLparam0();" in helper
        assert "CAMLlocal3(result, cell, item);" in helper
        # Locals are declared once, before the loop
        assert helper.index("CAMLlocal3") < helper.index("for (")
        # The element is stored in a rooted local before the cell is allocated
        assert helper.index("item = pg_in_string(") < helper.index("cell = caml_alloc(2, 0);")
        assert "CAMLreturn(result);" in helper

    def test_two_list_parameters_compile_to_distinct_code(self):
        """Each list type has one helper, so nothing is declared twice in a stub."""
        func = IRFunction(
            name="zip",
            params=[IRParameter("input", ir_list(INT)), IRParameter("arg1", ir_list(INT))],
            return_type=INT,
        )
        module = IRModule(name="test", functions=[func], type_definitions=[])

        stubs = CStubGenerator().generate_stubs(module, "test")
        assert stubs.count("static value pg_in_list_int(polyglot_slot s) {") == 1
        wrapper = stubs[stubs.index("ml_zip(") :]
        assert wrapper.count("CAMLlocal") == 2  # ml_result and ml_args

    def test_arguments_are_rooted_in_one_array(self):
        func = IRFunction(
            name="add5",
            params=[IRParameter(f"a{i}", INT) for i in range(5)],
            return_type=INT,
        )
        module = IRModule(name="test", functions=[func], type_definitions=[])

        stubs = CStubGenerator().generate_stubs(module, "test")
        assert "CAMLlocalN(ml_args, 5);" in stubs
        assert 'caml_callbackN(*caml_named_value("add5"), 5, ml_args)' in stubs
        assert "caml_callback5" not in stubs

    def test_unit_arguments_are_passed_in_position(self):
        func = IRFunction(
            name="mid",
            params=[IRParameter("input", INT), IRParameter("arg1", UNIT)],
            return_type=INT,
        )
        module = IRModule(name="test", functions=[func], type_definitions=[])

        stubs = CStubGenerator().generate_stubs(module, "test")
        assert "int64_t ml_mid(int64_t input)" in stubs
        assert "ml_args[1] = Val_unit;" in stubs
        assert 'caml_callbackN(*caml_named_value("mid"), 2, ml_args)' in stubs


class TestOptionTypeEdgeCases:
    """None is a NULL pointer, so Some 0 and Some false are never mistaken for it."""

    @pytest.mark.parametrize("inner", [INT, BOOL, FLOAT])
    def test_some_of_a_falsy_value_is_boxed(self, inner):
        stubs = CStubGenerator().generate_stubs(module_returning(ir_option(inner)), "test")

        helper = stubs[stubs.index("static polyglot_slot pg_out_opt_") :]
        helper = helper[: helper.index("}\n\n") + 1]
        assert "if (Is_long(v)) {" in helper
        assert "return (polyglot_slot){.p = NULL};" in helper
        assert "polyglot_slot* box = pg_malloc(sizeof(polyglot_slot));" in helper

    def test_python_tests_the_pointer_not_the_value(self):
        wrapper = PythonGenerator().generate(module_returning(ir_option(INT)), "test")

        runtime = wrapper[wrapper.index("def _from_ptr") :]
        option_branch = runtime[runtime.index('if kind == "option":') :]
        assert option_branch.index("if not address:") < option_branch.index("_from_slot(desc[1]")
