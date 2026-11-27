from sqlalchemy import inspect

from fraud_alert import create_app, db


def test_migration_upgrade_downgrade_and_model_consistency(tmp_path):
    app = create_app(dict(TESTING=True, SQLALCHEMY_DATABASE_URI="sqlite:///" + str(tmp_path / "migration.db"), RATELIMIT_ENABLED=False))
    runner = app.test_cli_runner()
    for args in [("db", "upgrade"), ("db", "check"), ("db", "downgrade", "ce8a8aa6c3b2"), ("db", "upgrade")]:
        result = runner.invoke(args=args)
        assert result.exit_code == 0, result.output
    with app.app_context():
        assert "recipient_user_id" in {column["name"] for column in inspect(db.engine).get_columns("trusted_transaction")}
