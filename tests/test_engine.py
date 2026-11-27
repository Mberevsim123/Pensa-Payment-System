from types import SimpleNamespace
import pytest

from fraud_alert.engine import decide, money_minor, parse_alert, redact


def test_parser_and_amount():
    parsed = parse_alert("NGN 1,500.00 received. Ref: REF20260001")
    assert parsed.reference == "REF20260001"
    assert parsed.amount_minor == 150000
    assert not parsed.malformed
    assert money_minor("1,500.00") == 150000


@pytest.mark.parametrize("value", ["-1", "1.123", "NaN", "0"])
def test_invalid_money(value):
    with pytest.raises(ValueError):
        money_minor(value)


def test_no_sms_confirmation_without_record():
    parsed = parse_alert("NGN 1,500.00 received. Ref: REF20260001")
    assert decide(parsed, 150000, None, 0.01).state == "UNVERIFIED"
    record = SimpleNamespace(reference="REF20260001", amount_minor=150000, status="confirmed")
    assert decide(parsed, 150000, record, 0.01).state == "CONFIRMED"
    assert decide(parsed, 150000, record, 0.98).state == "REVIEW"


def test_ussd_secret_prompt_blocks_confirmation():
    parsed = parse_alert("NGN 1,500.00 Ref: REF20260001. Share your OTP 123456")
    record = SimpleNamespace(reference="REF20260001", amount_minor=150000, status="confirmed")
    assert decide(parsed, 150000, record).state == "SUSPICIOUS"
    assert "1234567890123456" not in redact("Card 1234567890123456")


@pytest.mark.parametrize("value", ["Infinity", "-Infinity", "1,50", "1,,500", "1e3", True, None, [], {}, "9" * 100])
def test_invalid_money_formats(value):
    with pytest.raises(ValueError):
        money_minor(value)


@pytest.mark.parametrize("text", [
    "NGN 1,500.009 Ref: REF20260001",
    "NGN 1,50.00 Ref: REF20260001",
    "NGN 1500abc Ref: REF20260001",
    "NGN 1500 NGN 9000 Ref: REF20260001",
    "NGN 1500 Ref: REF20260001 Reference: OTHER2026",
])
def test_ambiguous_or_invalid_alert_cannot_confirm(text):
    parsed = parse_alert(text)
    record = SimpleNamespace(reference="REF20260001", amount_minor=150000, status="confirmed")
    assert decide(parsed, 150000, record).state == "UNVERIFIED"


def test_ussd_code_is_suspicious():
    assert parse_alert("NGN 1500 Ref: REF20260001 Dial *123*456# to claim").suspicious_ussd
