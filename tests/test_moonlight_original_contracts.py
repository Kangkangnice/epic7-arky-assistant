"""Real native frames fix the route's recognition, physical input and reward authorization contract."""
import json
from dataclasses import asdict
from enum import Enum
from hashlib import sha256
from pathlib import Path

import cv2
import pytest

from auto_game_unified.core.frame_geometry import require_render_frame
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7.moonlight_theater import MoonlightStateMachine
from auto_game_unified.games.epic7.template_paths import resolve_template_dir

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
TEMPLATES = ROOT / "games" / "epic7" / "templates"


def _normal(value):
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {k: _normal(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_normal(v) for v in value]
    return value


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_native_moonlight_page_action_receipt_contract(backend):
    cases = json.loads((FIXTURES / "epic7_moonlight_theater/original_expectations.json").read_text(encoding="utf-8"))
    cases = {k.split("/",1)[1]:v for k,v in cases.items() if k.startswith(backend + "/")}
    assert len(cases) == 27
    with matching_backend(backend):
        templates = resolve_template_dir(TEMPLATES,backend) / "moonlight_theater"
        for name, expected in cases.items():
            screen = cv2.cvtColor(cv2.imread(str(FIXTURES/name)),cv2.COLOR_BGR2RGB)
            require_render_frame(screen)
            assert sha256(screen.tobytes()).hexdigest() == expected["sha256_pixels"],name
            machine = MoonlightStateMachine(templates,clock=lambda:100.)
            for key, want in expected["all_anchors"].items():
                hit = machine._locate(screen,key)
                assert (hit is None) == (want is None),(name,key)
                if hit is not None:
                    assert list(hit.center) == want["center"],(name,key)
                    assert hit.score == pytest.approx(want["score"],abs=1e-5),(name,key)
                    assert hit.scale == pytest.approx(want["scale"],abs=1e-6),(name,key)
            assert _normal(machine.observe_page(screen)) == expected["page"],name
            assert machine._orange_pixels(screen) == expected["orange"],name
            assert _normal(machine._episode_done_report(screen)) == expected["episode_done"],name
            assert machine._looks_like_story_dark_frame(screen) == expected["dark_frame"],name
            assert machine._story_fingerprint(screen) == expected["story_hash"],name
            assert machine._poster_fingerprint(screen) == expected["poster_hash"],name
            assert _normal(asdict(machine.observe_battle(screen,None))) == expected["battle"],name
            for scenario in ("fresh","claim_pending","claim_dismiss_pending"):
                probe = MoonlightStateMachine(machine.templates,clock=lambda:100.)
                if scenario != "fresh":
                    probe._claim_sent_at = 95.
                    probe._claim_dismiss_sent = scenario == "claim_dismiss_pending"
                try:
                    action = probe.next_action(screen)
                    action = asdict(action) if action is not None else None
                except Exception as error:
                    action = {"error":type(error).__name__,"message":str(error)}
                result = dict(action=action,state=probe.state,watched=probe.watched_current,
                              claimed=probe.claimed_current,must_leave=probe.must_leave,
                              completed=probe.completed_cycles,ticket_exhausted=probe._tickets_exhausted,
                              claim_sent=probe._claim_sent_at,claim_dismiss_sent=probe._claim_dismiss_sent,
                              confirmed_page=probe._confirmed_page)
                assert _normal(result) == expected[scenario],(name,scenario)
