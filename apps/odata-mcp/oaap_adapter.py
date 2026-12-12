"""The OAAP adapter of the three ports (RFC-0150 §5, first column).

Caller   the six X-OAAP headers the platform sets after /verify (route or procedure I);
         the credential is X-OAAP-User-Assertion, addressed to THIS instance.
Backend  the bound destination `odata` (OAAP_DESTINATION_ODATA_URL, pointing at connect);
         the assertion is copied onto every call (RFC-0066 Form A), connect issues the
         certificate for the person's sap_user. No technical user, no stored credential.
Store    files in the instance's storage (/data).
"""
import json
import os
import time
import urllib.error
import urllib.request
from urllib.parse import unquote

from odata_mcp.ports import BackendUnavailable, Response

ASSERTION = "X-OAAP-User-Assertion"
ADMIN_ROLES = {"tenant_admin", "admin"}


def caller(headers):
    def h(name):
        return (headers.get(name) or "").strip()
    roles = [r.strip() for r in h("X-OAAP-Roles").split(",") if r.strip()]
    # RFC-0040 D4: the display name travels percent-encoded (UTF-8).
    return {"id": h("X-OAAP-User-Id"), "name": unquote(h("X-OAAP-Display-Name")) or h("X-OAAP-User"),
            "user": h("X-OAAP-User"), "roles": roles, "credential": h(ASSERTION)}


def is_admin(who):
    return bool(set(who.get("roles") or []) & ADMIN_ROLES)


class DestinationBackend:
    def __init__(self, base_url=None, timeout=30):
        self.base = (base_url if base_url is not None
                     else os.environ.get("OAAP_DESTINATION_ODATA_URL", "")).rstrip("/")
        self.timeout = timeout

    def request(self, who, method, path, headers=None):
        if not self.base:
            raise BackendUnavailable("No destination is bound (destination `odata` missing). "
                                     "The tenant administrator binds one with propagation.")
        h = {k: v for k, v in (headers or {}).items() if k.lower() != ASSERTION.lower()}
        cred = (who or {}).get("credential") or ""
        if cred:
            h[ASSERTION] = cred
        req = urllib.request.Request(self.base + path, headers=h, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return Response(r.status, dict(r.headers), r.read(16 * 1024 * 1024))
        except urllib.error.HTTPError as e:
            return Response(e.code, dict(e.headers or {}), e.read(256 * 1024))
        except (urllib.error.URLError, OSError) as e:
            reason = getattr(e, "reason", e)
            raise BackendUnavailable(f"the destination did not answer ({type(reason).__name__}).") from None


class FileStore:
    ROTATE = 5 * 1024 * 1024

    def __init__(self, root):
        self.root = root

    def _p(self, name):
        if "/" in name or "\\" in name or name.startswith("."):
            raise ValueError("bad name")
        return os.path.join(self.root, name)

    def read(self, name):
        try:
            with open(self._p(name), "rb") as f:
                return f.read()
        except FileNotFoundError:
            return None

    def write(self, name, data):
        os.makedirs(self.root, exist_ok=True)
        p = self._p(name)
        tmp = p + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, p)

    def append(self, name, line):
        os.makedirs(self.root, exist_ok=True)
        p = self._p(name)
        try:
            if os.path.getsize(p) > self.ROTATE:
                os.replace(p, p + ".1")
        except FileNotFoundError:
            pass
        with open(p, "a", encoding="utf-8") as f:
            f.write(line.rstrip("\n") + "\n")


def audit_line(audit, who, instance):
    """§6: instance, tool, person (id), status, duration. Never field values."""
    return json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "instance": instance,
                       "tool": audit.get("tool"), "person": (who or {}).get("id", ""),
                       "status": audit.get("status"), "ms": audit.get("ms"),
                       "error": bool(audit.get("error"))}, ensure_ascii=False)
