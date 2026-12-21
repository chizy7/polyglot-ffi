# Configuration Guide

Complete reference for configuring Polyglot FFI projects.

## Overview

Polyglot FFI uses `polyglot.toml` for project configuration. This file is created automatically by `polyglot-ffi init` and can be customized for your needs.

**Location:** the project root. The commands look for `polyglot.toml` in the directory they are run in.

`generate` and `watch` read the same settings in the same way, so they always write the same files. An invalid file stops the command and reports the error with a location and suggestions.

## Quick Example

```toml
[project]
name = "my-crypto-lib"
version = "0.1.0"
description = "FFI bindings for crypto library"

[source]
language = "ocaml"
dir = "src"
files = ["crypto.mli"]
libraries = ["str"]

[[targets]]
language = "python"
output_dir = "generated"
enabled = true

[build]
auto_build = false
```

With this file, `polyglot-ffi generate` reads `src/crypto.mli` and writes the bindings to `generated/`.

## Configuration Reference

### [project]

Project metadata.

**Required:**
- `name` (string) - Project name

**Optional:**
- `version` (string) - Project version (default: `"0.1.0"`)
- `description` (string) - Project description
- `authors` (array) - List of authors

```toml
[project]
name = "my-project"
version = "1.0.0"
description = "My FFI bindings"
authors = ["Alice <alice@example.com>"]
```

### [source]

What to generate bindings from.

**Required:**
- `language` (string) - Source language. Only `"ocaml"` is supported.

**Optional:**
- `dir` (string) - Directory the files are in (default: `"src"`)
- `files` (array) - The `.mli` files to process, relative to `dir`. An entry may be a glob pattern such as `"*.mli"` or `"**/*.mli"`. Every file listed is generated.
- `exclude` (array) - Files to leave out. Each entry is a file name or a pattern, matched against the file name and against the path relative to `dir`.
- `libraries` (array) - OCaml libraries your code uses (default: `[]`), by their findlib name: `["str", "unix"]`, `["zarith"]`.

```toml
[source]
language = "ocaml"
dir = "src"
files = ["*.mli"]
exclude = ["internal.mli"]
libraries = ["str", "unix"]
```

Each `.mli` needs its implementation next to it, with the same name: `src/api.mli` and `src/api.ml`. The generated build reads both from there. You do not copy them into the output directory. The file name has to be a valid OCaml module name (`my_lib.mli`, not `my-lib.mli`).

### [[targets]]

One entry per target language. At least one is required. Note the double brackets: `targets` is a list.

- `language` (string, required) - Target language. Only `"python"` can be generated. `"rust"` and `"c"` are accepted so that a planned target can be listed, but they must stay disabled until a generator exists.
- `output_dir` (string) - Where the bindings are written (default: `"generated"`)
- `enabled` (boolean) - Whether `generate` produces this target (default: `true`)

```toml
[[targets]]
language = "python"
output_dir = "generated"
enabled = true
```

`generate` stops with an error if no target is enabled, or if an enabled target has no generator.

**Where the files go.** With one source file, the bindings are written straight into `output_dir`. With several, each module gets its own directory, `output_dir/<module>/`, because each is a separate dune project with its own shared library. Two files with the same module name (`client/api.mli` and `server/api.mli`) are therefore an error.

**The output directory has to be inside the project.** `polyglot-ffi clean` refuses an `output_dir` that is the project directory itself, a parent of it, or somewhere outside it.

### [build]

- `auto_build` (boolean) - Build after `generate` (default: `false`). The command fails if the build fails.
- `build_command` (string) - The command to build with, run by the shell in the project directory. Without it, `dune build` is run in each output directory. `generate --build` and `watch --build` use it too.

```toml
[build]
auto_build = true
build_command = "dune build --root generated"
```

The command must only build. It must not run `polyglot-ffi generate` itself: with `auto_build`, `generate` runs the command, which would run `generate` again. In particular, do not use `make build` from the Makefile that `init` writes, because that target generates first.

### Settings that are not used yet

`[type_mappings]` is accepted and has no effect: the type mappings are built in (see [Type Mapping](type-mapping.md)). `polyglot-ffi check` reports it, along with enabled targets that have no generator.

Unknown sections are ignored.

## Complete Example

```toml
# Project metadata
[project]
name = "crypto-bindings"
version = "0.1.0"
description = "FFI bindings for cryptographic library"
authors = ["Jane Developer <jane@example.com>"]

# What to read
[source]
language = "ocaml"
dir = "src"
files = ["crypto.mli", "hash.mli"]
libraries = ["str", "unix"]

# What to write: generated/crypto/ and generated/hash/
[[targets]]
language = "python"
output_dir = "generated"
enabled = true

# Planned, not generated yet
[[targets]]
language = "rust"
output_dir = "generated/rust"
enabled = false

[build]
auto_build = false
```

## CLI Override

Whatever the command line does not say comes from the configuration. Options override it:

```bash
# Generate everything the configuration lists
polyglot-ffi generate

# One file, with the configured output directory and libraries
polyglot-ffi generate src/module.mli

# Override the output directory
polyglot-ffi generate src/module.mli -o custom-output/

# Override the module name (one source file only)
polyglot-ffi generate src/module.mli -n custom_name

# Generate a target that is disabled in the configuration
polyglot-ffi generate --target python

# Generate, then build (as auto_build does)
polyglot-ffi generate --build

# Dry run (preview only)
polyglot-ffi generate --dry-run

# Verbose output
polyglot-ffi generate -v
```

Without a `polyglot.toml`, `generate` needs a source file, writes to `generated/` and generates Python.

### Overwriting files

`generate` replaces files it generated earlier. It refuses to overwrite a file that it did not generate (one that does not start with the `Generated by polyglot-ffi` comment), and writes nothing in that case, for any of the source files. Use `--force` to overwrite anyway:

```bash
polyglot-ffi generate --force
```

## Configuration Patterns

### Single Module Project

```toml
[project]
name = "simple-lib"

[source]
language = "ocaml"
files = ["api.mli"]

[[targets]]
language = "python"
```

`src/api.mli` is generated into `generated/`.

### Using OCaml Libraries

If your OCaml code uses libraries such as `Str`, `Unix` or Zarith, list them:

```toml
[project]
name = "text-processor"

[source]
language = "ocaml"
files = ["text_utils.mli"]
libraries = ["str"]  # For the Str module

[[targets]]
language = "python"
```

The names are the ones `ocamlfind` knows (`ocamlfind list` shows them). OCaml links the shared library itself, so the C libraries a package needs come from the package. There is nothing else to configure.

`threads.posix` is always linked, because the generated code supports calls from several Python threads.

### Multi-Module Project

```toml
[project]
name = "complex-lib"

[source]
language = "ocaml"
dir = "src"
files = ["*.mli"]
exclude = ["internal.mli"]

[[targets]]
language = "python"
output_dir = "generated"
```

Each module is generated into `generated/<module>/` and built there.

## Validation

Check your configuration:

```bash
# Validate configuration file
polyglot-ffi check

# Validate with dependency check
polyglot-ffi check --check-deps
```

## Cleaning

```bash
polyglot-ffi clean --dry-run   # show what would be removed
polyglot-ffi clean             # remove generated files, after confirmation
polyglot-ffi clean --all       # also remove build output
polyglot-ffi clean --yes       # do not ask
```

`clean` looks in the output directories of the configuration (in `generated/` if there is none) and removes only files that have a generated file's name (`dune`, `<module>_py.py`, ...) and start with the `Generated by polyglot-ffi` comment. Your own files are never removed. `--all` also removes what a build of the bindings leaves there (`_build`, `__pycache__`, the shared library, the opam file dune writes) and directories left empty.

## Platforms

Linux and macOS are supported. The generated build has not been tested on Windows.

## Troubleshooting

### Configuration Not Found

`generate` without a source file needs a `polyglot.toml` in the current directory:

```bash
# Create a project with a configuration
polyglot-ffi init my-project

# Or pass the file
polyglot-ffi generate path/to/module.mli
```

### Invalid Configuration

```bash
# Check for errors
polyglot-ffi check

# Common issues:
# - Missing required sections (project, source, targets)
# - [targets] instead of [[targets]]
# - Invalid TOML syntax
# - Wrong type for field values
```

### No generator for target

A target other than `python` is enabled. Set `enabled = false` for it.

### Multiple rules generated for a source file

The build reads `<module>.ml` and `<module>.mli` from the source directory. If copies are also in the output directory (older versions asked for them to be copied there), remove the copies.

## See Also

- [Quickstart Guide](quickstart.md) - Get started quickly
- [Type Mapping](type-mapping.md) - How OCaml types map to Python
- [CLI Reference](quick_reference.md) - Command-line options
- [API Configuration](api/config.md) - Configuration API

---

**Need help?** See [Installation Guide](installation.md#troubleshooting) or [open an issue](https://github.com/chizy7/polyglot-ffi/issues).
