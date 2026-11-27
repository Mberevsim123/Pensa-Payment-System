"""Identity matching and money-movement eligibility, independent of providers."""
from __future__ import annotations

import unicodedata

from app.core.config import settings
from app.modules.identity.models import KycStatus, Pensioner
from app.modules.kyc.models import VerificationStatus
from app.providers.kyc import IdentityClaims, IdentityEvidence


def normalized_name(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value).casefold()
    return "".join(c for c in decomposed if c.isalnum())


def match_identity(evidence: IdentityEvidence, claims: IdentityClaims) -> tuple[VerificationStatus, tuple]:
    if not evidence.found:
        return VerificationStatus.REJECTED, (False, False, False)
    if evidence.record:
        record = evidence.record
        matches = (normalized_name(record.first_name) == normalized_name(claims.first_name),
                   normalized_name(record.last_name) == normalized_name(claims.last_name),
                   record.date_of_birth == claims.date_of_birth)
    else:
        matches = (
            evidence.first_name_match is True and evidence.first_name_confidence is not None
            and evidence.first_name_confidence >= settings.kyc_match_threshold,
            evidence.last_name_match is True and evidence.last_name_confidence is not None
            and evidence.last_name_confidence >= settings.kyc_match_threshold,
            evidence.date_of_birth_match,
        )
    if any(m is False for m in matches):
        return VerificationStatus.REJECTED, matches
    if all(m is True for m in matches):
        return VerificationStatus.VERIFIED, matches
    return VerificationStatus.REVIEW_REQUIRED, matches


def has_verified_kyc(pensioner: Pensioner) -> bool:
    if pensioner.kyc_status != KycStatus.VERIFIED:
        return False
    return not settings.is_production or (
        pensioner.kyc_provider == "dojah" and pensioner.kyc_environment == "production"
    )
