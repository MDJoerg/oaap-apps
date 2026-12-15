"""Server ändern und Ampel beim Einrichten (mcp-gateway 0.55.1, Befunde V24-V26 vom 15.12.2026).

    py -3 apps/mcp-gateway/test_light_setup.py      (auf dem Knoten: python3 …)

  * V26: `server set <name> --light green` ändert bei einem bestehenden Server nur die Ampel;
    Adresse, Anmeldeart, Zugangsdaten und „fremder Inhalt“ bleiben. Anlegen braucht --address.
  * V25: Macht `view add` eine Sicht schlechter, steht das sofort da -- mit dem Server und dem
    Befehl zum Anheben; die Seite der Sicht markiert, wer die Ampel bestimmt.
  * V24: Die Ablehnung wegen der Ampel des Gesprächs nennt die Quelle und die zwei Wege.
"""
import contextlib
import io
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TMP = tempfile.mkdtemp(prefix="mcpgw-light-")
os.environ.update({"MCPGW_DATA_DIR": TMP, "MCPGW_MASTER_KEY": "x" * 64,
                   "MCPGW_CATALOG_MINUTES": "0"})
sys.path.insert(0, HERE)
import app  # noqa: E402
import books  # noqa: E402

fails = passes = 0


def ok(label, cond, detail=""):
    global fails, passes
    fails += not cond
    passes += bool(cond)
    print(f"{'PASS' if cond else 'FAIL'}  {label}")
    if not cond and detail:
        print(f"      {str(detail)[:700]}")


def cli(*args, stdin=""):
    out, err = io.StringIO(), io.StringIO()
    old_in, sys.stdin = sys.stdin, io.StringIO(stdin)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = app.cli(list(args))
    finally:
        sys.stdin = old_in
    return rc, out.getvalue(), err.getvalue()


ADDR = "https://mcp.example.com/mcp"
TOOL = {"name": "lies", "description": "Liest.", "annotations": {"readOnlyHint": True},
        "inputSchema": {"type": "object"}}

# ---- V26: server set ändert nur, was genannt ist
rc, out, err = cli("server", "set", "neu", "--light", "green")
ok("V26: ohne --address wird ein NEUER Server nicht angelegt, mit Satz",
   rc == 1 and "--address" in err and books.server_row(app.DB, "neu") is None, (rc, out, err))

rc, out, err = cli("server", "set", "hilfe", "--address", ADDR, "--auth", "header:X-Api-Key",
                   "--credential-stdin", "ja", stdin="geheim\n")
row = books.server_row(app.DB, "hilfe")
ok("V26: Anlegen mit Adresse, Kopfzeile und Zugangsdaten; Ampel rot als Vorgabe",
   rc == 0 and row and row["auth_kind"] == "header:X-Api-Key" and row["light"] == "red"
   and row["credential"], (rc, out, err))
books.set_untrusted(app.DB, "cli", "hilfe", True)
cred = row["credential"]

rc, out, err = cli("server", "set", "hilfe", "--light", "green")
row = books.server_row(app.DB, "hilfe")
ok("V26: nur --light green ändert nur die Ampel",
   rc == 0 and row["light"] == "green" and row["address"] == ADDR
   and row["auth_kind"] == "header:X-Api-Key" and row["credential"] == cred and row["untrusted"],
   (rc, out, err, dict(row)))

rc, out, err = cli("server", "set", "hilfe", "--light", "gelb")
ok("V26: --light versteht auch deutsche Farben",
   rc == 0 and books.server_row(app.DB, "hilfe")["light"] == "yellow", (rc, out, err))

rc, out, err = cli("server", "set", "hilfe", "--address", "https://mcp2.example.com/mcp")
row = books.server_row(app.DB, "hilfe")
ok("V26: nur --address ändert die Adresse; Anmeldeart und Ampel bleiben",
   rc == 0 and row["address"] == "https://mcp2.example.com/mcp"
   and row["auth_kind"] == "header:X-Api-Key" and row["light"] == "yellow", (rc, out, err))

rc, out, err = cli("server", "set", "hilfe", "--auth", "none")
row = books.server_row(app.DB, "hilfe")
ok("V26: --auth none wird nur gesetzt, wenn es genannt ist",
   rc == 0 and row["auth_kind"] == "none" and row["light"] == "yellow", (rc, out, err))

# ---- V25: eine neue Quelle zieht eine Sicht nicht still auf Rot
cli("server", "set", "sap", "--address", "https://sap.example.com/mcp", "--light", "green")
cli("server", "set", "neu-rot", "--address", "https://rot.example.com/mcp")
for s in ("sap", "neu-rot"):
    books.store_catalog(app.DB, s, {"tool": [dict(TOOL)]})
books.save_view(app.DB, "cli", "vg", "read", ways="platform")
rc, out, err = cli("view", "add", "vg", "sap", "lies")
ok("V25: ein grüner Server macht die Sicht nicht schlechter -- kein Hinweis",
   rc == 0 and "Achtung" not in err and books.view_light(app.DB, "vg") == "green", (rc, out, err))
rc, out, err = cli("view", "add", "vg", "neu-rot", "lies", "--as", "lies-rot")
ok("V25: ein roter Server zieht die Sicht auf Rot -- view add sagt es mit Server und Befehl",
   rc == 0 and books.view_light(app.DB, "vg") == "red" and "Achtung" in err and "„neu-rot“" in err
   and "rot" in err and "server set neu-rot --light yellow" in err, (rc, out, err))
ok("V25: light_setters nennt genau den Server, der die Ampel bestimmt",
   app.light_setters("vg") == ["neu-rot"], app.light_setters("vg"))
html = app.view_page("admin", "tenant_admin", "gw.example", "vg")
ok("V25: die Seite der Sicht zeigt die Ampel je Server und markiert den bestimmenden",
   "bestimmt die Ampel" in html and html.count("bestimmt die Ampel") == 1, html[:300])
html = app.views_tab("gw.example")
ok("V25: die Liste der Sichten sagt, wegen welchem Server", "wegen neu-rot" in html)
html = app.start_tab("gw.example")
ok("V25: „Zu tun“ nennt die rote Chat-Sicht und den Server", "steht auf Rot wegen neu-rot" in html)

# ---- V24: die Ablehnung sagt, was zu tun ist
said = app.light_refusal("green", books.view_row(app.DB, "vg"))
ok("V24: Ablehnung nennt die Quelle und beide Wege",
   said and "neu-rot" in said and "Verwaltung" in said and "nur Öffentliches" in said
   and "Zwei Wege" in said, said)
ok("V24: keine Ablehnung, wenn das Gespräch rot ist",
   app.light_refusal("red", books.view_row(app.DB, "vg")) is None)

print(f"\n{passes} bestanden, {fails} fehlgeschlagen")
sys.exit(1 if fails else 0)
