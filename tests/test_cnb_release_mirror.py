"""CNB release mirror runs its real JavaScript offline regression from the Python gate."""

import shutil
import subprocess
from pathlib import Path


def test_cnb_release_mirror_node_mock_suite():
    root = Path(__file__).resolve().parents[1]
    node = shutil.which("node")
    assert node, "CNB release mirror regression requires Node.js 20 or newer."
    version = subprocess.run([node, "--version"], capture_output=True, text=True,
                             check=True, timeout=10)
    assert int(version.stdout.strip().removeprefix("v").split(".")[0]) >= 20
    result = subprocess.run(
        [node, str(root / "tools" / "tests" / "cnb_mirror_release.test.mjs")],
        cwd=root, capture_output=True, text=True, encoding="utf-8", check=False, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS: 19 isolated validations" in result.stdout
    assert "PASS: fixed repo" in result.stdout
