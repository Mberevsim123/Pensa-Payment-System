import math
import warnings
from pathlib import Path

import joblib
from flask import current_app
from sklearn.exceptions import InconsistentVersionWarning

FEATURE_NAMES = ["has_reference", "alert_amount_match", "trusted_record_exists", "record_amount_match", "record_confirmed", "ussd_risk", "malformed", "repeated_reference", "missing_sender"]


class ModelUnavailable(ValueError):
    """The configured local artifact cannot produce a usable fraud probability."""


def score(vector):
    # Artifacts must be locally controlled: joblib loading can execute code.
    try:
        path = Path(current_app.config["MODEL_PATH"])
        if not path.is_file():
            return None, None
        fingerprint = (str(path.resolve()), path.stat().st_mtime_ns, path.stat().st_size)
        cached = current_app.extensions.get("fraud_model")
        if cached is None or cached[0] != fingerprint:
            with warnings.catch_warnings():
                warnings.simplefilter("error", InconsistentVersionWarning)
                payload = joblib.load(path)
            if payload["features"] != FEATURE_NAMES:
                raise ValueError("Model feature schema mismatch")
            version = payload["version"]
            if not isinstance(version, str) or not 1 <= len(version) <= 80:
                raise ValueError("Invalid model version")
            if set(payload["model"].classes_) != {0, 1}:
                raise ValueError("Model must predict binary fraud labels")
            current_app.extensions["fraud_model"] = (fingerprint, payload)
        payload = current_app.extensions["fraud_model"][1]
        if current_app.config["APP_ENV"] == "production" and payload["version"].endswith("-synthetic"):
            return None, None
        classes = list(payload["model"].classes_)
        probability = float(payload["model"].predict_proba([vector])[0][classes.index(1)])
        if not math.isfinite(probability) or not 0 <= probability <= 1:
            raise ValueError("Invalid fraud probability")
        return probability, payload["version"]
    except Exception as exc:
        # Corrupt/incompatible artifacts must never authorize a payment or crash a check.
        current_app.logger.exception("Fraud model unavailable")
        raise ModelUnavailable("Fraud model unavailable") from exc
