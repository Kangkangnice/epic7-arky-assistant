import ast
from dataclasses import fields, is_dataclass
from importlib import import_module

from auto_game_unified.core.visual_evidence import VisualKind
from auto_game_unified.games.epic7 import community_pages
from auto_game_unified.tools.visual_control_catalog import ROOT, control_catalog


TEMPLATE_ROOT = ROOT / "games" / "epic7" / "templates"


def test_epic7_template_fields_and_community_anchors_are_classified():
    routes, _ = control_catalog(TEMPLATE_ROOT)
    unclassified = []
    for route, kinds in routes.items():
        unclassified.extend(f"{route}.{key}" for key, kind in kinds.items() if kind is VisualKind.NATIVE)
        if route in ("global_popups", "relationship_unlock"):
            # Those dataclasses use generic names such as title and close; the
            # catalog collects the independently named assets used by their loaders.
            continue
        module = import_module(f"auto_game_unified.games.epic7.{route}")
        for name, value in vars(module).items():
            if not (name.endswith("Templates") and is_dataclass(value)
                    and value.__module__ == module.__name__):
                continue
            keys = {f.name for f in fields(value) if "ndarray" in str(f.type)}
            # Glyph dictionaries classify one numeric readout, not every digit.
            unclassified.extend(f"{route}.{key}" for key in keys - kinds.keys())
    for anchors in (
        community_pages.ANCHORS, community_pages.TASK_BUTTON_ANCHORS,
        community_pages.CARD_LIKE_ANCHORS, community_pages.FEED_ICON_ANCHORS,
        community_pages.SIGNIN_CLAIM_ANCHORS,
    ):
        unclassified.extend(
            f"community_pages.{anchor.name}" for anchor in anchors
            if anchor.name not in routes["community_pages"]
        )
    assert sorted(unclassified) == []


def test_known_controls_are_classified_using_their_actual_cues():
    routes, _ = control_catalog(TEMPLATE_ROOT)
    assert routes["expedition"]["result_confirm"] is VisualKind.TEXT
    assert routes["repeat"]["results_confirm"] is VisualKind.COMPOSITE
    assert routes["world_boss"]["level_reward_confirm"] is VisualKind.TEXT
    assert routes["side_story"]["scene_next_arrow"] is VisualKind.ICON
    assert routes["side_story"]["countdown_ended"] is VisualKind.ICON
    assert routes["side_story"]["period_countdown"] is VisualKind.NUMERIC
    assert routes["tower"]["stamina_confirm"] is routes["story"]["stamina_confirm"]
    navigation = routes["navigation"]
    for key in ("activity_more_row_label", "activity_web_entry_label"):
        assert navigation[key] is VisualKind.TEXT
    for key in ("activity_more_selected_arrow", "activity_web_entry_fold_arrow",
                "activity_web_entry_expanded_arrow"):
        assert navigation[key] is VisualKind.STATE


def test_global_popup_loader_templates_are_classified():
    routes, _ = control_catalog(TEMPLATE_ROOT)
    for route in ("global_popups", "relationship_unlock"):
        source = ROOT / "games" / "epic7" / f"{route}.py"
        tree = ast.parse(source.read_text(encoding="utf-8-sig"))
        keys = {
            node.right.value.removesuffix(".png")
            for node in ast.walk(tree)
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div)
            and isinstance(node.right, ast.Constant) and isinstance(node.right.value, str)
            and node.right.value.endswith(".png")
        }
        assert keys <= routes[route].keys()
