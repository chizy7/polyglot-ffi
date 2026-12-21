"""
Init command implementation.
"""

import shutil
from pathlib import Path
from typing import Any

from polyglot_ffi.core.config import GENERATOR_TARGETS, default_output_dir
from polyglot_ffi.utils.naming import sanitize_module_name

# Project templates. There is one; the option exists so more can be added.
TEMPLATES = ("library",)


def init_project(
    name: str, target_langs: list[str], template: str, verbose: bool
) -> dict[str, Any]:
    """
    Initialize a new polyglot-ffi project.

    Nothing is created unless the whole project can be: the name and the
    target languages are checked first, and a project that fails part-way is
    removed again.

    Args:
        name: Project name, which is also the name of the directory to create
        target_langs: List of target languages
        template: Project template to use (only "library" exists)
        verbose: Enable verbose output

    Returns:
        Dictionary with initialization results

    Raises:
        ValueError: if the name, a language or the template is not valid, or
            the directory already exists
    """
    # A project name is one directory name, not a path
    if name in (".", "..") or any(separator in name for separator in "/\\"):
        raise ValueError(
            f"Project name '{name}' is invalid: it must be a name, not a path.\n"
            f"  Suggestions:\n"
            f"  • Change to the parent directory first, then run: polyglot-ffi init <name>"
        )

    # Sanitize module name for OCaml (replace hyphens with underscores).
    # This rejects names that cannot be module names.
    safe_module_name = sanitize_module_name(name)

    target_langs = list(dict.fromkeys(lang.lower() for lang in target_langs))
    for lang in target_langs:
        if lang not in GENERATOR_TARGETS:
            raise ValueError(
                f"Unsupported target language: {lang}. Supported: {', '.join(GENERATOR_TARGETS)}"
            )
    if template not in TEMPLATES:
        raise ValueError(f"Unknown template: {template}. Available: {', '.join(TEMPLATES)}")

    project_path = Path(name)

    if project_path.exists():
        raise ValueError(f"Directory '{name}' already exists")

    project_path.mkdir()
    try:
        return _write_project(project_path, name, safe_module_name, target_langs)
    except BaseException:
        shutil.rmtree(project_path, ignore_errors=True)
        raise


def _write_project(
    project_path: Path, name: str, safe_module_name: str, target_langs: list[str]
) -> dict[str, Any]:
    """Write the files of a new project into its (empty) directory."""
    (project_path / "src").mkdir()

    # Create polyglot.toml
    config_content = generate_config(name, safe_module_name, target_langs)
    (project_path / "polyglot.toml").write_text(config_content, encoding="utf-8")

    # Create example .mli file (using sanitized name)
    example_mli = f"""(* {safe_module_name}.mli - Example OCaml interface *)

val greet : string -> string
(** Greet someone by name *)

val add : int -> int -> int
(** Add two integers *)
"""
    (project_path / "src" / f"{safe_module_name}.mli").write_text(example_mli, encoding="utf-8")

    # Create example .ml implementation (using sanitized name)
    example_ml = f"""(* {safe_module_name}.ml - Example implementation *)

let greet name =
  "Hello, " ^ name ^ "!"

let add x y =
  x + y

(* Register functions for C callbacks *)
let () =
  Callback.register "greet" greet;
  Callback.register "add" add
"""
    (project_path / "src" / f"{safe_module_name}.ml").write_text(example_ml, encoding="utf-8")

    output_dir = default_output_dir(target_langs[0], target_langs)

    # Create README
    readme_content = generate_readme(name, target_langs, safe_module_name, output_dir)
    (project_path / "README.md").write_text(readme_content, encoding="utf-8")

    # Create Makefile
    makefile_content = generate_makefile(name, safe_module_name, output_dir)
    (project_path / "Makefile").write_text(makefile_content, encoding="utf-8")

    # Create .gitignore
    gitignore_content = """# Python
__pycache__/
*.py[cod]
*.so
.Python
venv/
*.egg-info/
dist/
build/

# OCaml
*.cmo
*.cmi
*.cma
*.cmx
*.cmxa
*.o
*.a
_build/
*.native
*.byte

# C
*.so
*.a
*.o
*.dylib

# Generated
generated/

# IDE
.vscode/
.idea/
*.swp

# OS
.DS_Store
"""
    (project_path / ".gitignore").write_text(gitignore_content, encoding="utf-8")

    return {
        "success": True,
        "project_path": str(project_path),
        "files_created": [
            "polyglot.toml",
            "README.md",
            "Makefile",
            ".gitignore",
            f"src/{safe_module_name}.mli",
            f"src/{safe_module_name}.ml",
        ],
    }


def generate_config(name: str, safe_module_name: str, target_langs: list[str]) -> str:
    """Generate polyglot.toml configuration file."""
    # Generate [[targets]] array entries
    targets_str = "\n".join(
        f'[[targets]]\nlanguage = "{lang}"\n'
        f'output_dir = "{default_output_dir(lang, target_langs)}"\nenabled = true\n'
        for lang in target_langs
    )

    return f"""# Polyglot FFI Configuration

[project]
name = "{name}"
version = "0.1.0"
description = "FFI bindings for {name}"

[source]
language = "ocaml"
dir = "src"
files = ["{safe_module_name}.mli"]
# libraries = ["str", "unix"]  # Uncomment and add OCaml libraries if needed

{targets_str}
[build]
auto_build = false
"""


def generate_readme(
    name: str,
    target_langs: list[str],
    module_name: str | None = None,
    output_dir: str = "generated",
) -> str:
    """
    Generate README.md file.

    Args:
        name: Project name, as the user wrote it
        target_langs: Target languages of the project
        module_name: Name of the OCaml module (default: the project name, sanitized)
        output_dir: Where the bindings are generated
    """
    module = module_name or sanitize_module_name(name)
    return f"""# {name}

Auto-generated FFI bindings project using Polyglot FFI.

## Quick Start

```bash
# Generate bindings
polyglot-ffi generate

# Or use the Makefile
make generate

# Build OCaml library
make build

# Test from Python
make test
```

## Project Structure

```
{name}/
├── polyglot.toml         # Polyglot FFI configuration
├── src/
│   ├── {module}.mli        # OCaml interface (edit this)
│   └── {module}.ml         # OCaml implementation (edit this)
└── {output_dir}/            # Generated bindings (don't edit)
    ├── type_description.ml
    ├── function_description.ml
    ├── {module}_stubs.c
    ├── {module}_stubs.h
    ├── dune
    ├── dune-project
    └── {module}_py.py      # Python wrapper
```

## Development Workflow

1. Edit `src/{module}.mli` to define your API
2. Run `polyglot-ffi generate` to generate bindings
3. Implement functions in `src/{module}.ml`
4. Build with `make build`
5. Use from Python, with `{output_dir}` on the module search path:

```python
from {module}_py import greet, add

print(greet("World"))  # Hello, World!
print(add(2, 3))       # 5
```

## Generated Files

Don't edit files in `{output_dir}/` - they are auto-generated.
Run `polyglot-ffi generate` to regenerate after changing `.mli` files.

## Learn More

- [Polyglot FFI Documentation](https://chizy7.github.io/polyglot-ffi/)
- [OCaml Ctypes](https://github.com/ocamllabs/ocaml-ctypes)
"""


def generate_makefile(
    name: str, module_name: str | None = None, output_dir: str = "generated"
) -> str:
    """
    Generate Makefile for the project.

    Args:
        name: Project name, as the user wrote it
        module_name: Name of the OCaml module (default: the project name, sanitized)
        output_dir: Where the bindings are generated
    """
    module = module_name or sanitize_module_name(name)
    return f"""# Makefile for {name}

# Where polyglot.toml puts the bindings (output_dir). Only `make test` needs
# it; change it here if you change it there.
OUTPUT_DIR = {output_dir}

.PHONY: generate build clean test help

# Generate bindings from the .mli files listed in polyglot.toml
generate:
	@echo "Generating bindings..."
	polyglot-ffi generate
	@echo "✓ Bindings generated"

# Generate, then build the OCaml library where polyglot.toml says
# (the sources are read from src/)
build:
	@echo "Generating and building..."
	polyglot-ffi generate --build
	@echo "✓ Build complete"

# Remove generated files and build output
clean:
	@echo "Cleaning..."
	polyglot-ffi clean --all --yes
	@echo "✓ Clean complete"

# Check that the bindings load in Python
test: build
	@echo "Testing Python bindings..."
	cd $(OUTPUT_DIR) && python3 -c "import {module}_py; print('loaded', {module}_py.__name__)"
	@echo "✓ Tests passed"

# Help
help:
	@echo "Available targets:"
	@echo "  make generate  - Generate FFI bindings"
	@echo "  make build     - Generate and build the OCaml library"
	@echo "  make clean     - Clean generated files"
	@echo "  make test      - Test Python bindings"
"""
