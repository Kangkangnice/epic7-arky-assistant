"""购买旗帜：点击没反应时按公共口径补点。

## 语义沿革

- 2026-11-23（用户拍板删本机日期锁）：不再用本机零点猜「今天能不能买」，改为
  真的点一次购买、由游戏决定是否接受。
- 2026-12-09（用户拍板统一重试口径）：不再区分「不可逆购买只提交一次」。
  与其余动作一样：来源页仍在 ⇒ 同一坐标补点，最多 4 次；仍不进目标页才失败收工。
  购买弹窗还在只说明这一下没生效，不是「游戏明确拒绝」。

本用例钉住：弹出购买框后确实按公共口径点了 4 次，然后失败收工（不是收入耗尽）。
"""

from pathlib import Path
import unittest

import numpy as np
from PIL import Image

from auto_game_unified.core.runtime import PurchaseReceiptUnclear, Runtime
from auto_game_unified.games.epic7.arena import (
    ArenaRunner,
    ArenaState,
    ArenaStateMachine,
    build_templates,
)
from auto_game_unified.games.epic7.evidence.arena import REGIONS


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_arena"
TEMPLATES = ROOT / "games" / "epic7" / "templates"


class TicketExhaustionTests(unittest.TestCase):
    def test_purchase_retries_public_four_times_then_fails(self):
        # 一整帧都是「购买旗帜」弹窗：点购买后画面不变 ⇒ 这一下没生效，按公共口径补点。
        screen = np.asarray(
            Image.open(
                FIXTURES / "friendship_ticket_offer_live_20260826.png"
            ).convert("RGB")
        )[:1132, :1982]
        clicks: list[tuple[int, int]] = []
        elapsed = 0.0

        def sleep(seconds: float) -> None:
            nonlocal elapsed
            elapsed += seconds

        runtime = Runtime(lambda: screen, clicks.append, monotonic=lambda: elapsed)
        runner = ArenaRunner(
            ArenaStateMachine(
                build_templates(TEMPLATES), initial_state=ArenaState.BATTLE
            ),
            runtime,
            sleep=sleep,
        )

        # 四次补点后仍停在来源页 ⇒ 正常失败收工，不再按资源耗尽收尾。
        with self.assertRaises(RuntimeError) as caught:
            runner.run()
        self.assertNotIsInstance(caught.exception, PurchaseReceiptUnclear)
        self.assertFalse(runner.resource_exhausted)

        # 公共重试口径：确实点了购买按钮 4 次。
        left, top, width, height = REGIONS["ticket_purchase_button"]
        purchase_clicks = [
            point
            for point in clicks
            if left <= point[0] < left + width and top <= point[1] < top + height
        ]
        self.assertEqual(
            4, len(purchase_clicks), f"购买应按公共口径补点到 4 次，实际点击 {clicks}"
        )


if __name__ == "__main__":
    unittest.main()
