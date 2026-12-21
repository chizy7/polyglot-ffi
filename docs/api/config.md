# Configuration API

The configuration module loads and validates `polyglot.toml`. A second module, `polyglot_ffi.core.jobs`, turns a configuration and a command line into the list of things to generate; `generate` and `watch` both use it.

For the file format itself, see the [Configuration Guide](../configuration.md).

## Configuration Models

::: polyglot_ffi.core.config.PolyglotConfig
    options:
      show_root_heading: true
      show_source: true
      heading_level: 3

::: polyglot_ffi.core.config.ProjectConfig
    options:
      show_root_heading: true
      show_source: true
      heading_level: 3

::: polyglot_ffi.core.config.SourceConfig
    options:
      show_root_heading: true
      show_source: true
      heading_level: 3

::: polyglot_ffi.core.config.TargetConfig
    options:
      show_root_heading: true
      show_source: true
      heading_level: 3

::: polyglot_ffi.core.config.BuildConfig
    options:
      show_root_heading: true
      show_source: true
      heading_level: 3

## Loading Configuration

`load_config` takes the path of the file. There is no default location and no environment variable: the commands pass `polyglot.toml` in the current directory.

```python
from pathlib import Path
from polyglot_ffi.core.config import load_config

config = load_config(Path("polyglot.toml"))

print(f"Project: {config.project.name}")
print(f"Source files: {config.source.files} in {config.source.dir or 'src'}")
print(f"Targets: {', '.join(t.language for t in config.targets)}")
```

`polyglot_ffi.core.jobs.load_project_config(project_dir)` does the same for a project directory and returns `None` if it has no `polyglot.toml`.

### Creating Configuration

```python
from polyglot_ffi.core.config import (
    PolyglotConfig, ProjectConfig, SourceConfig, TargetConfig
)

config = PolyglotConfig(
    project=ProjectConfig(name="my-project", description="My FFI bindings"),
    source=SourceConfig(language="ocaml", dir="src", files=["api.mli"]),
    targets=[TargetConfig(language="python", output_dir="generated")],
)
```

`create_default_config(name, target_langs)` returns the same structure as a plain dictionary, with the defaults `init` uses:

```python
from polyglot_ffi.core.config import create_default_config

config_dict = create_default_config("my_project", ["python"])
# {"project": {...}, "source": {"language": "ocaml", "dir": "src",
#  "files": ["my_project.mli"]}, "targets": [{"language": "python",
#  "output_dir": "generated", "enabled": True}], "build": {...}}
```

## Validation

### Errors

A file that cannot be parsed, or that does not fit the models, raises `ConfigurationError`:

```python
from pathlib import Path
from polyglot_ffi.core.config import load_config
from polyglot_ffi.utils.errors import ConfigurationError

try:
    config = load_config(Path("polyglot.toml"))
except ConfigurationError as e:
    print(f"Invalid configuration: {e.message}")
    for suggestion in e.suggestions:
        print(f"  - {suggestion}")
```

| Error | Cause | Fix |
|-------|-------|-----|
| Field required | `[project]`, `[source]` or `[[targets]]` is missing | Add the section |
| Input should be a valid list | `[targets]` or `[targets.python]` | Write `[[targets]]` |
| Unsupported target language | A language other than python, rust, c | Use `python` |
| Unsupported source language | A language other than ocaml | Use `ocaml` |
| At least one target language must be configured | `targets` is empty | Add a `[[targets]]` entry |

### Warnings

`validate_config` returns a list of warnings for a configuration that loads but will not do what it says. `polyglot-ffi check` prints them.

```python
from polyglot_ffi.core.config import validate_config

for warning in validate_config(config):
    print(f"  - {warning}")
```

| Warning | Cause |
|---------|-------|
| Source directory does not exist | `source.dir` is not there |
| Source file not found | A file in `source.files` is not there (glob patterns are not checked) |
| Duplicate target languages found | The same language is enabled twice |
| No target languages are enabled | Every target has `enabled = false` |
| Target '...' has no generator yet | An enabled target other than `python` |
| [type_mappings] is not used yet | The section is present; it has no effect |

### Which targets can be generated

```python
from polyglot_ffi.core.config import GENERATOR_TARGETS, KNOWN_TARGETS

GENERATOR_TARGETS  # ("python",): what `init` offers and `generate` accepts
KNOWN_TARGETS      # ("python", "rust", "c"): what a configuration may name
```

## Generation Jobs

`resolve_jobs` answers "what is generated, and where" for a command line and a configuration. Whatever the command line leaves out comes from the configuration; without a configuration, the defaults are the Python target and the `generated` directory.

```python
from polyglot_ffi.core.jobs import resolve_jobs

# Everything polyglot.toml lists, as `polyglot-ffi generate` does
for job in resolve_jobs():
    print(job.source_file, "->", job.output_dir, job.targets, job.libraries)

# One file, with the configured output directory and libraries
(job,) = resolve_jobs(source_file="src/api.mli")

# Command-line overrides
(job,) = resolve_jobs(source_file="src/api.mli", output="out", name="renamed")
```

It raises `ConfigurationError` when there is nothing to generate, when no target is enabled, when a target has no generator, and when two source files would be generated into the same directory.

To generate the jobs:

```python
from polyglot_ffi.commands.generate import generate_jobs

results = generate_jobs(resolve_jobs(), dry_run=False, force=False, verbose=False)
for result in results:
    print(result["module_name"], result["files"], result["warnings"])
```

Every job is parsed and checked before the first file is written.

::: polyglot_ffi.core.jobs.GenerationJob
    options:
      show_root_heading: true
      show_source: false
      heading_level: 3

::: polyglot_ffi.core.jobs.resolve_jobs
    options:
      show_root_heading: true
      show_source: false
      heading_level: 3

::: polyglot_ffi.core.jobs.configured_sources
    options:
      show_root_heading: true
      show_source: false
      heading_level: 3

::: polyglot_ffi.core.jobs.is_generated_file
    options:
      show_root_heading: true
      show_source: false
      heading_level: 3

## Accessing Configuration Values

```python
config = load_config(Path("polyglot.toml"))

# Project information
print(f"Name: {config.project.name}")
print(f"Version: {config.project.version}")

# Source settings
print(f"Source dir: {config.source.dir}")
print(f"Source files: {config.source.files}")
print(f"Libraries: {config.source.libraries}")

# Targets
for target in config.targets:
    print(f"Target: {target.language}")
    print(f"  Enabled: {target.enabled}")
    print(f"  Output: {target.output_dir}")

# Build
print(f"Auto build: {config.build.auto_build}")
print(f"Build command: {config.build.build_command}")
```

## See Also

- [Configuration Guide](../configuration.md) - The file format
- [Quick Reference](../quick_reference.md) - Quick configuration examples
