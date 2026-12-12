"""The three ports of the core (RFC-0150 §5).

The core never asks who the caller is, how SAP is reached or where files live. It
gets three objects with these shapes. The OAAP adapter is the first implementation;
a standalone container (OIDC, direct URL) or BTP (XSUAA, destination service) would
be a second file, not a change here. The tests use the fakes at the bottom.

Caller -- who calls, as a plain dict:
    {"id": "<stable person id>", "name": "<display>", "roles": [...],
     "credential": <opaque, handed to the backend unchanged>}
    The core never reads `credential`. It is the person's proof for the backend
    (OAAP: the X-OAAP-User-Assertion addressed to this instance).

Backend -- how the service is reached as the caller:
    backend.request(caller, method, path, headers) -> Response
    `path` is absolute on the backend host (e.g. "/sap/opu/odata/sap/X/$metadata?...").
    Raises BackendUnavailable with a sentence when nothing answered at all.

Store -- small named documents of this instance:
    store.read(name) -> bytes | None
    store.write(name, data: bytes)
    store.append(name, line: str)       (audit, one JSON line per call)
"""


class Response:
    def __init__(self, status, headers=None, body=b""):
        self.status = status
        self.headers = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
        self.body = body or b""

    def header(self, name):
        return self.headers.get(name.lower(), "")


class BackendUnavailable(Exception):
    """The backend did not answer at all (no destination, connection refused, timeout)."""


# ------------------------------------------------------------------ fakes
class MemoryStore:
    def __init__(self):
        self.docs = {}
        self.lines = {}

    def read(self, name):
        return self.docs.get(name)

    def write(self, name, data):
        self.docs[name] = bytes(data)

    def append(self, name, line):
        self.lines.setdefault(name, []).append(line)


class FakeBackend:
    """Answers from a dict {(method, path-without-query) or path-prefix: callable|Response}.

    Records every call as (caller_id, method, full path, headers)."""

    def __init__(self, routes=None):
        self.routes = dict(routes or {})
        self.calls = []

    def request(self, caller, method, path, headers=None):
        self.calls.append(((caller or {}).get("id"), method, path, dict(headers or {})))
        bare = path.split("?", 1)[0]
        for key in ((method, bare), bare):
            if key in self.routes:
                r = self.routes[key]
                return r(caller, method, path, headers or {}) if callable(r) else r
        for key, r in self.routes.items():
            if isinstance(key, str) and key.endswith("*") and bare.startswith(key[:-1]):
                return r(caller, method, path, headers or {}) if callable(r) else r
        return Response(404, {"content-type": "text/plain"}, b"no such fake route")
