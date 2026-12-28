"""Compare complete test inventories against the reviewed #129 migration only."""
import collections
import json
from pathlib import Path
import sys

root = Path(sys.argv[1])

def normalize(node):
    return node.replace("\\", "/").removeprefix("auto_game_unified/")

def read(label):
    p = root / label
    ids = [normalize(n) for n in json.loads((p / "collected.json").read_text(encoding="utf-8"))]
    assert len(ids) == len(set(ids))
    rows = collections.defaultdict(collections.Counter)
    for line in (p / "reports.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        node = normalize(row.pop("node"))
        row.pop("seconds")
        # Absolute checkout path is identical in both rounds by construction.
        payload = json.dumps(row, ensure_ascii=False, sort_keys=True)
        # Only normalize environment-generated checkout/basetemp prefixes, not reason/outcome.
        payload = payload.replace(str(p).replace("\\", "\\\\"), "<round>").replace(str(p).replace("\\", "/"), "<round>")
        rows[node][payload] += 1
    return set(ids), rows

a, ar = read("01-A")
b, br = read("02-B")
removed = a - b
added = b - a

default_names = {
    "test_default_shop_drag_and_return_in_original_pixels",
    "test_default_daily_combo_in_original_pixels",
    "test_default_expedition_receipts_and_return_in_original_pixels",
    "test_default_repeat_battle_receipt_in_original_pixels",
    "test_default_story_battle_receipt_in_original_pixels",
    "test_default_tower_card_receipt_in_original_pixels",
    "test_default_moonlight_theater_owned_receipt_in_original_pixels",
    "test_default_achievement_claim_and_exit_in_original_pixels",
    "test_default_activity_manual_selector_in_original_pixels",
    "test_default_side_story_exhausted_closeout_in_original_pixels",
}
def valid_removed(node):
    path, fn = node.split("::", 1)
    name = fn.split("[", 1)[0]
    if path == "tests/test_default_raw_cutover_gate.py":
        if name in default_names:
            return fn.endswith("[pc]") or fn.endswith("[emulator]")
        if name == "test_archived_route_completes_receipts_and_return_in_original_pixels":
            parts = set(fn.split("[", 1)[1].rstrip("]").split("-"))
            return len(parts) == 2 and bool(parts & {"sanctuary", "worldboss"}) and bool(parts & {"pc", "emulator"})
    if path == "tests/test_shared_pc_business_replay.py":
        return (name == "test_craft_original_runs_from_lobby_through_receipt_and_returns"
                and set(fn.split("[",1)[1].rstrip("]").split("-")) in ({"none","pc"},{"none","emulator"}))
    return path == "tests/test_shared_pc_remaining_routes.py" and fn == "test_hero_synthesis_default_verified_empty_scan[emulator]"

# If paths differ, the report identifies them instead of silently weakening scope.
expected_add_names = {
    "test_local_original_gate_selection_follows_moved_business_contracts",
    "test_timing_coverage_counts_missing_or_invalid_seed_without_omitting_tests",
    "test_missing_timing_diagnostic_does_not_change_completion_inventory",
    "test_scope_is_exact_and_never_replaces_unqualified_matcher_tests",
    "test_exact_response_copy_isolation_changed_pixels_and_mask_bypass",
    "test_scripted_runtime_original_assets_and_lazy_copy_isolation",
    "test_craft_explicit_default_options_match_assembly",
}
changed_reports = [n for n in sorted(a & b) if ar[n] != br[n]]
payload = {"A": len(a), "B": len(b), "common": len(a & b),
           "removed": sorted(removed), "added": sorted(added),
           "common_report_changes": changed_reports,
           "A_report_rows": sum(sum(c.values()) for c in ar.values()),
           "B_report_rows": sum(sum(c.values()) for c in br.values())}
(root / "comparison.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(payload, ensure_ascii=False), flush=True)
assert len(a) == 8013
assert len(removed) == 27 and all(valid_removed(n) for n in removed)
assert not changed_reports
assert expected_add_names == {n.split("::", 1)[-1].split("[", 1)[0] for n in added}
# Exact additions, including the one fixture test:
assert len(added) == 7
assert len(b) == 7993
