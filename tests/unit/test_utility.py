import datetime
import email.utils
from unittest.mock import patch

import pytest
import requests

from smartscore_info_client.utility import RateLimitError, exponential_backoff_request


class _FakeResponse:
    """Minimal response double: status, headers, payload, raise_for_status."""

    def __init__(self, status_code, headers=None, payload=None):
        self.status_code = status_code
        self.headers = headers or {}
        self._payload = payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(
                f"{self.status_code} Error", response=self
            )

    def json(self):
        return self._payload


def _ok(payload='{"ok": true}'):
    # .json() is parsed by the real code path, so the payload is raw JSON text.
    return 200, {"payload": payload}


def _sleeps(mock_sleep):
    return [call.args[0] for call in mock_sleep.call_args_list]


@patch("smartscore_info_client.utility.time.sleep")
@patch("smartscore_info_client.utility.requests.get")
def test_returns_json_on_success(mock_get, mock_sleep):
    mock_get.return_value = _FakeResponse(200, payload={"ok": True})

    result = exponential_backoff_request("https://example.test/v1/thing")

    assert result == {"ok": True}
    mock_sleep.assert_not_called()
    assert mock_get.call_count == 1


@patch("smartscore_info_client.utility.time.sleep")
@patch("smartscore_info_client.utility.requests.get")
def test_honors_retry_after_on_429_then_succeeds(mock_get, mock_sleep):
    mock_get.side_effect = [
        _FakeResponse(429, headers={"Retry-After": "60"}),
        _FakeResponse(200, payload={"ok": True}),
    ]

    result = exponential_backoff_request("https://example.test/v1/thing")

    assert result == {"ok": True}
    # the limiter's penalty is honored instead of the 1s computed backoff
    assert _sleeps(mock_sleep) == [60.0]
    assert mock_get.call_count == 2


@patch("smartscore_info_client.utility.time.sleep")
@patch("smartscore_info_client.utility.requests.get")
def test_uses_backoff_when_429_has_no_retry_after(mock_get, mock_sleep):
    mock_get.side_effect = [
        _FakeResponse(429),
        _FakeResponse(200, payload={"ok": True}),
    ]

    result = exponential_backoff_request("https://example.test/v1/thing")

    assert result == {"ok": True}
    assert _sleeps(mock_sleep) == [1.0]


@patch("smartscore_info_client.utility.time.sleep")
@patch("smartscore_info_client.utility.requests.get")
def test_clamps_hostile_retry_after(mock_get, mock_sleep):
    """A server demanding minutes of sleep cannot park a caller that long."""
    mock_get.side_effect = [
        _FakeResponse(429, headers={"Retry-After": "9999"}),
        _FakeResponse(200, payload={"ok": True}),
    ]

    exponential_backoff_request("https://example.test/v1/thing")

    assert _sleeps(mock_sleep) == [120.0]


@patch("smartscore_info_client.utility.time.sleep")
@patch("smartscore_info_client.utility.requests.get")
def test_parses_retry_after_http_date(mock_get, mock_sleep):
    """RFC 7231 allows an HTTP-date form; it becomes seconds from now."""
    retry_at = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(
        seconds=30
    )
    mock_get.side_effect = [
        _FakeResponse(
            429,
            headers={"Retry-After": email.utils.format_datetime(retry_at, usegmt=True)},
        ),
        _FakeResponse(200, payload={"ok": True}),
    ]

    exponential_backoff_request("https://example.test/v1/thing")

    (wait,) = _sleeps(mock_sleep)
    assert 29.0 <= wait <= 30.5


@patch("smartscore_info_client.utility.time.sleep")
@patch("smartscore_info_client.utility.requests.get")
def test_invalid_retry_after_falls_back_to_backoff(mock_get, mock_sleep):
    mock_get.side_effect = [
        _FakeResponse(429, headers={"Retry-After": "soon"}),
        _FakeResponse(200, payload={"ok": True}),
    ]

    exponential_backoff_request("https://example.test/v1/thing")

    assert _sleeps(mock_sleep) == [1.0]


@patch("smartscore_info_client.utility.time.sleep")
@patch("smartscore_info_client.utility.requests.get")
def test_raises_rate_limit_error_when_always_429(mock_get, mock_sleep):
    responses = [_FakeResponse(429, headers={"Retry-After": "60"}) for _ in range(5)]
    mock_get.side_effect = responses

    with pytest.raises(RateLimitError) as excinfo:
        exponential_backoff_request("https://example.test/v1/thing")

    err = excinfo.value
    # the typed error still matches handlers that look for the old message...
    assert str(err).startswith("Max retries reached. Request failed.")
    # ...and existing `except RequestException` handlers keep catching it
    assert isinstance(err, requests.exceptions.RequestException)
    assert err.attempts == 5
    assert err.retry_after == 60.0
    assert err.response is responses[-1]
    # four sleeps between five attempts
    assert _sleeps(mock_sleep) == [60.0, 60.0, 60.0, 60.0]


@patch("smartscore_info_client.utility.time.sleep")
@patch("smartscore_info_client.utility.requests.get")
def test_non_429_exhaustion_keeps_plain_exception(mock_get, mock_sleep):
    mock_get.side_effect = [_FakeResponse(404) for _ in range(5)]

    with pytest.raises(Exception, match="Max retries reached") as excinfo:
        exponential_backoff_request("https://example.test/v1/thing")

    assert not isinstance(excinfo.value, RateLimitError)


@patch("smartscore_info_client.utility.time.sleep")
@patch("smartscore_info_client.utility.requests.get")
def test_connection_errors_still_retry_with_backoff(mock_get, mock_sleep):
    mock_get.side_effect = [
        requests.exceptions.ConnectionError("reset"),
        _FakeResponse(200, payload={"ok": True}),
    ]

    result = exponential_backoff_request("https://example.test/v1/thing")

    assert result == {"ok": True}
    assert _sleeps(mock_sleep) == [1.0]
