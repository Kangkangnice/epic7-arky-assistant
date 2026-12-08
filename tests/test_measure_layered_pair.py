from auto_game_unified.tools.measure_layered_pair import compare


def row(name, seconds, status="passed"):
    return {"key": ["route", name], "seconds": seconds, "status": status, "skip_reason": ""}


def report(side, cases):
    return {"side": side, "cases": cases, "exit_code": 0, "wall_seconds": 10}


def test_pair_separates_common_work_from_candidate_proof():
    old = [row("business", 8), row("visual", 2)]
    new = [row("business", 2), row("visual", 2), row("roi-proof", 3)]
    result = compare([report("original", old), report("candidate", new),
                      report("candidate", new), report("original", old)])
    assert result["status"] == "comparable"
    assert result["common_seconds_pairs"] == [[10, 4], [10, 4]]
    assert result["candidate_proof_seconds"] == [3, 3]
    assert result["common_median_saving_seconds"] == 6


def test_pair_fails_if_original_node_is_missing_or_extra_proof_fails():
    old = [row("business", 8)]
    new = [row("roi-proof", 3, "failure")]
    result = compare([report("original", old), report("candidate", new),
                      report("candidate", new), report("original", old)])
    assert result["status"] == "failed"
    assert result["missing_node_keys"] == [("route", "business")]
