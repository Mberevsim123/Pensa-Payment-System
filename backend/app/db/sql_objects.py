"""Database-level guarantees that the ORM cannot express: append-only tables.
Shared by the Alembic migration and the test bootstrap so both stay identical."""

APPEND_ONLY_FUNCTION = """
CREATE OR REPLACE FUNCTION forbid_mutation() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'table % is append-only (% not allowed)', TG_TABLE_NAME, TG_OP
    USING ERRCODE = 'insufficient_privilege';
END;
$$ LANGUAGE plpgsql;
"""

APPEND_ONLY_TABLES = ("audit_logs", "ledger_entries")


def trigger_ddl(table: str) -> str:
    return (
        f"DROP TRIGGER IF EXISTS trg_{table}_append_only ON {table};"
        f"CREATE TRIGGER trg_{table}_append_only BEFORE UPDATE OR DELETE ON {table} "
        f"FOR EACH ROW EXECUTE FUNCTION forbid_mutation();"
    )


def all_statements() -> list[str]:
    stmts = [APPEND_ONLY_FUNCTION]
    for t in APPEND_ONLY_TABLES:
        stmts.extend(s for s in trigger_ddl(t).split(";") if s.strip())
    return stmts


DROP_STATEMENTS = [f"DROP TRIGGER IF EXISTS trg_{t}_append_only ON {t}" for t in APPEND_ONLY_TABLES] + [
    "DROP FUNCTION IF EXISTS forbid_mutation()"
]
