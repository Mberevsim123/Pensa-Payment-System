import csv
import getpass
import random
from datetime import datetime, timezone
from pathlib import Path

import click
import joblib
from flask import current_app
from flask.cli import with_appcontext
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import classification_report, confusion_matrix
from sklearn.model_selection import train_test_split
from sqlalchemy import select

from . import db
from .classifier import FEATURE_NAMES
from .models import TrustedTransaction, User
from .engine import money_minor


def register_commands(app):
    app.cli.add_command(create_user)
    app.cli.add_command(seed_demo)
    app.cli.add_command(train_model)


@click.command("create-user")
@click.option("--username", prompt=True)
@click.option("--role", type=click.Choice(["merchant", "admin"]), default="merchant")
@with_appcontext
def create_user(username, role):
    username = username.strip().lower()
    if not username or len(username) > 80 or db.session.scalar(select(User.id).where(User.username == username)):
        raise click.ClickException("Invalid or existing username")
    password = getpass.getpass("Password (at least 12 characters): ")
    if len(password) < 12:
        raise click.ClickException("Password too short")
    user = User(username=username, role=role)
    user.set_password(password)
    db.session.add(user)
    db.session.commit()
    click.echo(f"Created {role} user {username}")


@click.command("seed-demo")
@with_appcontext
def seed_demo():
    if current_app.config.get("APP_ENV") == "production":
        raise click.ClickException("Demo records are disabled in production")
    reference = "DEMO20260001"
    if not db.session.scalar(select(TrustedTransaction.id).where(TrustedTransaction.reference == reference)):
        db.session.add(TrustedTransaction(reference=reference, amount_minor=150000, status="confirmed",
                                          source="demo", external_event_id="demo-event-2026-0001"))
        db.session.commit()
    click.echo("Demo reference DEMO20260001, amount NGN 1,500.00. Synthetic; not a bank payment.")


@click.command("train-model")
@click.option("--csv-file", type=click.Path(exists=True, dir_okay=False), help="Labeled CSV with nine feature columns and fraud column")
@click.option("--demo-synthetic", is_flag=True, help="Train a demonstration model from synthetic records")
@with_appcontext
def train_model(csv_file, demo_synthetic):
    if bool(csv_file) == bool(demo_synthetic):
        raise click.ClickException("Specify exactly one of --csv-file or --demo-synthetic")
    if demo_synthetic and current_app.config.get("APP_ENV") == "production":
        raise click.ClickException("Synthetic training is disabled in production")
    if csv_file:
        with open(csv_file, newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        try:
            X = [[int(row[name]) for name in FEATURE_NAMES] for row in rows]
            y = [int(row["fraud"]) for row in rows]
        except (KeyError, ValueError, TypeError) as exc:
            raise click.ClickException("CSV must contain binary feature columns and fraud label") from exc
    else:
        rng = random.Random(42)
        X, y = [], []
        for _ in range(3000):
            fraud = rng.randrange(2)
            row = [1, 1, 1, 1, 1, 0, 0, 0, rng.randrange(2)]
            if fraud:
                index = rng.choice([0, 1, 2, 3, 4, 5, 6, 7])
                row[index] = 0 if index < 5 else 1
            X.append(row)
            y.append(fraud)
    if any(value not in {0, 1} for row in X for value in row) or any(value not in {0, 1} for value in y):
        raise click.ClickException("All feature values and fraud labels must be binary (0 or 1)")
    if len(X) < 100 or set(y) != {0, 1} or min(y.count(0), y.count(1)) < 5:
        raise click.ClickException("Training requires at least 100 records with at least five examples of each class")
    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, stratify=y, random_state=42)
    model = RandomForestClassifier(n_estimators=120, max_depth=8, min_samples_leaf=3,
                                   class_weight="balanced", random_state=42, n_jobs=-1)
    model.fit(X_train, y_train)
    click.echo(str(confusion_matrix(y_test, model.predict(X_test))))
    click.echo(classification_report(y_test, model.predict(X_test), zero_division=0))
    path = Path(current_app.config["MODEL_PATH"])
    path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump({"model": model, "features": FEATURE_NAMES,
                 "version": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + ("-synthetic" if demo_synthetic else "-trained")}, path)
    click.echo(f"Saved model to {path}. Validate dataset provenance and external performance before production use.")
