import os
import re
import subprocess
import sys

import tempmailcheck

PACKAGE_DIR = os.path.dirname(tempmailcheck.__file__)
PYPROJECT = os.path.join(os.path.dirname(os.path.dirname(__file__)), "pyproject.toml")

BLOCK_DJANGO = """
import sys
sys.modules["django"] = None  # make "import django" fail
import tempmailcheck
from tempmailcheck import TempMailCheck, is_allowed
assert "django" not in [m.split(".")[0] for m in sys.modules if sys.modules[m] is not None]
try:
    import tempmailcheck.django
except ImportError as exc:
    print(exc)
else:
    raise SystemExit("tempmailcheck.django imported without Django")
"""


def test_core_imports_without_django():
    env = dict(os.environ, PYTHONPATH=os.path.dirname(PACKAGE_DIR))
    out = subprocess.run(
        [sys.executable, "-c", BLOCK_DJANGO], env=env, capture_output=True, text=True, timeout=60
    )
    assert out.returncode == 0, out.stderr
    assert "pip install tempmailcheck[django]" in out.stdout


def test_py_typed_marker_ships():
    assert os.path.isfile(os.path.join(PACKAGE_DIR, "py.typed"))


def test_version_matches_pyproject():
    if not os.path.isfile(PYPROJECT):  # running from an installed copy of the tests
        return
    with open(PYPROJECT, encoding="utf-8") as fh:
        match = re.search(r'^version = "([^"]+)"', fh.read(), re.M)
    assert match and match.group(1) == tempmailcheck.__version__


def test_public_api():
    for name in tempmailcheck.__all__:
        assert hasattr(tempmailcheck, name), name
