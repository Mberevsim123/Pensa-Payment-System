"""Wires event subscribers. Import once from every entrypoint (API, CLI, worker, tests)."""
import app.modules.notifications.service  # noqa: F401  registers notification event handlers
