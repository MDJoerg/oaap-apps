"""MCP over Streamable HTTP, stateless, JSON answers only (RFC-0150 §5: the same everywhere).

    answer(msg, caller, service_fn, backend, on_call=None) -> dict | None

`service_fn()` returns the current `tools.Service` (or None while nothing is approved),
so that a saved curation takes effect on the next request. `on_call(audit, caller)` is
the adapter's audit hook. No OAAP here: the caller is the port's plain dict.
"""
MCP_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")


def answer(msg, caller, service_fn, backend, name="odata-mcp", version="", instructions="",
           on_call=None):
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not msg.get("method"):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    if "id" not in msg:
        return None
    method, params = msg["method"], msg.get("params") or {}

    def ok(result):
        return {"jsonrpc": "2.0", "id": msg["id"], "result": result}

    def err(code, text):
        return {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": code, "message": text}}

    if method == "initialize":
        asked = params.get("protocolVersion") if isinstance(params, dict) else None
        res = {"protocolVersion": asked if asked in MCP_VERSIONS else MCP_VERSIONS[0],
               "capabilities": {"tools": {}},
               "serverInfo": {"name": name, "version": version}}
        if instructions:
            res["instructions"] = instructions
        return ok(res)
    if method == "ping":
        return ok({})
    svc = service_fn()
    if method == "tools/list":
        return ok({"tools": svc.tools() if svc else []})
    if method in ("resources/list", "prompts/list"):
        return ok({method.split("/")[0]: []})
    if method != "tools/call":
        return err(-32601, "Method not found")
    if not isinstance(params, dict):
        return err(-32602, "Invalid params")
    tname = params.get("name")
    if not svc or not svc.tool(tname):
        return err(-32602, "Unknown tool")
    if not caller or not caller.get("id"):
        return ok({"content": [{"type": "text", "text":
                               "No person behind this call. This source answers only for a "
                               "signed-in person; there is no technical user."}],
                   "isError": True})
    args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
    result, audit = svc.call(tname, args, caller, backend)
    if on_call:
        try:
            on_call(audit, caller)
        except Exception:  # noqa: BLE001 -- audit must never break the answer
            pass
    return ok(result)
