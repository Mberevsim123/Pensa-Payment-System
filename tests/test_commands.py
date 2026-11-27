import csv

from fraud_alert.classifier import FEATURE_NAMES


def test_training_rejects_non_binary_data(app, tmp_path):
    path = tmp_path / "invalid.csv"
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(FEATURE_NAMES + ["fraud"])
        for index in range(100):
            writer.writerow([2] * 9 + [index % 2])
    result = app.test_cli_runner().invoke(args=["train-model", "--csv-file", str(path)])
    assert result.exit_code != 0
    assert "binary" in result.output


def test_production_rejects_demo_commands(app):
    app.config["APP_ENV"] = "production"
    for args in [["seed-demo"], ["train-model", "--demo-synthetic"]]:
        assert app.test_cli_runner().invoke(args=args).exit_code != 0
