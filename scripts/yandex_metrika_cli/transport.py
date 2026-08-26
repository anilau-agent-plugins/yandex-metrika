"""Bounded HTTPS JSON transport with a fail-closed GET-only contract."""

import email.utils
import json
import random
import ssl
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urlparse

from .errors import AdvisorError, EXIT_NETWORK

ALLOWED_HOSTS = {"api-metrika.yandex.net", "login.yandex.ru"}
RETRYABLE = {429, 500, 502, 503, 504}


class GetOnlyTransport:
    def __init__(self, *, opener=None, timeout=30, max_response_bytes=4 * 1024 * 1024, sleep=time.sleep, random_value=random.random):
        self.opener = opener or urllib.request.urlopen
        self.timeout = timeout
        self.max_response_bytes = max_response_bytes
        self.sleep = sleep
        self.random_value = random_value
        self.context = ssl.create_default_context()

    def request(self, method, url, *, headers=None, max_attempts=3):
        if str(method).upper() != "GET":
            raise AdvisorError("MUTATION_NOT_AVAILABLE_IN_V1", "The analytics transport permits GET requests only; protected goal changes require an immutable plan and exact confirmation.")
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS or parsed.username or parsed.password:
            raise AdvisorError("ENDPOINT_NOT_ALLOWED", "The requested endpoint is outside the analytics allowlist.")
        safe_headers = {"Accept": "application/json", **(headers or {})}
        request = urllib.request.Request(url, headers=safe_headers, method="GET")
        for attempt in range(1, min(max_attempts, 3) + 1):
            try:
                with self.opener(request, timeout=self.timeout, context=self.context) as response:
                    raw = response.read(self.max_response_bytes + 1)
                    if len(raw) > self.max_response_bytes: raise AdvisorError("HTTP_RESPONSE_TOO_LARGE", "Response exceeded the size limit.", EXIT_NETWORK)
                    return None if not raw else json.loads(raw.decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if exc.code in RETRYABLE and attempt < min(max_attempts, 3):
                    retry = exc.headers.get("Retry-After")
                    try: delay = max(0.0, float(retry))
                    except (TypeError, ValueError):
                        try: delay = max(0.0, (email.utils.parsedate_to_datetime(retry) - datetime.now(timezone.utc)).total_seconds())
                        except (TypeError, ValueError): delay = min(8.0, 2 ** (attempt - 1) + self.random_value())
                    self.sleep(delay); continue
                code = "AUTH_FAILED" if exc.code in {401, 403} else "HTTP_ERROR"
                raise AdvisorError(code, f"Yandex API returned HTTP {exc.code}.", EXIT_NETWORK, details={"status": exc.code}) from exc
            except (OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError, UnicodeDecodeError) as exc:
                if attempt < min(max_attempts, 3): self.sleep(min(8.0, 2 ** (attempt - 1) + self.random_value())); continue
                raise AdvisorError("NETWORK_FAILURE", "The read-only request failed.", EXIT_NETWORK, details={"reason": type(exc).__name__}, retryable=True) from exc
        raise AssertionError("unreachable")
