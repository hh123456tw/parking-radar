"""以 node --test 執行真正的 static/app.js 行為測試，讓 CI 的 pytest 也會擋下前端回歸。"""

import shutil
import subprocess
from pathlib import Path

NODE_TEST = Path(__file__).parent / "frontend" / "app.test.mjs"


def test_frontend_behavior_under_node():
    node = shutil.which("node")
    assert node, "需要 node 22+ 才能執行前端行為測試"
    result = subprocess.run(
        [node, "--test", str(NODE_TEST)],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
