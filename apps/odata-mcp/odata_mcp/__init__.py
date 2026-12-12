"""odata-mcp: OData services (V2 and V4) as MCP tools (RFC-0150).

The core in this package imports nothing from OAAP. Identity, backend access and
storage come in through three ports (`ports.py`); the OAAP adapter lives outside
this package (`oaap_adapter.py`). Only the standard library.
"""
