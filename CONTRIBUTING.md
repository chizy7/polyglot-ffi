# Contributing to Polyglot FFI

Thank you for your interest in contributing!

## Development Setup

```bash
# Clone the repository
git clone https://github.com/chizy7/polyglot-ffi
cd polyglot-ffi

# Create virtual environment
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install in development mode
pip install -e ".[dev]"

# Verify installation
polyglot-ffi --version
pytest tests/ -v
```

## Optional Dependencies

If you want to test the generated OCaml bindings (for integration tests):

```bash
# Install OCaml and required libraries
opam install dune ctypes ctypes-foreign
```

**Note:** This is only needed for running integration tests that compile generated bindings. Unit tests don't require OCaml.

## Development Workflow

1. **Create a branch** for your feature/fix
2. **Write tests** first (TDD recommended)
3. **Implement** your changes
4. **Run tests** to ensure they pass
5. **Format code** with black
6. **Lint code** with ruff
7. **Submit PR** with description

### Running Tests

```bash
# All tests
pytest tests/ -v

# Specific test file
pytest tests/unit/test_parser.py -v

# With coverage
pytest tests/ --cov=polyglot_ffi --cov-report=html

# View coverage
open htmlcov/index.html
```

### Code Quality

```bash
# Format code
black src/ tests/

# Lint code
ruff check src/ tests/

# Type check
mypy src/
```

## Project Structure

```
polyglot-ffi/
├── src/polyglot_ffi/   # Main package
│   ├── parsers/        # Language parsers
│   ├── ir/             # Intermediate representation
│   ├── generators/     # Code generators
│   ├── commands/       # CLI commands
│   ├── cli/            # CLI interface
│   └── utils/          # Utilities
├── tests/              # Test suite
│   ├── unit/           # Unit tests
│   └── integration/    # Integration tests
├── docs/               # Documentation
└── examples/           # Example projects
```

## Adding Features

### Adding a New Type

1. Update `src/polyglot_ffi/ir/types.py`
2. Update parser in `src/polyglot_ffi/parsers/ocaml.py`
3. Update generators to handle new type
4. Add tests
5. Update documentation

### Adding a New Generator

1. Create `src/polyglot_ffi/generators/rust_gen.py`
2. Implement `generate()` method
3. Register in `__init__.py`
4. Add tests in `tests/unit/test_generators.py`
5. Update documentation

## Code Style

- Follow PEP 8
- Use type hints
- Write docstrings for public APIs
- Keep functions small and focused
- Prefer composition over inheritance

## Testing Guidelines

- **Unit tests**: Test individual components
- **Integration tests**: Test end-to-end workflows
- **Aim for 70%+ coverage**
- Use fixtures for complex test data
- Mock external dependencies

## Pull Request Process

1. Update documentation
2. Add/update tests
3. Ensure all tests pass
4. Update CHANGELOG.md
5. Sign your commits (see below)
6. Create PR with clear description, using the PR template
7. Address review feedback

### Signed Commits

The `master` branch only accepts commits with a verified signature, so a PR with unsigned commits cannot be merged as is.

Set up signing in your clone, using a key of your own. If you don't have one, create it first (`ssh-keygen -t ed25519`), then point Git at its public key:

```bash
# Run inside your clone. This signs with an SSH key; a GPG key also works.
git config gpg.format ssh
git config user.signingkey /path/to/your/key.pub
git config commit.gpgsign true
```

These settings apply to this repository only. Add `--global` if you want to sign commits everywhere.

Then add the same public key to your GitHub account as a **signing key** (not only as an authentication key). See GitHub's guide on [signing commits](https://docs.github.com/en/authentication/managing-commit-signature-verification/signing-commits).

If you have already pushed unsigned commits, replace them with one signed commit. PRs are squash-merged, so nothing is lost, and this keeps every change on your branch, including any made while merging `master`:

```bash
git fetch https://github.com/chizy7/polyglot-ffi master
git reset --soft "$(git merge-base HEAD FETCH_HEAD)"
git commit -S -m "fix(parser): describe your change"
git push --force-with-lease
```

### PR Titles

PRs are squash-merged, so the PR title becomes the commit message. Use the conventional style the history follows, e.g. `fix(parser): ...`, `feat(cli): ...`, `docs: ...`, `chore: ...`.

## Reporting Issues

- Use GitHub Issues
- Provide minimal reproducible example
- Include version information
- Describe expected vs actual behavior

## License

By contributing, you agree that your contributions will be licensed under the MIT License.
