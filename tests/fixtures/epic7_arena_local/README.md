# Arena local evidence

These are authentic, single, unscaled RGB crops. They are not game render
frames, cannot be passed to capture/runtime, and do not reconstruct an original
screen. Full gameplay-state and action verification is deliberately separate
from local recognition. Source files remain recoverable from commit
`42736e63b4ec06db51136dca758a56953d83ca02` in Git history.

| Source SHA-256 | Crop | Source rectangle (x, y, width, height) |
| --- | --- | --- |
| ccf305312f68c08fe45899c5a09e8cb322dc976ef5465722cb13e6105fcec6c5 | victory_banner.png | 650, 340, 650, 140 |
| same | rating.png | 900, 625, 130, 120 |
| same | confirm.png | 1500, 930, 419, 202 |
| cb8adc11077b928fd33ef305e4b37301d27159ab51b4bf539ee5f59fedb3c7cc | pc_vs_arrow.png | 880, 760, 280, 170 |
| same | pc_vs_confirm.png | 730, 930, 520, 202 |

The first source is an emulator victory receipt showing VICTORY, score gain,
and the enabled confirm control. The victory/rating crops include surrounding
source pixels instead of duplicating the exact production template. The
confirmation crop is one pixel narrower
than the current search rectangle; this does not remove any control pixels.
The second source is PC pre-battle VS/bronze confirmation with an actual green
arrow and enabled button. Its local observations use the same HSV filters and
smooth fallback as the runtime. It does not establish a native full-frame
pre-battle capture. Current authentic original PC rank confirmation provides
full integration verification of that same detector, including both anchor
and enabled-button rejection. Controlled dispatch tests explicitly consume
the measured local observations without creating a synthetic full screen.
