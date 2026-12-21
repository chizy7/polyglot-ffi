"""
Watch command implementation.

Monitor source files and auto-regenerate bindings on changes.
"""

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.markup import escape
from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from polyglot_ffi.commands.generate import generate_jobs
from polyglot_ffi.core.config import PolyglotConfig
from polyglot_ffi.core.jobs import (
    CONFIG_FILE,
    DEFAULT_OUTPUT_DIR,
    GenerationJob,
    load_project_config,
    resolve_jobs,
    run_build,
)
from polyglot_ffi.utils.errors import PolyglotFFIError

console = Console()

# Directories below a watched directory that hold no sources
SKIPPED_DIRECTORIES = {"_build", "_opam", "node_modules", "__pycache__"}


def report_warnings(result: dict[str, Any]) -> None:
    """Print the warnings of a generation run, such as declarations that were skipped."""
    for warning in result.get("warnings", []):
        console.print(f"[yellow]Warning:[/yellow] {escape(warning)}")


class SourceFileHandler(FileSystemEventHandler):
    """Handler for source file changes.

    Accepts an optional debounce_seconds to control the debounce interval (default 0.5s)
    and an optional time_provider callable (defaults to time.time) to make testing
    deterministic without relying on wall-clock sleeps.

    A file counts as watched if it is in watched_files or if is_watched, when
    given, returns True for it. The second form covers files that did not
    exist when watching started.
    """

    def __init__(
        self,
        watched_files: set[Path],
        on_change_callback: Callable[[Path], None],
        debounce_seconds: float = 0.5,
        time_provider: Callable[[], float] | None = None,
        is_watched: Callable[[Path], bool] | None = None,
    ):
        super().__init__()
        self.watched_files = {f.resolve() for f in watched_files}
        self.on_change_callback = on_change_callback
        self.last_modified: dict[Path, float] = {}
        self.debounce_seconds = debounce_seconds
        # time_provider is a callable that returns current time in seconds.
        # Default to time.time for production; tests can inject a fake provider.
        self._time_provider = time_provider or time.time
        self._is_watched = is_watched
        # The version of each file the callback last ran for, and when it returned
        self._handled: dict[Path, tuple[int, int] | None] = {}
        self._finished: dict[Path, float] = {}

    def _handle(self, raw_path: str | bytes) -> None:
        if isinstance(raw_path, bytes):
            raw_path = raw_path.decode()
        file_path = Path(raw_path).resolve()

        # Check if this is a file we're watching
        watched = file_path in self.watched_files or (
            self._is_watched is not None and self._is_watched(file_path)
        )
        if not watched:
            return

        # Debounce. One save is often reported as several events, and those
        # that arrive while the callback runs (a build takes seconds) are
        # delivered when it returns. An event shortly after the callback
        # started or finished is the same save, unless the file has changed
        # since: an editor may create a file empty and write it a moment later.
        current_time = self._time_provider()
        signature = self._signature(file_path)
        same_version = signature is None or signature == self._handled.get(file_path)
        recent = (
            current_time - self.last_modified.get(file_path, 0) < self.debounce_seconds
            or current_time - self._finished.get(file_path, float("-inf")) < self.debounce_seconds
        )
        if recent and same_version:
            return

        self.last_modified[file_path] = current_time
        self._handled[file_path] = signature

        # Trigger callback
        try:
            self.on_change_callback(file_path)
        finally:
            self._finished[file_path] = self._time_provider()

    @staticmethod
    def _signature(path: Path) -> tuple[int, int] | None:
        """What tells one version of a file from the next, or None if it cannot be read."""
        try:
            stat = path.stat()
        except OSError:
            return None
        return stat.st_mtime_ns, stat.st_size

    def on_modified(self, event: FileSystemEvent) -> None:
        """Handle file modification events."""
        if not event.is_directory:
            self._handle(event.src_path)

    def on_created(self, event: FileSystemEvent) -> None:
        """Handle a file that appears, as when an editor writes a new file on save."""
        if not event.is_directory:
            self._handle(event.src_path)

    def on_moved(self, event: FileSystemEvent) -> None:
        """Handle a rename onto a watched file, as when an editor saves through a temp file."""
        if not event.is_directory and event.dest_path:
            self._handle(event.dest_path)


class Regenerator:
    """
    Decides what to regenerate when a file changes, and does it.

    The jobs come from the same function `generate` uses, so both commands
    write the same files. A change to polyglot.toml reloads the configuration
    and regenerates everything.
    """

    def __init__(
        self,
        project_dir: Path,
        paths: list[Path] | None = None,
        build: bool = False,
        verbose: bool = False,
    ):
        self.project_dir = project_dir
        self.config_path = (project_dir / CONFIG_FILE).resolve()
        self.explicit_files = [p for p in paths or [] if not p.is_dir()]
        self.directories = [p.resolve() for p in paths or [] if p.is_dir()]
        self.build = build
        self.verbose = verbose
        self.config: PolyglotConfig | None = None
        self.jobs: list[GenerationJob] = []
        # Files created in a watched directory after watching started
        self._added: list[Path] = []
        self.reload()

    def reload(self) -> None:
        """Read the configuration again and work out the jobs."""
        self.config = load_project_config(self.project_dir)
        sources = list(self.explicit_files)
        for directory in self.directories:
            sources.extend(p for p in sorted(directory.rglob("*.mli")) if self._is_source(p))
        sources.extend(self._added)
        # A file named twice (on its own and through its directory) is one source
        sources = list({source.resolve(): source for source in sources}.values())
        if sources:
            self.jobs = resolve_jobs(self.project_dir, source_file=sources, config=self.config)
        elif self.config is not None and not self.directories:
            self.jobs = resolve_jobs(self.project_dir, config=self.config)
        else:
            self.jobs = []

    def _is_source(self, path: Path) -> bool:
        """
        True for an .mli below a watched directory that is a source file.

        Build output and generated output are not: dune copies interfaces into
        _build, and regenerating from a copy would rewrite the bindings and
        start the next build.
        """
        if path.suffix != ".mli":
            return False
        for directory in self.directories:
            if directory in path.parents:
                inside = path.relative_to(directory).parts[:-1]
                if any(part in SKIPPED_DIRECTORIES or part.startswith(".") for part in inside):
                    return False
                outputs = {job.output_dir.resolve() for job in self.jobs}
                outputs.update(d.resolve() for d in self._output_dirs())
                return not any(out == path.parent or out in path.parents for out in outputs)
        return False

    def _output_dirs(self) -> list[Path]:
        if self.config is None:
            return [self.project_dir / DEFAULT_OUTPUT_DIR]
        return [self.project_dir / target.output_dir for target in self.config.targets]

    @property
    def watched_files(self) -> set[Path]:
        """Every source file that has a job, and the configuration file if there is one."""
        files = {job.source_file.resolve() for job in self.jobs}
        if self.config is not None:
            files.add(self.config_path)
        return files

    @property
    def watched_dirs(self) -> set[Path]:
        """The directories to observe (recursively for those named on the command line)."""
        return {f.parent for f in self.watched_files} | set(self.directories)

    def is_watched(self, path: Path) -> bool:
        """True for a file being watched, including a new .mli in a watched directory."""
        return path in self.watched_files or self._is_source(path)

    def jobs_for_change(self, path: Path) -> list[GenerationJob]:
        """The jobs to run after a file changed."""
        if path == self.config_path:
            self.reload()
            return list(self.jobs)
        if path not in {job.source_file.resolve() for job in self.jobs} and self._is_source(path):
            # A file added to a watched directory. Everything is generated
            # again, because a second module moves each into its own directory.
            self._added.append(path)
            try:
                self.reload()
            except Exception:
                self._added.remove(path)
                raise
            return list(self.jobs)
        return [job for job in self.jobs if job.source_file.resolve() == path]

    def regenerate(self, path: Path) -> list[dict[str, Any]]:
        """Regenerate after a change to a file. Returns one result per job."""
        return generate_jobs(
            self.jobs_for_change(path), dry_run=False, force=False, verbose=self.verbose
        )

    def run_builds(self, results: list[dict[str, Any]]) -> list[tuple[bool, str]]:
        """Build each output directory that was regenerated."""
        command = self.config.build.build_command if self.config else None
        outcomes = []
        for output_dir in dict.fromkeys(result["output_dir"] for result in results):
            outcomes.append(run_build(Path(output_dir), command, quiet=not self.verbose))
            if command:
                break  # a custom command builds the whole project once
        return outcomes


def watch_files(
    paths: list[Path],
    build: bool = False,
    verbose: bool = False,
) -> None:
    """
    Watch source files and regenerate bindings on changes.

    Args:
        paths: List of paths to watch (files or directories)
        build: Whether to run build after regeneration
        verbose: Enable verbose output
    """
    try:
        regenerator = Regenerator(Path.cwd(), [Path(p) for p in paths], build, verbose)
    except PolyglotFFIError as e:
        console.print(e.format_rich())
        raise SystemExit(1) from None

    if not regenerator.watched_files and not regenerator.directories:
        console.print("[yellow]No files to watch[/yellow]")
        console.print("Either:")
        console.print("  1. Create a polyglot.toml configuration")
        console.print("  2. Provide paths: polyglot-ffi watch src/*.mli")
        raise SystemExit(1)

    # Statistics
    stats: dict[str, Any] = {
        "regenerations": 0,
        "successes": 0,
        "failures": 0,
        "last_change": None,
        "last_file": None,
    }

    def on_file_change(file_path: Path) -> None:
        """Handle file change event."""
        stats["last_change"] = time.strftime("%H:%M:%S")
        stats["last_file"] = str(file_path.name)

        console.print(f"\n[yellow]Change detected:[/yellow] {escape(file_path.name)}")
        console.print("[dim]Regenerating bindings...[/dim]")

        try:
            results = regenerator.regenerate(file_path)
            # The set of files may have changed with the configuration
            event_handler.watched_files = regenerator.watched_files
            subscribe()

            stats["regenerations"] += 1
            stats["successes"] += 1

            file_count = sum(len(result["files"]) for result in results)
            console.print(f"[green]✓[/green] Regenerated {file_count} file(s)")
            for result in results:
                report_warnings(result)

            if build:
                console.print("[dim]Running build...[/dim]")
                for succeeded, detail in regenerator.run_builds(results):
                    if succeeded:
                        console.print(f"[green]✓[/green] Build successful: {escape(detail)}")
                    else:
                        console.print(f"[red]✗[/red] Build failed: {escape(detail)}")

        except PolyglotFFIError as e:
            stats["regenerations"] += 1
            stats["failures"] += 1
            console.print(e.format_rich())
        except Exception as e:
            stats["regenerations"] += 1
            stats["failures"] += 1
            console.print(f"[red]✗[/red] Generation failed: {escape(str(e))}")

    # Create file system observer
    event_handler = SourceFileHandler(
        regenerator.watched_files, on_file_change, is_watched=regenerator.is_watched
    )
    observer = Observer()

    # Watch the directories containing the files, and those named on the
    # command line with everything below them. Called again after each
    # regeneration, because a new configuration can name other directories.
    subscriptions: dict[Path, Any] = {}

    def subscribe() -> None:
        wanted = regenerator.watched_dirs
        for directory in set(subscriptions) - wanted:
            observer.unschedule(subscriptions.pop(directory))
        for directory in wanted - set(subscriptions):
            if directory.is_dir():
                subscriptions[directory] = observer.schedule(
                    event_handler, str(directory), recursive=directory in regenerator.directories
                )

    subscribe()

    # Start watching
    observer.start()

    # Display initial status
    console.print("\n[bold green]Watch mode started[/bold green]")
    console.print(f"Watching {len(regenerator.watched_files)} file(s):\n")
    for file in sorted(regenerator.watched_files):
        console.print(f"  [cyan]→[/cyan] {escape(str(file))}")
    for directory in sorted(regenerator.directories):
        console.print(f"  [cyan]→[/cyan] {escape(str(directory))}/**/*.mli")

    console.print("\n[dim]Press Ctrl+C to stop[/dim]\n")

    # Keep running and display live stats
    try:
        while True:
            time.sleep(1)

    except KeyboardInterrupt:
        observer.stop()
        console.print("\n[yellow]Stopping watch mode...[/yellow]")

    observer.join()

    # Display final statistics
    console.print("\n[bold]Watch Statistics:[/bold]")
    console.print(f"  Total regenerations: {stats['regenerations']}")
    console.print(f"  [green]Successes:[/green] {stats['successes']}")
    console.print(f"  [red]Failures:[/red] {stats['failures']}")
    console.print("\n[green]✓[/green] Watch mode stopped")
