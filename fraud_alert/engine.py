import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

AMOUNT_RE = re.compile(r"(?:₦|\bNGN)\s*([^\s;:!?()]+)", re.I)
MONEY_RE = re.compile(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]{1,2})?")
REFERENCE_RE = re.compile(r"\b(?:ref(?:erence)?|transaction\s*(?:id|ref))\s*[:#-]?\s*([A-Z0-9][A-Z0-9_-]{3,79})\b", re.I)
SECRET_RE = re.compile(r"\b(?:\d[ -]?){10,19}\b")
SUSPICIOUS_RE = re.compile(r"\b(?:pin|otp|password|secret\s*code|dial\s*\*|share\s*your|confirm\s*your\s*code)\b", re.I)


def money_minor(value):
    if not isinstance(value, (str, int, float, Decimal)) or isinstance(value, bool):
        raise ValueError("Invalid amount")
    text = str(value).strip()
    if len(text) > 32 or not MONEY_RE.fullmatch(text):
        raise ValueError("Amount must be positive with at most two decimal places")
    try:
        d = Decimal(text.replace(",", ""))
        if not d.is_finite() or d <= 0 or d > Decimal("999999999999.99"):
            raise ValueError("Amount is outside the supported range")
        return int(d * 100)
    except (InvalidOperation, TypeError) as exc:
        raise ValueError("Invalid amount") from exc


def redact(text):
    text = SECRET_RE.sub("[REDACTED_NUMBER]", text)
    text = re.sub(r"(?i)\b(pin|otp|password)\s*[:=]?\s*[A-Z0-9]{3,12}\b", r"\1 [REDACTED]", text)
    return text[:2000]


@dataclass(frozen=True)
class ParsedAlert:
    reference: str | None
    amount_minor: int | None
    suspicious_ussd: bool
    malformed: bool


def parse_alert(message):
    if not isinstance(message, str) or not message.strip() or len(message) > 2000:
        raise ValueError("Alert text must contain 1 to 2000 characters")
    amounts = list(AMOUNT_RE.finditer(message))
    references = list(REFERENCE_RE.finditer(message))
    amount_match = amounts[0] if len(amounts) == 1 else None
    ref_match = references[0] if len(references) == 1 else None
    amount = None
    if amount_match:
        try:
            amount = money_minor(amount_match.group(1).removesuffix("."))
        except ValueError:
            pass
    reference = ref_match.group(1).upper() if ref_match else None
    ussd = bool(SUSPICIOUS_RE.search(message) or re.search(r"\*[0-9][0-9*]*#", message))
    return ParsedAlert(reference, amount, ussd, not bool(reference and amount))


@dataclass(frozen=True)
class Decision:
    state: str
    reason: str
    reference_match: bool
    amount_match: bool


def decide(parsed, expected_minor, transaction, risk_score=None, threshold=0.75):
    if parsed.suspicious_ussd:
        return Decision("SUSPICIOUS", "Possible USSD social engineering. Do not share a PIN or OTP; contact the bank directly.", False, False)
    if parsed.malformed:
        return Decision("UNVERIFIED", "The alert has no usable amount or reference. Verify through an official bank channel.", False, False)
    if parsed.amount_minor != expected_minor:
        return Decision("SUSPICIOUS", "The alert amount differs from the expected amount.", False, False)
    if transaction is None:
        return Decision("UNVERIFIED", "No matching trusted transaction record. Do not release goods until confirmed by the bank.", False, False)
    reference_match = transaction.reference == parsed.reference
    amount_match = transaction.amount_minor == expected_minor
    if not reference_match or not amount_match or transaction.status != "confirmed":
        return Decision("SUSPICIOUS", "Transaction reference, amount or settlement status does not match the trusted record.", reference_match, amount_match)
    if risk_score is not None and risk_score >= threshold:
        return Decision("REVIEW", "The trusted record matches, but fraud indicators require manual review before release.", True, True)
    return Decision("CONFIRMED", "Reference and amount match a confirmed trusted transaction record.", True, True)


def features(parsed, expected_minor, transaction, duplicate=False, sender=""):
    return [
        int(bool(parsed.reference)),
        int(parsed.amount_minor == expected_minor),
        int(transaction is not None),
        int(bool(transaction and transaction.amount_minor == expected_minor)),
        int(bool(transaction and transaction.status == "confirmed")),
        int(parsed.suspicious_ussd),
        int(parsed.malformed),
        int(duplicate),
        int(not bool(sender.strip())),
    ]
