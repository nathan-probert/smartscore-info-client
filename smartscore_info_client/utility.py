import datetime
import email.utils

import requests
import time


class RateLimitError(requests.exceptions.RequestException):
    """The server kept answering 429 after every retry was exhausted.

    Subclasses :class:`requests.exceptions.RequestException` so existing
    ``except RequestException`` handlers keep catching it, and the message
    keeps the "Max retries reached. Request failed." prefix callers match on.

    Attributes:
        attempts: How many attempts were made before giving up.
        retry_after: The last 429's ``Retry-After`` hint in seconds (already
            clamped to ``max_retry_after``), or None when the server sent none.
    """

    def __init__(self, message, response=None, attempts=None, retry_after=None):
        super().__init__(message, response=response)
        self.attempts = attempts
        self.retry_after = retry_after


def _parse_retry_after(value):
    """Parse a ``Retry-After`` header into seconds (or None).

    The header is either a delay in seconds or an HTTP-date (RFC 7231).
    A past HTTP-date means "retry now", which is 0.
    """
    if not value:
        return None

    try:
        return max(0.0, float(value))
    except ValueError:
        pass

    try:
        retry_at = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if retry_at is None:
        return None
    if retry_at.tzinfo is None:
        # HTTP-dates are GMT by definition; a naive parse means the server
        # omitted the zone, so assume UTC rather than local time.
        retry_at = retry_at.replace(tzinfo=datetime.timezone.utc)
    return max(
        0.0, (retry_at - datetime.datetime.now(datetime.timezone.utc)).total_seconds()
    )


def exponential_backoff_request(
    url,
    method="get",
    data=None,
    json_data=None,
    headers=None,
    max_retries=5,
    base_delay=1,
    max_retry_after=120,
):
    """
    Makes HTTP requests with exponential backoff retry strategy.

    A 429 (Too Many Requests) is handled specially: when the response carries
    a ``Retry-After`` header, that delay is honored instead of the computed
    backoff (clamped to ``max_retry_after`` so a hostile or broken server
    cannot park a caller for minutes), and exhausting the retries raises
    :class:`RateLimitError` instead of a bare Exception. Other failures keep
    the exponential backoff and the plain-Exception raise of earlier versions.

    Args:
        url: URL to send the request to
        method: HTTP method ("get" or "post")
        data: Form data for POST requests
        json_data: JSON data for POST requests
        headers: Optional headers to send with the request
        max_retries: Maximum number of retry attempts
        base_delay: Base delay between retries in seconds
        max_retry_after: Upper bound (seconds) on a honored ``Retry-After``

    Returns:
        Parsed JSON response
    """
    method = method.lower()
    for attempt in range(max_retries):
        try:
            if method == "get":
                response = requests.get(url, headers=headers, timeout=10)
            elif method == "post":
                response = requests.post(
                    url, data=data, json=json_data, headers=headers, timeout=10
                )
            else:
                raise ValueError(f"Unsupported HTTP method: {method}")

            if response.status_code != 429:
                response.raise_for_status()
                return response.json()

            retry_after = _parse_retry_after(response.headers.get("Retry-After"))
            if attempt == max_retries - 1:
                raise RateLimitError(
                    "Max retries reached. Request failed. (last status: 429 Too Many Requests)",
                    response=response,
                    attempts=max_retries,
                    retry_after=retry_after,
                )

            if retry_after is not None:
                wait_time = min(retry_after, max_retry_after)
            else:
                wait_time = base_delay * (2**attempt)
            print(
                f"Attempt {attempt + 1} failed: 429 Too Many Requests. "
                f"Retrying in {wait_time} seconds..."
            )
            time.sleep(wait_time)
        except requests.exceptions.RequestException as e:
            if isinstance(e, RateLimitError):
                raise
            wait_time = base_delay * (2**attempt)
            print(
                f"Attempt {attempt + 1} failed: {e}. Retrying in {wait_time} seconds..."
            )
            time.sleep(wait_time)
    raise Exception("Max retries reached. Request failed.")
