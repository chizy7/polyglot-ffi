"""
Tests for memory management in the generated code.

Every value returned across the C boundary is allocated with malloc by the C
stub and released by the Python wrapper with the free function that matches
the return type. Values passed in are owned by Python for the whole call.
"""

import gc
import re
import sys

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

# A release function for a converted result, as opposed to polyglot_free_error
FREE_FUNCTION = re.compile(r"polyglot_free_(?!error)")


class FakeFunction:
    """Stands in for a function of the shared library."""

    argtypes = None
    restype = None
    side_effect = None

    def __call__(self, *args):
        return self.side_effect(*args) if self.side_effect else 0


class FakeLibrary:
    def __getattr__(self, name):
        function = FakeFunction()
        setattr(self, name, function)
        return function


def load_generated(module: IRModule) -> tuple[dict, list]:
    """
    Execute the Python wrapper generated for a module, with the shared library
    replaced by a fake. Returns the module's namespace and the list that
    records every handle address passed to polyglot_release_handle.
    """
    import ctypes

    wrapper = PythonGenerator().generate(module, "test")
    namespace: dict = {"__file__": "test_py.py", "__name__": "test_py"}
    library = FakeLibrary()
    released: list = []
    library.polyglot_release_handle.side_effect = released.append

    original = ctypes.CDLL
    ctypes.CDLL = lambda path: library  # type: ignore[misc,assignment]
    try:
        exec(compile(wrapper, "test_py.py", "exec"), namespace)
    finally:
        ctypes.CDLL = original  # type: ignore[misc]
    return namespace, released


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
        assert "malloc" not in stubs[stubs.index("pg_call_f(") :]
        assert not FREE_FUNCTION.search(stubs)
        assert not FREE_FUNCTION.search(gen.generate_header(module, "test"))

    def test_handles_are_rooted_and_released_separately(self):
        """A handle is a registered GC root, released on its own, not with a free function."""
        gen = CStubGenerator()
        module = module_returning(IRType(kind=TypeKind.CUSTOM, name="user"))

        stubs = gen.generate_stubs(module, "test")
        assert not FREE_FUNCTION.search(stubs)
        assert "void* result = pg_handle_new(ml_result);" in stubs
        assert "caml_register_generational_global_root(box);" in stubs
        assert "caml_remove_generational_global_root((value*)handle);" in stubs
        assert "void polyglot_release_handle(void* handle);" in gen.generate_header(module, "test")

    def test_freeing_a_result_leaves_its_handles_alive(self):
        gen = CStubGenerator()
        user = IRType(kind=TypeKind.CUSTOM, name="user")
        stubs = gen.generate_stubs(module_returning(ir_list(user)), "test")

        free_list = stubs[stubs.index("static void pg_free_list_handle") :]
        free_list = free_list[: free_list.index("}\n\n") + 1]
        assert "release" not in free_list
        assert "free(s.p);" in free_list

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
        assert "strdup(String_val" not in stubs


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

        assert not FREE_FUNCTION.search(wrapper)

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
        wrapper = stubs[stubs.index("pg_call_zip(") :]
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
        assert "caml_callbackN_exn(*closure, 5, ml_args)" in stubs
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
        assert "caml_callbackN_exn(*closure, 2, ml_args)" in stubs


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


class TestErrorsAndThreads:
    """Failures are reported, not fatal, and the runtime lock is held for every call."""

    def test_exceptions_are_caught_and_reported(self):
        stubs = CStubGenerator().generate_stubs(module_returning(ir_list(INT)), "test")

        impl = stubs[stubs.index("static void* pg_call_f(") :]
        impl = impl[: impl.index("\n}\n")]
        assert "ml_result = caml_callbackN_exn(*closure, 1, ml_args);" in impl
        assert "if (Is_exception_result(ml_result)) {" in impl
        assert "pg_set_exception(ml_result);" in impl
        assert "caml_callbackN(" not in stubs

    def test_unregistered_function_is_reported(self):
        stubs = CStubGenerator().generate_stubs(module_returning(INT, name="lookup"), "test")

        assert 'closure = caml_named_value("lookup");' in stubs
        assert "if (closure == NULL) {" in stubs
        assert "OCaml function 'lookup' is not registered" in stubs
        assert 'Callback.register \\"lookup\\" lookup' in stubs

    @pytest.mark.parametrize("return_type", [INT, UNIT, STRING])
    def test_wrapper_holds_the_runtime_lock(self, return_type):
        stubs = CStubGenerator().generate_stubs(module_returning(return_type), "test")

        wrapper = stubs[stubs.index("/* Wrapper for OCaml f function */") :]
        assert wrapper.index("pg_enter();") < wrapper.index("pg_call_f(")
        assert wrapper.index("pg_call_f(") < wrapper.index("pg_leave();")
        # CAMLparam is only used with the lock held
        assert "CAMLparam0" not in wrapper

    def test_runtime_registers_threads_and_releases_the_lock_after_startup(self):
        stubs = CStubGenerator().generate_stubs(module_returning(INT), "test")

        startup = stubs[stubs.index("static void pg_startup(void)") :]
        startup = startup[: startup.index("\n}\n") + 2]
        assert startup.index("caml_startup_exn(argv);") < startup.index(
            "caml_release_runtime_system();"
        )
        assert "caml_c_thread_register();" in stubs
        assert "caml_c_thread_unregister();" in stubs
        assert "pthread_once(&pg_once, pg_startup);" in stubs

    def test_private_names_cannot_clash_with_exported_ones(self):
        """Functions "f" and "f_impl" must not both produce a symbol called ml_f_impl."""
        functions = [
            IRFunction(name=name, params=[IRParameter("input", INT)], return_type=INT)
            for name in ("f", "f_impl", "call_f")
        ]
        stubs = CStubGenerator().generate_stubs(IRModule(name="test", functions=functions), "test")

        definitions = re.findall(r"^(?:static )?\w[\w*]* (\w+)\([^;]*\) \{$", stubs, re.MULTILINE)
        assert len(definitions) == len(set(definitions))
        for name in ("ml_f", "ml_f_impl", "ml_call_f", "pg_call_f", "pg_call_f_impl"):
            assert definitions.count(name) == 1

    def test_python_checks_for_an_error_after_every_call(self):
        wrapper = PythonGenerator().generate(module_returning(ir_list(INT)), "test")

        body = wrapper[wrapper.index("def f(") :]
        assert body.index("result = _lib.ml_f(") < body.index("_check_error()")
        assert body.index("_check_error()") < body.index("_from_ptr(")
        assert "_lib.polyglot_take_error.restype = ctypes.c_void_p" in wrapper


class TestHandleClasses:
    """Each named type gets a Python class, so the generated module imports."""

    def test_named_types_have_classes_before_they_are_used(self):
        user = IRType(kind=TypeKind.RECORD, name="user")
        status = IRType(kind=TypeKind.VARIANT, name="status")
        func = IRFunction(
            name="check", params=[IRParameter("input", user)], return_type=ir_option(status)
        )
        module = IRModule(name="test", functions=[func], type_definitions=[])

        wrapper = PythonGenerator().generate(module, "test")
        assert "class User(_Handle):" in wrapper
        assert "class Status(_Handle):" in wrapper
        assert wrapper.index("class User(_Handle):") < wrapper.index("def check(")
        assert "def check(input: User) -> Optional[Status]:" in wrapper
        assert '_to_ptr(("handle", User), input, keep)' in wrapper
        assert '_from_result(("option", ("handle", Status)), result)' in wrapper

    def test_module_with_named_types_can_be_executed(self):
        """The annotations refer to names that exist."""
        user = IRType(kind=TypeKind.RECORD, name="user")
        func = IRFunction(name="mk", params=[IRParameter("input", INT)], return_type=user)
        namespace, released = load_generated(IRModule(name="test", functions=[func]))

        assert issubclass(namespace["User"], namespace["_Handle"])
        with pytest.raises(TypeError, match="created by OCaml functions"):
            namespace["User"](1)
        handle = namespace["User"]._wrap(1234)
        assert repr(handle) == "<User handle 0x4d2>"
        handle.close()
        assert repr(handle) == "<User handle closed>"
        assert released == [1234]
        with pytest.raises(ValueError, match="User handle is closed"):
            namespace["_to_ptr"](("handle", namespace["User"]), handle, [])

    @pytest.mark.parametrize(
        ("type_name", "class_name"),
        [
            ("none", "None_"),
            ("true", "True_"),
            ("optional", "Optional_"),
            ("any", "Any_"),
            ("path", "Path_"),
            ("exception", "Exception_"),
            ("_state", "T_state"),
            ("user_id", "User_id"),
        ],
    )
    def test_class_names_do_not_hide_names_the_module_uses(self, type_name, class_name):
        named = IRType(kind=TypeKind.CUSTOM, name=type_name)
        functions = [
            IRFunction(name="get", params=[IRParameter("input", INT)], return_type=named),
            IRFunction(
                name="find",
                params=[IRParameter("input", ir_list(named))],
                return_type=ir_option(ir_tuple(INT, named)),
            ),
        ]
        module = IRModule(name="test", functions=functions)

        wrapper = PythonGenerator().generate(module, "test")
        assert f"class {class_name}(_Handle):" in wrapper
        assert f"def get(input: int) -> {class_name}:" in wrapper
        assert (
            f"def find(input: List[{class_name}]) -> Optional[Tuple[int, {class_name}]]:" in wrapper
        )
        assert f'("handle", {class_name})' in wrapper

        # The module is valid Python, and its typing names are still the typing ones
        namespace, _ = load_generated(module)
        import typing

        assert namespace["Optional"] is typing.Optional
        assert namespace["Any"] is typing.Any
        assert issubclass(namespace[class_name], namespace["_Handle"])


class TestHandleLifetime:
    """A handle given to a call stays valid until the call returns."""

    USER = IRType(kind=TypeKind.RECORD, name="user")

    def load(self, params, return_type):
        func = IRFunction(
            name="call",
            params=[IRParameter(f"arg{i}", t) for i, t in enumerate(params)],
            return_type=return_type,
        )
        return load_generated(IRModule(name="test", functions=[func]))

    def test_close_waits_for_calls_in_progress(self):
        namespace, released = self.load([self.USER], INT)
        handle = namespace["User"]._wrap(1234)

        keep: list = []
        assert namespace["_to_ptr"](("handle", namespace["User"]), handle, keep) == 1234
        handle.close()  # as another thread would, while the call is running
        assert released == []
        assert repr(handle) == "<User handle closed>"
        with pytest.raises(ValueError, match="User handle is closed"):
            namespace["_to_ptr"](("handle", namespace["User"]), handle, [])

        namespace["_unpin"](keep)  # the call returns
        assert released == [1234]
        handle.close()
        del handle
        assert released == [1234]

    def test_handle_passed_twice_is_released_once(self):
        namespace, released = self.load([self.USER, self.USER], INT)
        handle = namespace["User"]._wrap(1234)

        assert namespace["call"](handle, handle) == 0
        assert released == []
        del handle
        assert released == [1234]

    def test_handles_from_an_iterator_outlive_the_call(self):
        """Handles only the argument conversion refers to are kept until the call ends."""
        namespace, released = self.load([ir_list(self.USER)], INT)
        seen_during_call = []
        namespace["_lib"].ml_call.side_effect = lambda *args: seen_during_call.append(
            list(released)
        )

        namespace["call"](namespace["User"]._wrap(address) for address in (10, 20, 30))
        assert seen_during_call == [[]]
        assert sorted(released) == [10, 20, 30]

    def test_wrapper_unpins_even_if_an_argument_is_rejected(self):
        namespace, released = self.load([self.USER, INT], INT)
        handle = namespace["User"]._wrap(1234)

        with pytest.raises(namespace["TestError"], match="expected int"):
            namespace["call"](handle, "not an int")
        handle.close()
        assert released == [1234]

    @pytest.mark.parametrize("handle_first", [True, False])
    def test_handles_are_released_if_the_result_cannot_be_read(self, handle_first):
        """Freeing a result does not release its handles, so a failed read must."""
        import ctypes

        parts = [self.USER, STRING] if handle_first else [STRING, self.USER]
        namespace, released = self.load([], ir_list(ir_tuple(*parts)))

        # [(user 111, "ok"), (user 222, <NULL where a string belongs>), (user 333, "ok")]
        slot = namespace["_Slot"]
        buffers = []

        def string(data: bytes) -> int:
            buffer = ctypes.create_string_buffer(len(data).to_bytes(8, sys.byteorder) + data)
            buffers.append(buffer)
            return ctypes.addressof(buffer)

        def pair(address: int, data: bytes | None) -> int:
            buffer = (slot * 2)()
            buffer[0 if handle_first else 1].p = address
            buffer[1 if handle_first else 0].p = string(data) if data is not None else None
            buffers.append(buffer)
            return ctypes.addressof(buffer)

        result = (slot * 4)()
        result[0].i = 3
        for index, (address, data) in enumerate([(111, b"ok"), (222, None), (333, b"ok")]):
            result[index + 1].p = pair(address, data)
        namespace["_lib"].ml_call.side_effect = lambda *args: ctypes.addressof(result)

        with pytest.raises(namespace["TestError"], match="unexpected NULL"):
            namespace["call"]()
        gc.collect()
        assert sorted(released) == [111, 222, 333]

    def test_results_without_handles_use_the_plain_conversion(self):
        func = IRFunction(name="f", params=[], return_type=ir_list(STRING))
        wrapper = PythonGenerator().generate(IRModule(name="test", functions=[func]), "test")

        body = wrapper[wrapper.index("def f(") :]
        assert "_from_ptr(" in body
        assert "_from_result(" not in body
        assert "_unpin(keep)" not in body
