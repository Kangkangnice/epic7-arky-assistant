from auto_game_unified.tools import check_emulator_upstream as review


def test_upstream_changes_are_review_candidates(monkeypatch):
    monkeypatch.setattr(review, "SOURCES", (("owner/repo", "main", "file.py", "a" * 40),))
    monkeypatch.setattr(review, "_get_json", lambda path: {"sha": "b" * 40})
    lines, failed = review.inspect_sources()
    assert not failed
    assert "待审核：" in "\n".join(lines)
    assert "b" * 40 in "\n".join(lines)


def test_upstream_same_file_is_unchanged(monkeypatch):
    monkeypatch.setattr(review, "SOURCES", (("owner/repo", "main", "file.py", "a" * 40),))
    monkeypatch.setattr(review, "_get_json", lambda path: {"sha": "a" * 40})
    lines, failed = review.inspect_sources()
    assert not failed
    assert "无变化：" in "\n".join(lines)


def test_upstream_failure_not_treated_as_unchanged(monkeypatch):
    monkeypatch.setattr(review, "SOURCES", (("owner/repo", "main", "file.py", "a" * 40),))
    def fail(path):
        raise OSError("network")
    monkeypatch.setattr(review, "_get_json", fail)
    lines, failed = review.inspect_sources()
    assert failed
    assert "检查失败" in "\n".join(lines)
