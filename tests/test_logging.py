import logging

import pytest

from mozhi import logging_setup
from mozhi.logging_setup import REDACTED, SecretFilter, redact, register_secret

FAKE_KEY = "sk_test_9f8e7d6c5b4a3210"


@pytest.fixture
def capture():
    """A logger whose handler has the secret filter, collecting formatted lines."""
    lines: list[str] = []

    class ListHandler(logging.Handler):
        def emit(self, record):
            lines.append(self.format(record))

    handler = ListHandler()
    handler.addFilter(SecretFilter())
    logger = logging.getLogger("mozhi.test.redaction")
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    yield logger, lines
    logger.removeHandler(handler)
    logging_setup._secrets.clear()


def test_registered_secret_is_redacted(capture):
    logger, lines = capture
    register_secret(FAKE_KEY)
    logger.info("loaded key %s for user", FAKE_KEY)
    assert FAKE_KEY not in lines[0]
    assert REDACTED in lines[0]


def test_unregistered_header_value_is_redacted(capture):
    logger, lines = capture
    logger.info("headers: {'api-subscription-key': '%s'}", "abcdefgh12345678")
    assert "abcdefgh12345678" not in lines[0]


@pytest.mark.parametrize(
    "text",
    [
        "SARVAM_API_KEY=abcdefgh12345678",
        "api_key: abcdefgh12345678",
        "Authorization: Bearer abcdefgh12345678",
        '{"api-subscription-key": "abcdefgh12345678"}',
    ],
)
def test_patterns(text):
    assert "abcdefgh12345678" not in redact(text)


def test_secret_in_traceback_is_redacted(capture):
    logger, lines = capture
    register_secret(FAKE_KEY)
    try:
        raise RuntimeError(f"bad key {FAKE_KEY}")
    except RuntimeError:
        logger.exception("request failed")
    assert FAKE_KEY not in lines[0]
    assert "RuntimeError" in lines[0]


def test_short_values_not_registered():
    register_secret("abc")
    assert redact("abc def") == "abc def"
    logging_setup._secrets.clear()


def test_ordinary_text_untouched():
    assert redact("Translate en->ta done in 412 ms") == "Translate en->ta done in 412 ms"
