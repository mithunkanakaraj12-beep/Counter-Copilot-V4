"""Backend tests. Run from the repository root: ``python -m pytest tests``.

They run separately from ``contracts/v0_1``, whose modules are imported by name.
"""

import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


@pytest.fixture
def api(tmp_path):
    from tests.support import Api

    return Api(tmp_path)
