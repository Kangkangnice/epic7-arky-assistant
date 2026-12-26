# Shop refresh template sources

- Page, button and popup structure templates were cropped from current simulator fixtures captured on 2026-08-30.
- `covenant_candidate.png` and `mystic_candidate.png` originated from the open-source `Solunium/Epic-Seven-E7-Secret-Shop-Refresh` project.
- `mystic_candidate.png` is now verified against `mystic_row_live_20260831.png` from the current client (score 0.966). `mystic_price_current.png` is cropped from the current-client `mystic_purchase_confirm_live_20260831.png` fixture and proves the 280,000 gold price.
- `sold_out_0_of_1_current.png` is cropped from `mystic_purchased_row_live_20260831.png`. It marks the real post-purchase `0/1` slot as unavailable even though the dimmed purchase button remains visually present.
- `covenant_candidate.png` is verified against `covenant_row_live_20260831.png` from the current client (score 0.9815). `covenant_price_current.png` is cropped from `covenant_purchase_confirm_live_20260831.png` and proves the 184,000 gold price. `covenant_purchased_row_live_20260831.png` verifies the shared `0/1` sold-state evidence.
- Both target transactions now have current-client row, price and sold-state fixtures, so `LIVE_TRANSACTIONS_VERIFIED` is enabled. Any later template replacement must preserve these regression tests before live spending remains allowed.

- `shelf_divider.png` 为 2026-12-25 从原图归档 `shop_scroll_top_live_20260914_a` 的 (996,346) 处裁剪出的货架横向分隔纹（宽 17、高 161 原像素，无商品名/图标/购买文字）。该素材现仅用于离线货架几何诊断（`tools/shop_shelf_geometry.py` 与 `tools/shop_shelf_review.py`），不参与正常生产滚动判据；已对 PC/模拟器顶底、独立货架与遮挡合成反例回归。
