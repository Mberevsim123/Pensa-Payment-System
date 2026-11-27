from __future__ import annotations

import enum

from sqlalchemy import Enum


def str_enum(e: type[enum.Enum], name: str) -> Enum:
    """Portable VARCHAR enum + CHECK constraint (no Postgres ENUM type churn on migrations)."""
    return Enum(
        e,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=24,
        values_callable=lambda x: [m.value for m in x],
        validate_strings=True,
    )
