import pytest

from fraud_alert import create_app


def production_config():
    return dict(APP_ENV="production", SECRET_KEY="a" * 40, TRUSTED_FEED_SECRET="b" * 40,
                RATELIMIT_STORAGE_URI="redis://localhost:6379", SESSION_COOKIE_SECURE=True)


@pytest.mark.parametrize("override", [
    dict(SECRET_KEY="short"), dict(TRUSTED_FEED_SECRET="a" * 40),
    dict(RATELIMIT_STORAGE_URI="memory://"), dict(RATELIMIT_STORAGE_URI=""), dict(SESSION_COOKIE_SECURE=False),
    dict(DEBUG=True), dict(TESTING=True), dict(RATELIMIT_ENABLED=False),
    dict(SECRET_KEY="replace-with-at-least-32-random-characters"),
])
def test_production_validates_effective_configuration(override):
    with pytest.raises(RuntimeError):
        create_app({**production_config(), **override})
