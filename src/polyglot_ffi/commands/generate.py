"""
Generate command implementation.
"""

import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from polyglot_ffi.core.config import GENERATOR_TARGETS
from polyglot_ffi.core.jobs import GenerationJob, is_generated_file
from polyglot_ffi.generators.c_stubs_gen import CStubGenerator
from polyglot_ffi.generators.ctypes_gen import CtypesGenerator
from polyglot_ffi.generators.dune_gen import DuneGenerator
from polyglot_ffi.generators.marshal import check_module
from polyglot_ffi.generators.python_gen import PythonGenerator
from polyglot_ffi.parsers.ocaml import parse_mli_file
from polyglot_ffi.utils.errors import GenerationError
from polyglot_ffi.utils.naming import sanitize_module_name


def _write_file_with_error_handling(file_path: Path, content: str) -> None:
    """Write content to file with better error handling for permissions."""
    try:
        file_path.write_text(content)
    except PermissionError as e:
        raise PermissionError(
            f"Permission denied: Cannot write to '{file_path.parent}'.\n"
            f"  Suggestions:\n"
            f"  • Check directory permissions: chmod 755 {file_path.parent}\n"
            f"  • Ensure you have write access to the directory\n"
            f"  • Try running with appropriate permissions"
        ) from e
    except OSError as e:
        # Handle other OS errors (disk full, etc.)
        raise OSError(
            f"Cannot write to '{file_path}': {e}\n"
            f"  Suggestions:\n"
            f"  • Check if the disk has enough space\n"
            f"  • Verify the path is correct\n"
            f"  • Ensure the parent directory exists"
        ) from e


def _relative_source_dir(source_path: Path, output_path: Path) -> str | None:
    """
    Where the sources are, as seen from the output directory, for the dune file.

    None if they are in the output directory itself. An absolute path if no
    relative one exists (another drive on Windows).
    """
    source_dir = source_path.resolve().parent
    output_dir = output_path.resolve()
    if source_dir == output_dir:
        return None
    try:
        return Path(os.path.relpath(source_dir, output_dir)).as_posix()
    except ValueError:
        return source_dir.as_posix()


Outputs = list[tuple[Path, str]]


def _check_overwrite(outputs: Outputs) -> None:
    """Refuse to replace files that polyglot-ffi did not write."""
    foreign = [path for path, _ in outputs if path.exists() and not is_generated_file(path)]
    if foreign:
        listed = ", ".join(str(path) for path in foreign)
        raise GenerationError(
            f"Refusing to overwrite files that polyglot-ffi did not generate: {listed}",
            suggestions=[
                "Use --force to overwrite them",
                "Or choose another output directory with -o",
            ],
        )


def _write_outputs(outputs: Outputs) -> None:
    for path, content in outputs:
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_file_with_error_handling(path, content)


def generate_bindings(
    source_file: str | None,
    output_dir: str | None,
    module_name: str | None,
    target_langs: list[str] | None,
    dry_run: bool,
    force: bool,
    verbose: bool,
    ocaml_libraries: list[str] | None = None,
) -> dict[str, Any]:
    """
    Generate FFI bindings from a source file.

    Nothing is written unless every file can be. See prepare_bindings for the
    arguments and the result.

    Args:
        dry_run: If True, don't write files
        force: If True, also overwrite files that polyglot-ffi did not generate
    """
    result, outputs = prepare_bindings(
        source_file, output_dir, module_name, target_langs, verbose, ocaml_libraries
    )
    if not dry_run:
        if not force:
            _check_overwrite(outputs)
        _write_outputs(outputs)
    return result


def generate_jobs(
    jobs: Sequence[GenerationJob], dry_run: bool, force: bool, verbose: bool
) -> list[dict[str, Any]]:
    """
    Generate the bindings of several jobs. Returns one result per job.

    Every job is parsed, generated and checked before the first file is
    written, so a problem in any of them leaves all output directories as
    they were.
    """
    prepared = [
        prepare_bindings(
            str(job.source_file),
            str(job.output_dir),
            job.module_name,
            list(job.targets),
            verbose,
            list(job.libraries) or None,
        )
        for job in jobs
    ]
    if not dry_run:
        if not force:
            _check_overwrite([output for _, outputs in prepared for output in outputs])
        for _, outputs in prepared:
            _write_outputs(outputs)
    return [result for result, _ in prepared]


def prepare_bindings(
    source_file: str | None,
    output_dir: str | None,
    module_name: str | None,
    target_langs: list[str] | None,
    verbose: bool,
    ocaml_libraries: list[str] | None = None,
) -> tuple[dict[str, Any], Outputs]:
    """
    Work out the bindings of a source file without writing anything.

    Returns the generation result and the files to write, with their contents.

    Args:
        source_file: Path to source .mli file
        output_dir: Output directory for generated files
        module_name: Module name (derived from filename if not provided)
        target_langs: Target languages (defaults to ['python'])
        verbose: Enable verbose output
        ocaml_libraries: Additional OCaml libraries to link (e.g., ['str', 'unix'])

    """
    # Validate inputs
    if not source_file:
        raise ValueError("source_file is required")

    source_path = Path(source_file)
    if not source_path.exists():
        # Provide helpful error message with suggestions
        abs_path = source_path.resolve()
        parent_dir = source_path.parent

        suggestions = []
        suggestions.append(f"Check if the path is correct: {abs_path}")

        if not parent_dir.exists():
            suggestions.append(f"Create the directory: mkdir -p {parent_dir}")

        suggestions.append("Verify the 'dir' and 'files' settings in polyglot.toml")
        suggestions.append("Use an absolute path or ensure working directory is correct")

        error_msg = f"Source file not found: {source_file}\n"
        error_msg += "  Suggestions:\n"
        for suggestion in suggestions:
            error_msg += f"  • {suggestion}\n"

        raise FileNotFoundError(error_msg.rstrip())

    # Determine module name
    if not module_name:
        module_name = source_path.stem

    # Sanitize module name for use in filenames and identifiers
    # Keep original for display, use sanitized for files/identifiers
    safe_module_name = sanitize_module_name(module_name)

    # Determine output directory
    if not output_dir:
        output_dir = "generated"
    output_path = Path(output_dir)

    # Default target languages
    if not target_langs:
        target_langs = ["python"]
    for target in target_langs:
        if target not in GENERATOR_TARGETS:
            raise GenerationError(
                f"No generator for target '{target}'",
                suggestions=[f"Supported targets: {', '.join(GENERATOR_TARGETS)}"],
            )

    # Parse the source file
    if verbose:
        print(f"Parsing {source_file}...")

    ir_module = parse_mli_file(source_path)

    if verbose:
        print(f"✓ Found {len(ir_module.functions)} function(s)")
        for func in ir_module.functions:
            print(
                f"  - {func.name}: {' -> '.join(str(p.type) for p in func.params)} -> {func.return_type}"  # noqa: E501
            )

    warnings = list(ir_module.warnings)
    if not ir_module.functions:
        warnings.append(
            "no functions found: the file declares no 'val' that can be bound, "
            "so the generated bindings are empty"
        )
    # The warnings are returned for the caller to report (see "warnings" below)

    # Reject types that cannot be marshaled before anything is written
    check_module(ir_module)

    # Work out every file first, so that nothing is written if one cannot be
    outputs: list[tuple[Path, str]] = []

    if verbose:
        print("Generating OCaml ctypes bindings...")
    ctypes_gen = CtypesGenerator()
    outputs.append(
        (output_path / "type_description.ml", ctypes_gen.generate_type_description(ir_module))
    )
    outputs.append(
        (
            output_path / "function_description.ml",
            ctypes_gen.generate_function_description(ir_module),
        )
    )

    if verbose:
        print("Generating C stubs...")
    c_stub_gen = CStubGenerator()
    outputs.append(
        (
            output_path / f"{safe_module_name}_stubs.c",
            c_stub_gen.generate_stubs(ir_module, safe_module_name),
        )
    )
    outputs.append(
        (
            output_path / f"{safe_module_name}_stubs.h",
            c_stub_gen.generate_header(ir_module, safe_module_name),
        )
    )

    if verbose:
        print("Generating Dune configuration...")
    dune_gen = DuneGenerator()
    sources_at = _relative_source_dir(source_path, output_path)
    # The OCaml module is named after its file, whatever the bindings are called
    try:
        source_name = sanitize_module_name(source_path.stem)
    except ValueError:
        source_name = safe_module_name
    outputs.append(
        (
            output_path / "dune",
            dune_gen.generate_dune(safe_module_name, ocaml_libraries, sources_at, source_name),
        )
    )
    if source_name != source_path.stem:
        warnings.append(
            f"'{source_path.stem}' is not a valid OCaml module name: the build expects "
            f"{source_name}.mli and {source_name}.ml in {source_path.parent}"
        )
    # The build reads the sources from where the file really is, behind any link
    located = source_path.resolve() if source_path.is_symlink() else source_path
    implementation = located.with_name(f"{source_name}.ml")
    if sources_at and not implementation.exists():
        warnings.append(
            f"{implementation} not found: the build needs the implementation "
            f"next to {source_path.name}, with the same name"
        )
    outputs.append((output_path / "dune-project", dune_gen.generate_dune_project(safe_module_name)))

    if "python" in target_langs:
        if verbose:
            print("Generating Python wrapper...")
        outputs.append(
            (
                output_path / f"{safe_module_name}_py.py",
                PythonGenerator().generate(ir_module, safe_module_name),
            )
        )

    generated_files = [str(path) for path, _ in outputs]

    result = {
        "success": True,
        "module_name": module_name,
        "functions": [f.name for f in ir_module.functions],
        "warnings": warnings,
        "files": generated_files,
        "output_dir": str(output_path),
    }
    return result, outputs
