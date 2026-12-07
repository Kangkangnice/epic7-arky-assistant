"""Terminal report errors never replace an already selected safety exception."""
import pytest

from auto_game_unified.core.runtime import PurchaseReceiptUnclear
from auto_game_unified.core.safety_reporting import preserve_terminal_error


def test_failed_report_keeps_original_exception_and_records_secondary_error():
    error = PurchaseReceiptUnclear("回执未明")
    cause = TimeoutError("capture")
    with pytest.raises(PurchaseReceiptUnclear) as caught:
        try:
            raise cause
        except TimeoutError as original:
            def fail():
                raise OSError("disk full")

            preserve_terminal_error(error, fail)
            raise error from original
    assert caught.value is error
    assert caught.value.__cause__ is cause
    assert "disk full" in caught.value.__notes__[0]


def test_successful_report_is_executed_once_without_changing_error():
    error = PurchaseReceiptUnclear("回执未明")
    seen: list[str] = []
    preserve_terminal_error(error, seen.append, "report")
    assert seen == ["report"]
    assert not getattr(error, "__notes__", [])
