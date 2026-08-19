"""Single-attempt mutation transport reachable only through the typed registry."""

import json
import ssl
import urllib.error
import urllib.request

from .errors import AdvisorError, EXIT_NETWORK
from .mutation_contracts import capability, request_body

BASE = "https://api-metrika.yandex.net"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class MutationTransport:
    def __init__(self, *, opener=None, timeout=30, max_response_bytes=1024 * 1024):
        self.opener = opener or urllib.request.build_opener(_NoRedirect()).open
        self.timeout = timeout
        self.max_response_bytes = max_response_bytes
        self.context = ssl.create_default_context()

    def send(self, operation, *, counter, resource_id, candidate, token):
        registered = capability(operation)
        path = registered.path(counter, resource_id)
        url = BASE + path
        body = json.dumps(request_body(operation, candidate), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=body,
            headers={"Accept": "application/json", "Content-Type": "application/json", "Authorization": f"OAuth {token}"},
            method=registered.method,
        )
        try:
            try:
                response_context = self.opener(request, timeout=self.timeout, context=self.context)
            except TypeError:
                response_context = self.opener(request, timeout=self.timeout)
            with response_context as response:
                final_url = response.geturl() if hasattr(response, "geturl") else url
                if final_url != url:
                    raise AdvisorError("MUTATION_REDIRECT_BLOCKED", "A mutation redirect was blocked before accepting a result.", EXIT_NETWORK)
                raw = response.read(self.max_response_bytes + 1)
                if len(raw) > self.max_response_bytes:
                    raise AdvisorError("MUTATION_RESPONSE_TOO_LARGE", "Mutation response exceeded the bounded limit.", EXIT_NETWORK)
                try:
                    payload = None if not raw else json.loads(raw.decode("utf-8"))
                except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                    raise AdvisorError("DELIVERY_UNKNOWN_RECONCILIATION_REQUIRED", "The provider response could not be interpreted; do not retry the mutation.", EXIT_NETWORK) from exc
                return {"status": int(getattr(response, "status", 200)), "payload": payload}
        except urllib.error.HTTPError as exc:
            if 300 <= int(exc.code) < 400:
                raise AdvisorError("MUTATION_REDIRECT_BLOCKED", "Mutation redirects are forbidden by the capability registry.", EXIT_NETWORK) from exc
            raise AdvisorError(
                "MUTATION_REJECTED_BY_PROVIDER",
                f"Yandex API rejected the mutation with HTTP {exc.code}.",
                EXIT_NETWORK,
                details={"status": int(exc.code)},
            ) from exc
        except AdvisorError:
            raise
        except (OSError, urllib.error.URLError, TimeoutError) as exc:
            raise AdvisorError(
                "DELIVERY_UNKNOWN_RECONCILIATION_REQUIRED",
                "The connection ended after mutation delivery may have started; do not retry it.",
                EXIT_NETWORK,
                details={"reason": type(exc).__name__},
            ) from exc
