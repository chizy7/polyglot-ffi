"""
Command-line interface for Polyglot FFI.
"""

import errno
import os
import sys
from pathlib import Path

import click
from rich.console import Console
from rich.markup import escape
from rich.progress import Progress, SpinnerColumn, TextColumn

from polyglot_ffi import __version__

console = Console()


@click.group()
@click.version_option(version=__version__, prog_name="polyglot-ffi")
@click.option("-v", "--verbose", is_flag=True, help="Enable verbose output")
@click.pass_context
def cli(ctx: click.Context, verbose: bool) -> None:
    """
    Polyglot FFI - Automatic FFI bindings generator for polyglot projects.

    Bridge language pairs with zero boilerplate. Generate type-safe,
    memory-safe bindings automatically.
    """
    ctx.ensure_object(dict)
    # Store global verbose for backward compatibility
    ctx.obj["global_verbose"] = verbose


@cli.command()
@click.option("--lang", multiple=True, help="Target language (default and only choice: python)")
@click.option("--template", default="library", help="Project template (only: library)")
@click.option("--interactive", is_flag=True, help="Interactive project setup")
@click.option("-v", "--verbose", is_flag=True, help="Enable verbose output")
@click.argument("project_name", required=False)
@click.pass_context
def init(
    ctx: click.Context,
    project_name: str | None,
    lang: tuple,
    template: str,
    interactive: bool,
    verbose: bool,
) -> None:
    """
    Initialize a new polyglot FFI project.

    Example:
        polyglot-ffi init my-crypto-lib
    """
    from polyglot_ffi.commands.init import init_project

    # Use local verbose flag OR global verbose flag (support both positions)
    verbose = verbose or ctx.obj.get("global_verbose", False)

    if interactive:
        console.print("[bold blue]Interactive Project Setup[/bold blue]")
        project_name = click.prompt("Project name", default=project_name or "my-lib")

        from polyglot_ffi.core.config import GENERATOR_TARGETS

        if len(GENERATOR_TARGETS) > 1:
            lang = (
                click.prompt(
                    "Target language",
                    type=click.Choice(GENERATOR_TARGETS, case_sensitive=False),
                    default=GENERATOR_TARGETS[0],
                ),
            )
        else:
            lang = GENERATOR_TARGETS
            console.print(f"Target language: {lang[0]} (the only one available so far)")

    if not project_name:
        console.print("[red]Error: project_name is required[/red]")
        console.print("Usage: polyglot-ffi init <project_name>")
        sys.exit(1)

    if not lang:
        lang = ("python",)  # Default to Python

    try:
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            console=console,
        ) as progress:
            task = progress.add_task("Initializing project...", total=None)

            init_project(
                name=project_name, target_langs=list(lang), template=template, verbose=verbose
            )

            progress.update(task, completed=True)

        console.print(f"[green]✓[/green] Project '{escape(project_name)}' created!")
        console.print("\nNext steps:")
        console.print(f"  cd {escape(project_name)}")
        console.print("  polyglot-ffi generate")

    except Exception as e:
        # Check if it's a polyglot-ffi error with rich formatting
        from polyglot_ffi.utils.errors import PolyglotFFIError

        if isinstance(e, PolyglotFFIError):
            console.print(e.format_rich())
        else:
            console.print(f"[red]Error:[/red] {escape(str(e))}")
        if verbose:
            console.print_exception()
        sys.exit(1)


@cli.command()
@click.argument("source_file", type=click.Path(exists=True), required=False)
@click.option("-o", "--output", type=click.Path(), help="Output directory")
@click.option("-n", "--name", help="Module name")
@click.option(
    "--target", multiple=True, help="Target languages (default: those enabled in polyglot.toml)"
)
@click.option("--dry-run", is_flag=True, help="Show what would be generated")
@click.option(
    "--force", is_flag=True, help="Also overwrite files that polyglot-ffi did not generate"
)
@click.option(
    "--build", is_flag=True, help="Build the bindings after generating (as auto_build does)"
)
@click.option("-v", "--verbose", is_flag=True, help="Enable verbose output")
@click.pass_context
def generate(
    ctx: click.Context,
    source_file: str | None,
    output: str | None,
    name: str | None,
    target: tuple,
    dry_run: bool,
    force: bool,
    build: bool,
    verbose: bool,
) -> None:
    """
    Generate FFI bindings from source files.

    Without SOURCE_FILE, every file listed in polyglot.toml is generated.
    Options given here override the configuration.

    Examples:
        polyglot-ffi generate
        polyglot-ffi generate encryption.mli
        polyglot-ffi generate src/crypto.mli -o bindings/ -n crypto
    """
    from polyglot_ffi.commands.generate import generate_jobs
    from polyglot_ffi.core.config import validate_config
    from polyglot_ffi.core.jobs import load_project_config, resolve_jobs, run_build

    # Use local verbose flag OR global verbose flag (support both positions)
    verbose = verbose or ctx.obj.get("global_verbose", False)

    config_path = Path.cwd() / "polyglot.toml"
    if not source_file and not config_path.exists():
        console.print("[red]Error:[/red] No source file provided and no polyglot.toml found")
        console.print("\nUsage: polyglot-ffi generate <source_file>")
        console.print("   or: polyglot-ffi generate (with polyglot.toml in current directory)")
        sys.exit(1)

    try:
        config = load_project_config(Path.cwd())
        if config is not None and not source_file:
            console.print(f"Using config: {escape(str(config_path))}")
            config_warnings = validate_config(config)
            # A problem that stops generation is reported as an error below
            config_warnings = [
                w
                for w in config_warnings
                if w != "No target languages are enabled" and "has no generator" not in w
            ]
            if config_warnings:
                console.print("\n[yellow]Configuration warnings:[/yellow]")
                for warning in config_warnings:
                    console.print(f"  [yellow]⚠[/yellow] {escape(warning)}")

        # Everything the command line leaves out comes from the configuration
        jobs = resolve_jobs(
            source_file=source_file, output=output, name=name, targets=target, config=config
        )

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            console=console,
        ) as progress:
            task = progress.add_task("[cyan]Generating bindings...", total=None)
            # Every job is checked before the first file is written
            results = generate_jobs(jobs, dry_run=dry_run, force=force, verbose=verbose)
            progress.update(task, description="[green]Complete!", completed=True)

        files = [file_path for result in results for file_path in result.get("files", [])]
        function_count = sum(len(result.get("functions", [])) for result in results)
        if dry_run:
            console.print("\n[yellow]Dry run - no files written[/yellow]")
            console.print("\nWould generate:")
            for file_path in files:
                console.print(f"  [dim]→[/dim] {escape(str(file_path))}")
        else:
            console.print("\n[green]✓[/green] Bindings generated successfully!")
            console.print("\nGenerated files:")
            for file_path in files:
                console.print(f"  [green]✓[/green] {escape(str(file_path))}")

            console.print(f"\n[dim]Generated {function_count} function(s)[/dim]")

        for job, result in zip(jobs, results, strict=True):
            for warning in result.get("warnings", []):
                where = f"{job.source_file}: " if len(jobs) > 1 else ""
                console.print(f"[yellow]Warning:[/yellow] {escape(where + warning)}")

        # Build, if --build or the configuration asks for it
        build_command = config.build.build_command if config is not None else None
        if (build or (config is not None and config.build.auto_build)) and not dry_run:
            for build_dir in dict.fromkeys(job.output_dir for job in jobs):
                succeeded, detail = run_build(build_dir, build_command)
                if not succeeded:
                    console.print(f"[red]✗[/red] Build failed: {escape(detail)}")
                    sys.exit(1)
                console.print(f"[green]✓[/green] Built: {escape(detail)}")
                if build_command:
                    break  # a custom command builds the whole project once

    except Exception as e:
        # Check if it's a polyglot-ffi error with rich formatting
        from polyglot_ffi.utils.errors import PolyglotFFIError

        if isinstance(e, PolyglotFFIError):
            console.print(e.format_rich())
        else:
            console.print(f"[red]Error:[/red] {escape(str(e))}")
        if verbose:
            console.print_exception()
        sys.exit(1)


@cli.command()
@click.argument("paths", nargs=-1, type=click.Path(exists=True))
@click.option("--build", is_flag=True, help="Build after regeneration")
@click.option("-v", "--verbose", is_flag=True, help="Enable verbose output")
@click.pass_context
def watch(ctx: click.Context, paths: tuple, build: bool, verbose: bool) -> None:
    """
    Watch source files and auto-regenerate bindings on changes.

    Example:
        polyglot-ffi watch
        polyglot-ffi watch src/*.mli
        polyglot-ffi watch --build
    """
    from pathlib import Path

    from polyglot_ffi.commands.watch import watch_files

    # Use local verbose flag OR global verbose flag (support both positions)
    verbose = verbose or ctx.obj.get("global_verbose", False)

    try:
        watch_files(
            paths=[Path(p) for p in paths],
            build=build,
            verbose=verbose,
        )
    except Exception as e:
        from polyglot_ffi.utils.errors import PolyglotFFIError

        if isinstance(e, PolyglotFFIError):
            console.print(e.format_rich())
        else:
            console.print(f"[red]Error:[/red] {escape(str(e))}")
        if verbose:
            console.print_exception()
        sys.exit(1)


@cli.command()
@click.option("--check-deps", is_flag=True, help="Check dependencies")
@click.option("--lang", help="Check the tools of one language only: ocaml, python or rust")
@click.option("-v", "--verbose", is_flag=True, help="Enable verbose output")
@click.pass_context
def check(ctx: click.Context, check_deps: bool, lang: str | None, verbose: bool) -> None:
    """
    Validate project configuration and dependencies.

    Example:
        polyglot-ffi check
        polyglot-ffi check --check-deps
        polyglot-ffi check --lang ocaml
    """
    from polyglot_ffi.commands.check import check_project, display_check_results

    # Use local verbose flag OR global verbose flag (support both positions)
    verbose = verbose or ctx.obj.get("global_verbose", False)

    try:
        if lang is not None and lang.lower() not in ("ocaml", "python", "rust"):
            console.print(f"[red]Error:[/red] Unknown language '{escape(lang)}' for --lang")
            console.print("Choose one of: ocaml, python, rust")
            sys.exit(1)
        # --lang names the tools to look for, so it implies --check-deps
        results = check_project(
            check_deps=check_deps or lang is not None, lang=lang.lower() if lang else None
        )
        display_check_results(results)

        # Exit with error code if there are errors
        if results["errors"]:
            sys.exit(1)

    except Exception as e:
        from polyglot_ffi.utils.errors import PolyglotFFIError

        if isinstance(e, PolyglotFFIError):
            console.print(e.format_rich())
        else:
            console.print(f"[red]Error:[/red] {escape(str(e))}")
        if verbose:
            console.print_exception()
        sys.exit(1)


@cli.command()
@click.option(
    "--all", is_flag=True, help="Also remove build output (_build, the shared library, caches)"
)
@click.option("--dry-run", is_flag=True, help="Show what would be deleted")
@click.option("-y", "--yes", is_flag=True, help="Delete without asking for confirmation")
@click.option("-v", "--verbose", is_flag=True, help="Enable verbose output")
@click.pass_context
def clean(ctx: click.Context, all: bool, dry_run: bool, yes: bool, verbose: bool) -> None:
    """
    Clean generated files.

    Only files that polyglot-ffi generated are removed, from the output
    directories in polyglot.toml. The files are listed and you are asked to
    confirm, unless --yes is given.

    Example:
        polyglot-ffi clean
        polyglot-ffi clean --dry-run
        polyglot-ffi clean --all --yes
    """
    from polyglot_ffi.commands.clean import clean_project

    # Use local verbose flag OR global verbose flag (support both positions)
    verbose = verbose or ctx.obj.get("global_verbose", False)

    try:
        clean_project(
            all_files=all,
            dry_run=dry_run,
            confirm=None if yes else lambda question: click.confirm(question, default=False),
        )
    except click.Abort:
        raise
    except Exception as e:
        from polyglot_ffi.utils.errors import PolyglotFFIError

        if isinstance(e, PolyglotFFIError):
            console.print(e.format_rich())
        else:
            console.print(f"[red]Error:[/red] {escape(str(e))}")
        if verbose:
            console.print_exception()
        sys.exit(1)


def main(args: list[str] | None = None) -> None:
    """
    Entry point of the `polyglot-ffi` command and of `python -m polyglot_ffi`.

    click is run without its own exit handling, so that Ctrl-C ends with the
    conventional status 130 and an unexpected error is reported in one line.
    """
    try:
        # Without standalone mode click returns the exit code of --help and
        # --version, and raises its usage errors instead of printing them
        status = cli.main(args=args, prog_name="polyglot-ffi", obj={}, standalone_mode=False)
    except (KeyboardInterrupt, click.Abort) as e:
        # click turns Ctrl-C into Abort, keeping the interrupt as its cause. An
        # Abort without one is a prompt that was declined or got no answer.
        if isinstance(e, click.Abort) and not isinstance(e.__cause__, KeyboardInterrupt):
            click.echo("Aborted!", err=True)
            sys.exit(1)
        console.print("\n[yellow]Interrupted by user[/yellow]")
        sys.exit(130)
    except click.ClickException as e:
        e.show()
        sys.exit(e.exit_code)
    except OSError as e:
        if e.errno != errno.EPIPE:
            console.print(f"[red]Unexpected error:[/red] {escape(str(e))}")
            sys.exit(1)
        # The reader went away (`polyglot-ffi ... | head`): nothing left to say.
        # Point stdout elsewhere so that flushing it at exit cannot fail again.
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except (OSError, ValueError):  # stdout is not a real file
            pass
        sys.exit(1)
    except Exception as e:
        console.print(f"[red]Unexpected error:[/red] {escape(str(e))}")
        sys.exit(1)
    sys.exit(status if isinstance(status, int) else 0)


if __name__ == "__main__":
    main()
