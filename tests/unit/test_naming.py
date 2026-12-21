"""
Tests for naming utilities.
"""

import pytest

from polyglot_ffi.utils.naming import (
    safe_parameter_name,
    sanitize_for_c,
    sanitize_for_dune,
    sanitize_for_python,
    sanitize_module_name,
)


class TestSanitizeForDune:
    """Test Dune name sanitization."""

    def test_sanitize_hyphen_to_underscore(self):
        """Test that hyphens are replaced with underscores."""
        assert sanitize_for_dune("my-crypto-lib") == "my_crypto_lib"

    def test_sanitize_already_valid(self):
        """Test that valid names are unchanged."""
        assert sanitize_for_dune("my_crypto_lib") == "my_crypto_lib"

    def test_sanitize_multiple_hyphens(self):
        """Test multiple hyphens."""
        assert sanitize_for_dune("my-test-crypto-lib") == "my_test_crypto_lib"


class TestSanitizeForPython:
    """Test Python name sanitization."""

    def test_sanitize_hyphen_to_underscore(self):
        """Test that hyphens are replaced with underscores."""
        assert sanitize_for_python("my-module") == "my_module"

    def test_sanitize_already_valid(self):
        """Test that valid names are unchanged."""
        assert sanitize_for_python("my_module") == "my_module"


class TestSanitizeForC:
    """Test C name sanitization."""

    def test_sanitize_hyphen_to_underscore(self):
        """Test that hyphens are replaced with underscores."""
        assert sanitize_for_c("my-function") == "my_function"

    def test_sanitize_already_valid(self):
        """Test that valid names are unchanged."""
        assert sanitize_for_c("my_function") == "my_function"


class TestSanitizeModuleName:
    """Test module name sanitization with validation."""

    def test_sanitize_valid_name(self):
        """Test sanitizing a valid module name."""
        assert sanitize_module_name("my_module") == "my_module"

    def test_sanitize_name_with_hyphens(self):
        """Test sanitizing name with hyphens."""
        assert sanitize_module_name("my-module") == "my_module"

    def test_starts_with_digit_raises_error(self):
        """Test that names starting with digits raise ValueError."""
        with pytest.raises(ValueError) as exc_info:
            sanitize_module_name("123invalid")

        assert "cannot start with a digit" in str(exc_info.value)
        assert "module_123invalid" in str(exc_info.value)

    def test_starts_with_underscore_raises_error(self):
        """Test that names starting with underscore raise ValueError."""
        with pytest.raises(ValueError) as exc_info:
            sanitize_module_name("_invalid")

        assert "cannot start with an underscore" in str(exc_info.value)
        assert "Remove leading underscores" in str(exc_info.value)

    def test_empty_name_raises_error(self):
        """Test that empty names raise ValueError."""
        with pytest.raises(ValueError) as exc_info:
            sanitize_module_name("")

        assert "must contain at least one letter or digit" in str(exc_info.value)

    def test_only_special_chars_raises_error(self):
        """Test that names with only special characters raise ValueError."""
        with pytest.raises(ValueError) as exc_info:
            sanitize_module_name("---")

        # "---" becomes "___" which starts with underscore
        assert "cannot start with an underscore" in str(exc_info.value)

    def test_valid_after_sanitization(self):
        """Test name that becomes valid after sanitization."""
        assert sanitize_module_name("my-valid-123") == "my_valid_123"

    def test_mixed_case_preserved(self):
        """Test that mixed case is preserved."""
        # Note: OCaml modules are typically capitalized, but we preserve input
        assert sanitize_module_name("MyModule") == "MyModule"


class TestSafeParameterName:
    """Labels become parameter names that are valid in C and Python."""

    @pytest.mark.parametrize(
        ("label", "expected"),
        [
            ("x", "x"),
            ("user_id", "user_id"),
            ("from", "from_"),  # Python keyword
            ("lambda", "lambda_"),
            ("int", "int_"),  # C keyword
            ("register", "register_"),
            ("value", "value_"),  # the OCaml runtime's C type
            ("result", "result_"),  # local variables of the generated code
            ("keep", "keep_"),
            ("e", "e_"),
            ("x'", "x_prime"),
            ("_x", "x"),
            ("__lib", "lib"),
            ("_", "arg"),
            ("_int", "int_"),
            ("pg_enter", "pg_enter_"),  # names the generated C code uses
            ("pg_call_f", "pg_call_f_"),
            ("ml_f", "ml_f_"),
            ("caml_named_value", "caml_named_value_"),
            ("polyglot_init", "polyglot_init_"),
            ("int64_t", "int64_t_"),  # typedefs
            ("size_t", "size_t_"),
            ("intnat", "intnat_"),
            ("malloc", "malloc_"),
            ("target", "target"),
            ("page", "page"),
        ],
    )
    def test_safe_parameter_name(self, label, expected):
        assert safe_parameter_name(label) == expected
