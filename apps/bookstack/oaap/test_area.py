"""Regale als Bereiche (RFC-0131 Stufe 3) gegen ein nachgebautes BookStack.

    python3 -m unittest test_area     (im Ordner oaap/)
"""
import json
import os
import tempfile
import unittest

import setup_door as sd
from test_setup import FakeWiki as RoleWiki

ISS = "https://node.test/realms/pxx"


class FakeWiki(RoleWiki):
    """Rollen wie in test_setup, dazu Regale, Suche nach Schlagwort, Rechte und Konten."""

    def __init__(self):
        super().__init__()
        self.shelves = {}
        self.perms = {}
        self.accounts = {"sub-anna": 41, "sub-bert": 42}
        self.fail_perms = False

    def user_id_by_external(self, sub):
        return self.accounts.get(sub)

    def api(self, method, path, body=None):
        if path.startswith("/api/search?"):
            self.calls.append((method, path))
            return 200, {"data": [{"id": s["id"], "type": "bookshelf"} for s in self.shelves.values()
                                  if any(t["name"] == sd.AREA_TAG for t in s.get("tags") or [])]}
        if method == "POST" and path == "/api/shelves":
            self.calls.append((method, path))
            sid, self.next = self.next, self.next + 1
            self.shelves[sid] = {"id": sid, **body}
            self.perms[sid] = {"owner": {"id": 3, "name": "OAAP (Plattform)"}, "role_permissions": [],
                               "fallback_permissions": {"inheriting": True}}
            return 200, dict(self.shelves[sid])
        if path.startswith("/api/shelves/"):
            self.calls.append((method, path))
            sid = int(path.rsplit("/", 1)[1])
            if sid not in self.shelves:
                return 404, {}
            if method == "DELETE":
                del self.shelves[sid]
                return 204, None
            return 200, dict(self.shelves[sid])
        if path.startswith("/api/content-permissions/bookshelf/"):
            self.calls.append((method, path))
            sid = int(path.rsplit("/", 1)[1])
            if method == "PUT":
                if self.fail_perms:
                    return 422, {"error": "nein"}
                names = {41: "Anna", 42: "Bert"}
                self.perms[sid] = {"owner": {"id": body["owner_id"], "name": names.get(body["owner_id"])},
                                   "role_permissions": body.get("role_permissions", []),
                                   "fallback_permissions": body.get("fallback_permissions",
                                                                    {"inheriting": True})}
            return 200, dict(self.perms[sid])
        return super().api(method, path, body)


def post(w, mem, items, remove=False):
    msg = {"v": 1, ("remove" if remove else "items"): items}
    return sd.post(w, mem, json.dumps(msg).encode(), "pxx-admin", issuer=ISS)[1]["results"]


TEAM = {"kind": "area", "id": "pxx-vertrieb", "title": "Vertrieb", "owner": "anna",
        "owner_idp": f"{ISS} sub-anna", "group": "/Teams/vertrieb", "visibility": "private"}


class Area(unittest.TestCase):
    def setUp(self):
        self.mem = sd.Memory(os.path.join(tempfile.mkdtemp(), "setup.json"))
        self.w = FakeWiki()

    def test_door_names_kinds_and_fields(self):
        st, doc = sd.get(self.w, "", "")
        self.assertEqual(doc["kinds"], ["role", "area"])
        self.assertEqual(doc["area_fields"], ["group", "owner_idp"])

    def test_team_shelf_private_for_group_role(self):
        r = post(self.w, self.mem, [TEAM])[0]
        self.assertEqual(r["result"], "made", r)
        shelf = next(iter(self.w.shelves.values()))
        self.assertEqual(shelf["name"], "Vertrieb")
        self.assertEqual(shelf["tags"], [{"name": "oaap-area", "value": "pxx-vertrieb"}])
        self.assertIn("pxx-admin", shelf["description"])
        role = sd._role_for(self.w, "/Teams/vertrieb")
        self.assertIsNotNone(role, "die Tür legt die Rolle der Gruppe an")
        self.assertIn("access-api", self.w.roles[role["id"]]["permissions"])
        p = self.w.perms[shelf["id"]]
        self.assertEqual(p["owner"]["id"], 41)
        self.assertEqual(p["fallback_permissions"]["inheriting"], False)
        self.assertEqual(p["fallback_permissions"]["view"], False)
        self.assertEqual([x["role_id"] for x in p["role_permissions"]], [role["id"]])
        # Liste für die Seite
        st, doc = sd.get(self.w, "area", "")
        self.assertEqual(doc["items"][0]["id"], "pxx-vertrieb")
        self.assertEqual(doc["items"][0]["owners"], ["Anna"])
        self.assertEqual(doc["items"][0]["visibility"], "private")

    def test_existing_role_is_used_not_changed(self):
        post(self.w, self.mem, [{"kind": "role", "id": "/Teams/vertrieb", "title": "Alt", "like": "viewer"}])
        before = dict(self.w.roles[sd._role_for(self.w, "/Teams/vertrieb")["id"]])
        r = post(self.w, self.mem, [TEAM])[0]
        self.assertEqual(r["result"], "made")
        after = self.w.roles[before["id"]]
        self.assertEqual(after["display_name"], "Alt")
        self.assertEqual(after["permissions"], before["permissions"])

    def test_present_never_changed(self):
        post(self.w, self.mem, [TEAM])
        n = len(self.w.calls)
        r = post(self.w, self.mem, [dict(TEAM, title="Anders", owner_idp=f"{ISS} sub-bert")])[0]
        self.assertEqual(r["result"], "present")
        self.assertFalse([c for c in self.w.calls[n:] if c[0] in ("POST", "PUT", "DELETE")])

    def test_company_shelf_without_group_inherits(self):
        r = post(self.w, self.mem, [{"kind": "area", "id": "pxx", "title": "Pxx GmbH", "owner": "bert",
                                     "owner_idp": f"{ISS} sub-bert"}])[0]
        self.assertEqual(r["result"], "made", r)
        shelf = next(iter(self.w.shelves.values()))
        p = self.w.perms[shelf["id"]]
        self.assertEqual(p["owner"]["id"], 42)
        self.assertTrue(p["fallback_permissions"]["inheriting"])
        self.assertIsNone(sd._role_for(self.w, "/Teams/pxx"))

    def test_owner_never_by_name(self):
        r = post(self.w, self.mem, [dict(TEAM, owner_idp=f"{ISS} sub-unbekannt")])[0]
        self.assertEqual(r["result"], "refused")
        self.assertIn("einmal im Wiki angemeldet", r["note"])
        r = post(self.w, self.mem, [dict(TEAM, owner_idp="https://fremd.test/realms/x sub-anna")])[0]
        self.assertEqual(r["result"], "refused")
        self.assertIn("anderen Realm", r["note"])
        noidp = dict(TEAM)
        del noidp["owner_idp"]
        r = post(self.w, self.mem, [noidp])[0]
        self.assertEqual(r["result"], "refused")
        self.assertIn("nie über einen Namen", r["note"])
        self.assertEqual(self.w.shelves, {})

    def test_refusals(self):
        for bad, word in ((dict(TEAM, id="Pxx_Vertrieb"), "Name des Bereichs"),
                          (dict(TEAM, group="/wiki-admins"), "Gruppe eines Teams"),
                          (dict(TEAM, visibility="public"), "visibility"),
                          (dict(TEAM, secret="x"), "Geheimnisse"),
                          (dict(TEAM, members=["x"]), "unbekannte Felder")):
            r = post(self.w, self.mem, [bad])[0]
            self.assertEqual(r["result"], "refused", bad)
            self.assertIn(word, r["note"])
        r = post(self.w, self.mem, [TEAM], remove=True)[0]
        self.assertEqual(r["result"], "refused")
        self.assertEqual(self.w.shelves, {})

    def test_failed_permissions_leave_no_open_shelf(self):
        self.w.fail_perms = True
        r = post(self.w, self.mem, [TEAM])[0]
        self.assertEqual(r["result"], "refused")
        self.assertIn("wieder entfernt", r["note"])
        self.assertEqual(self.w.shelves, {})

    def test_about_declares(self):
        import stores
        self.assertTrue(stores.ABOUT["create_area"])
        self.assertEqual(stores.ABOUT["area_word"], "Regal")


if __name__ == "__main__":
    unittest.main()
