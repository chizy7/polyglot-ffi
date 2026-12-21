"""
Pytest configuration and fixtures.
"""

import os
from pathlib import Path

import pytest

# Keep console output on one line per message. The commands print through
# rich, which wraps at the terminal width, and where a line wraps depends on
# the length of the temporary paths in it. Those differ between machines, so
# without this a test that looks for a message passes on one platform and
# fails on another. rich reads COLUMNS when a console is created, which is
# when the command modules are imported, so it is set here, before any test
# imports them.
os.environ["COLUMNS"] = "1000"


@pytest.fixture
def fixtures_dir():
    """Return path to fixtures directory."""
    return Path(__file__).parent / "fixtures"


@pytest.fixture
def temp_project(tmp_path):
    """Create a temporary project directory."""
    return tmp_path
