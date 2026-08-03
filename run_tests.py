"""Run the Python test suite.

    python run_tests.py            # everything under tests/
    python run_tests.py -k ranker  # any pytest args are forwarded

Equivalent to `python -m pytest tests/`; it exists so there is one obvious
entry point next to the other `python -m src.*` commands in the README.
Configuration (testpaths, cache location) lives in pytest.ini, and the
temp-root guard for environments with an unwritable system temp lives in
tests/conftest.py.
"""

import sys

import pytest

if __name__ == "__main__":
    sys.exit(pytest.main(sys.argv[1:]))
