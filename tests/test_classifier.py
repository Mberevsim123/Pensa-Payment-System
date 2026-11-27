import joblib
import pytest

from fraud_alert.classifier import FEATURE_NAMES, ModelUnavailable, score


class ExampleModel:
    def __init__(self, classes=(0, 1), probabilities=(0.9, 0.1)):
        self.classes_ = classes
        self.probabilities = probabilities

    def predict_proba(self, vectors):
        return [self.probabilities]


def save_model(app, tmp_path, model, version="test-trained", features=FEATURE_NAMES):
    path = tmp_path / "model.joblib"
    joblib.dump(dict(model=model, version=version, features=features), path)
    app.config["MODEL_PATH"] = str(path)


def test_probability_uses_fraud_class_label(app, tmp_path):
    save_model(app, tmp_path, ExampleModel(classes=(1, 0), probabilities=(0.8, 0.2)))
    with app.app_context():
        assert score([0] * 9) == (0.8, "test-trained")


@pytest.mark.parametrize("model", [ExampleModel(probabilities=(0.1, float("nan"))),
    ExampleModel(probabilities=(0.1, float("inf"))), ExampleModel(probabilities=(0.1, 2)),
    ExampleModel(classes=(0, 2)), ExampleModel(classes=(0,))])
def test_invalid_predictions_are_unavailable(app, tmp_path, model):
    save_model(app, tmp_path, model)
    with app.app_context(), pytest.raises(ModelUnavailable):
        score([0] * 9)


def test_synthetic_model_disabled_in_production(app, tmp_path):
    save_model(app, tmp_path, ExampleModel(), version="demo-synthetic")
    app.config["APP_ENV"] = "production"
    with app.app_context():
        assert score([0] * 9) == (None, None)


def test_schema_mismatch_is_unavailable(app, tmp_path):
    save_model(app, tmp_path, ExampleModel(), features=["incorrect"])
    with app.app_context(), pytest.raises(ModelUnavailable):
        score([0] * 9)
