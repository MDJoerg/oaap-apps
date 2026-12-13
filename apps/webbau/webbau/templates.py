"""Vorlagen für den Schnellstart (I-84, webbau 0.5.0, Vorbild Odoo).

Erst das Thema (Verein, Handwerk, …), dann der Stil (model.STYLES), dann Name,
Ort und Farben: `build` gibt eine fertige Seite mit allen Unterseiten und
Beispieltexten zurück, die man danach nur noch anpasst. Beispielangaben, die
ersetzt werden müssen (Musterstraße, Vorname Nachname, …), stehen in
model.SAMPLE_MARKERS; die Ampel meldet sie, solange sie dastehen.
Nur Standardbibliothek, kennt weder HTTP noch Dateien.
"""
import datetime

from . import model

THEMES = {
    "verein": {"label": "Verein", "icon": "⚽", "preset": "Vereinsblau",
               "hint": "Sport, Musik, Kultur, Förderverein: Angebote, Termine, Mitglied werden"},
    "handwerk": {"label": "Handwerk und Betrieb", "icon": "🔨", "preset": "Anthrazit",
                 "hint": "Leistungen, Referenzen, Team, Angebot anfragen"},
    "praxis": {"label": "Praxis und Kanzlei", "icon": "🩺", "preset": "Petrol",
               "hint": "Sprechzeiten, Schwerpunkte, Team, Termin anfragen"},
    "gastro": {"label": "Gastronomie", "icon": "🍽", "preset": "Terrakotta",
               "hint": "Küche, Speisekarte, Öffnungszeiten, Tisch reservieren"},
    "event": {"label": "Veranstaltung", "icon": "🎪", "preset": "Aubergine",
              "hint": "Programm, Tickets, Anmeldung, Anfahrt"},
}


def preset(theme):
    name = THEMES[theme]["preset"]
    return next(p for p in model.PRESETS if p[0] == name)


def B(kind, items=None, **fields):
    b = model.new_block(kind)
    b.update(fields)
    if items is not None:
        b["items"] = [dict(model.sample_item(kind), **it) for it in items]
    return b


def P(slug, title, description, blocks, in_menu=True):
    return {"slug": slug, "title": title, "description": description, "in_menu": in_menu, "blocks": blocks}


def ev(day, time, title, place):
    return {"date": day.isoformat(), "time": time, "title": title, "place": place}


# --------------------------------------------------------------------- Themen
def verein(n, o, w, today):
    d = lambda k: today + datetime.timedelta(days=k)          # noqa: E731
    return [
        P("", "Startseite", f"{n} {w}: Training für alle Altersgruppen, Wettkampf und Gemeinschaft. "
                            "Probetraining kostenlos – wir freuen uns auf Sie!", [
            B("hero", title=n, text=f"Sport, Gemeinschaft und jede Menge Spaß – {w}. Bei uns ist jede und "
                                    "jeder willkommen, ob Anfänger oder alter Hase.",
              button_text="Probetraining vereinbaren", button_link="/mitmachen/"),
            B("stats", [{"value": "350", "label": "Mitglieder"}, {"value": "12", "label": "Gruppen und Mannschaften"},
                        {"value": "1923", "label": "gegründet"}], title=""),
            B("features", [
                {"icon": "🏃", "title": "Training für alle",
                 "text": "Vom Kinderturnen bis zur Seniorengruppe: feste Zeiten, ausgebildete Übungsleitungen."},
                {"icon": "🏆", "title": "Wettkampf",
                 "text": "Mannschaften in mehreren Ligen – und immer Platz für Neue, die mitspielen wollen."},
                {"icon": "🎉", "title": "Gemeinschaft",
                 "text": "Sommerfest, Weihnachtsfeier, Ausflüge: Bei uns trifft man Freunde."}],
              title="Das bieten wir", text=""),
            B("events", [ev(d(6), "18:00", "Heimspiel gegen TV Beispiel", "Sporthalle"),
                         ev(d(13), "19:30", "Mitgliederversammlung", "Vereinsheim"),
                         ev(d(27), "10:00", "Tag der offenen Tür", "Vereinsgelände")],
              title="Nächste Termine", bg="soft"),
            B("news", [{"date": d(-3).isoformat(), "title": "Neue Trainingszeiten",
                        "text": "Ab dem nächsten Monat trainieren die Jugendgruppen eine halbe Stunde früher. "
                                "Alle Zeiten stehen unter „Angebote“."},
                       {"date": d(-17).isoformat(), "title": "Rückblick auf unser Vereinsfest",
                        "text": "Über 200 Gäste, strahlendes Wetter und ein spannendes Turnier – danke an alle "
                                "Helferinnen und Helfer!"}], title="Neuigkeiten"),
            B("quotes", [{"text": "Hier habe ich nicht nur einen Sport gefunden, sondern echte Freunde.",
                          "name": "Vorname Nachname", "role": "Mitglied seit 2015"},
                         {"text": "Unsere Kinder gehen jede Woche mit Begeisterung zum Training.",
                          "name": "Vorname Nachname", "role": "Mutter von zwei Mitgliedern"}],
              title="Das sagen unsere Mitglieder", bg="soft"),
            B("cta", title=f"Werden Sie Teil von {n}",
              text="Kommen Sie zum Probetraining – unverbindlich und kostenlos.",
              button_text="Mitglied werden", button_link="/mitmachen/"),
        ]),
        P("ueber-uns", "Über uns", f"Geschichte, Vorstand und Unterstützer von {n} – ein Verein, der {w} "
                                   "seit Jahrzehnten Menschen zusammenbringt.", [
            B("text_image", title="Unsere Geschichte",
              text=f"{n} wurde von Menschen gegründet, die gemeinsam Sport treiben wollten. Daraus ist ein "
                   "lebendiger Verein mit vielen Gruppen geworden.\n\nBis heute tragen uns Ehrenamtliche, die "
                   "Training leiten, Feste organisieren und anpacken, wo es nötig ist."),
            B("cards", [{"name": "Vorname Nachname", "role": "1. Vorsitz"},
                        {"name": "Vorname Nachname", "role": "2. Vorsitz"},
                        {"name": "Vorname Nachname", "role": "Kasse"},
                        {"name": "Vorname Nachname", "role": "Jugendleitung"}], title="Der Vorstand"),
            B("gallery", title="Eindrücke"),
            B("sponsors", [{"name": "Ihr Unterstützer"}], title="Unsere Unterstützer", bg="soft"),
        ]),
        P("angebote", "Angebote", f"Gruppen und Trainingszeiten bei {n}: für Kinder, Jugendliche, Erwachsene "
                                  "und Freizeitsportler. Einfach vorbeikommen und mitmachen.", [
            B("features", [
                {"icon": "🧒", "title": "Kinder (6–10 Jahre)", "text": "Spielerisch Bewegung lernen, mit viel Spaß."},
                {"icon": "🧑", "title": "Jugend (11–17 Jahre)", "text": "Technik, Teamgeist und erste Wettkämpfe."},
                {"icon": "💪", "title": "Erwachsene", "text": "Ligabetrieb und ambitioniertes Training."},
                {"icon": "🌿", "title": "Freizeit und Gesundheit", "text": "Fit bleiben ohne Leistungsdruck."}],
              title="Unsere Gruppen", text="Für jedes Alter und jedes Können ist etwas dabei.", variant="list"),
            B("hours", [{"days": "Montag", "time": "17:00–18:30 Kinder"},
                        {"days": "Mittwoch", "time": "18:00–20:00 Jugend"},
                        {"days": "Freitag", "time": "19:00–21:00 Erwachsene"},
                        {"days": "Samstag", "time": "10:00–12:00 Freizeit"}],
              title="Trainingszeiten", note="Alle Trainings finden in der Sporthalle statt. In den Schulferien "
                                            "nach Absprache.", bg="soft"),
        ]),
        P("mitmachen", "Mitmachen", f"Mitglied werden bei {n}: Beiträge, häufige Fragen und Anmeldung zum "
                                    "kostenlosen Probetraining.", [
            B("pricing", [{"name": "Kinder und Jugendliche", "price": "8 €", "note": "pro Monat",
                           "features": "Alle Gruppen\nVersichert beim Training"},
                          {"name": "Erwachsene", "price": "15 €", "note": "pro Monat",
                           "features": "Alle Gruppen\nTeilnahme am Ligabetrieb\nVersichert beim Training"},
                          {"name": "Familie", "price": "30 €", "note": "pro Monat",
                           "features": "Alle aus einem Haushalt\nAlle Gruppen"}],
              title="Beiträge", text="Faire Beiträge, damit alle mitmachen können."),
            B("faq", [{"question": "Kann ich erst einmal unverbindlich mitmachen?",
                       "answer": "Ja. Sie können zwei Mal kostenlos zum Probetraining kommen."},
                      {"question": "Was brauche ich zum Training?",
                       "answer": "Sportkleidung, Hallenschuhe und etwas zu trinken."},
                      {"question": "Wie kann ich kündigen?",
                       "answer": "Mit einer kurzen Nachricht an den Vorstand zum Ende eines Quartals."}],
              title="Häufige Fragen", bg="soft"),
            B("form", title="Probetraining anfragen",
              text="Schreiben Sie uns, welche Gruppe Sie interessiert – wir melden uns mit einem Termin."),
        ]),
        P("kontakt", "Kontakt", f"So erreichen Sie {n}: Adresse, E-Mail, Telefon und Kontaktformular – wir freuen uns auf Sie.", [
            B("contact", title="Kontakt", text="Wir freuen uns auf Ihre Nachricht.",
              address=f"{n}\nMusterstraße 1\n12345 {o}", email="info@beispiel.de", phone="",
              hours="Geschäftsstelle: Di + Do 17–19 Uhr"),
            B("form", title="Schreiben Sie uns"),
        ]),
    ]


def handwerk(n, o, w, today):
    return [
        P("", "Startseite", f"{n} – Ihr Fachbetrieb {w}. Zuverlässig, sauber und termintreu für Privat- und "
                            "Gewerbekunden. Jetzt unverbindlich anfragen.", [
            B("hero", title=n, text=f"Ihr Fachbetrieb {w}: zuverlässig, sauber und termintreu – für Privat- "
                                    "und Gewerbekunden.", button_text="Angebot anfordern", button_link="/kontakt/"),
            B("features", [
                {"icon": "🔧", "title": "Reparatur und Wartung",
                 "text": "Schnelle Hilfe, wenn etwas nicht läuft – und Wartung, damit es so bleibt."},
                {"icon": "🏠", "title": "Neubau und Sanierung",
                 "text": "Von der Planung bis zur Abnahme: alles aus einer Hand."},
                {"icon": "⚡", "title": "Notdienst",
                 "text": "Wenn es dringend ist, sind wir auch außerhalb der Bürozeiten für Sie da."}],
              title="Unsere Leistungen", text=""),
            B("stats", [{"value": "25+", "label": "Jahre Erfahrung"}, {"value": "1.200", "label": "zufriedene Kunden"},
                        {"value": "8", "label": "Fachleute im Team"}], title="", variant="color"),
            B("text_image", title=f"Warum {n}?",
              text="Wir sagen vorher, was es kostet – und halten uns daran. Wir kommen pünktlich, arbeiten "
                   "sauber und räumen hinterher auf.\n\nAls Meisterbetrieb bilden wir aus und bleiben "
                   "technisch auf dem neuesten Stand."),
            B("quotes", [{"text": "Pünktlich, freundlich und sauber gearbeitet. Gerne wieder!",
                          "name": "Vorname Nachname", "role": f"Kundin {w}"},
                         {"text": "Faires Angebot, und am Ende hat es genau so viel gekostet.",
                          "name": "Vorname Nachname", "role": "Kunde"},
                         {"text": "Am Sonntagabend angerufen, eine Stunde später war jemand da.",
                          "name": "Vorname Nachname", "role": "Hausverwaltung"}],
              title="Das sagen unsere Kunden", bg="soft"),
            B("cta", title="Ihr Projekt in guten Händen",
              text="Erzählen Sie uns, was Sie vorhaben – Sie bekommen ein unverbindliches Angebot.",
              button_text="Jetzt anfragen", button_link="/kontakt/"),
        ]),
        P("leistungen", "Leistungen", f"Leistungen von {n}: Reparatur, Wartung, Neubau, Sanierung und "
                                      f"Notdienst {w} und Umgebung.", [
            B("features", [
                {"icon": "🔧", "title": "Reparatur", "text": "Wir finden die Ursache und beheben sie dauerhaft."},
                {"icon": "🗓", "title": "Wartung", "text": "Regelmäßige Prüfung spart teure Ausfälle."},
                {"icon": "🏗", "title": "Neubau", "text": "Planung, Ausführung und Abnahme aus einer Hand."},
                {"icon": "♻", "title": "Sanierung", "text": "Modernisieren, Energie sparen, Förderung nutzen."}],
              title="Was wir für Sie tun", text="", variant="list"),
            B("gallery", title="Referenzen", variant="mosaic"),
            B("faq", [{"question": "Was kostet ein Kostenvoranschlag?",
                       "answer": "Für Aufträge in unserem Einzugsgebiet ist er kostenlos."},
                      {"question": "Wie schnell können Sie kommen?",
                       "answer": "Bei Notfällen meist am selben Tag, sonst innerhalb weniger Werktage."},
                      {"question": "In welchem Gebiet sind Sie unterwegs?",
                       "answer": f"{o} und etwa 30 Kilometer im Umkreis."}],
              title="Häufige Fragen", bg="soft"),
        ]),
        P("ueber-uns", "Über uns", f"Das Team von {n}: Meisterbetrieb {w} mit Erfahrung, Ausbildung und "
                                   "Freude am Handwerk.", [
            B("text_image", title="Über uns",
              text="Was als kleiner Betrieb begann, ist heute ein eingespieltes Team. Geblieben ist der "
                   "Anspruch, jede Arbeit so zu machen, als wäre es für uns selbst."),
            B("cards", [{"name": "Vorname Nachname", "role": "Inhaber, Meister"},
                        {"name": "Vorname Nachname", "role": "Büro und Termine"},
                        {"name": "Vorname Nachname", "role": "Geselle"}], title="Unser Team", variant="square"),
        ]),
        P("kontakt", "Kontakt", f"Kontakt zu {n}: Anfrage senden, anrufen oder vorbeikommen – wir melden uns schnell bei Ihnen.", [
            B("contact", title="Kontakt", text="Rufen Sie an oder schreiben Sie uns – wir melden uns schnell.",
              address=f"{n}\nMusterstraße 1\n12345 {o}", email="info@beispiel.de", phone=""),
            B("hours", [{"days": "Montag–Donnerstag", "time": "7:30–16:30 Uhr"},
                        {"days": "Freitag", "time": "7:30–13:00 Uhr"}], title="Bürozeiten",
              note="Notdienst rund um die Uhr unter unserer Telefonnummer.", bg="soft"),
            B("form", title="Angebot anfragen",
              text="Beschreiben Sie kurz, worum es geht. Fotos können Sie uns danach per E-Mail schicken."),
        ]),
    ]


def praxis(n, o, w, today):
    return [
        P("", "Startseite", f"{n} {w}: persönliche Beratung mit Zeit für Sie. Sprechzeiten, Schwerpunkte "
                            "und Terminanfrage online.", [
            B("hero", title=n, text=f"Persönlich, kompetent und mit Zeit für Sie – {w}.",
              button_text="Termin anfragen", button_link="/kontakt/"),
            B("features", [
                {"icon": "🤝", "title": "Persönlich", "text": "Wir hören zu und nehmen uns Zeit für Ihr Anliegen."},
                {"icon": "🎓", "title": "Erfahren", "text": "Fundiertes Wissen und regelmäßige Fortbildung."},
                {"icon": "⏱", "title": "Gut erreichbar", "text": "Kurze Wartezeiten und Termine nach Absprache."}],
              title="Unsere Schwerpunkte", text=""),
            B("hours", [{"days": "Montag–Donnerstag", "time": "8:00–12:00 und 14:00–18:00 Uhr"},
                        {"days": "Freitag", "time": "8:00–13:00 Uhr"}],
              title="Sprechzeiten", note="Termine außerhalb der Sprechzeiten nach Vereinbarung.", bg="tint"),
            B("text_image", title="Willkommen",
              text="Schön, dass Sie den Weg zu uns gefunden haben. Auf diesen Seiten finden Sie alles, was "
                   "Sie vor Ihrem ersten Besuch wissen möchten.\n\nHaben Sie Fragen? Rufen Sie uns an oder "
                   "schreiben Sie uns."),
            B("cta", title="Wir nehmen uns Zeit für Sie", text="Fragen Sie Ihren Termin einfach online an.",
              button_text="Termin anfragen", button_link="/kontakt/"),
        ]),
        P("team", "Team", f"Das Team von {n}: wer wir sind, wie wir arbeiten und wofür wir uns jeden Tag einsetzen.", [
            B("cards", [{"name": "Vorname Nachname", "role": "Inhaberin"},
                        {"name": "Vorname Nachname", "role": "Partner"},
                        {"name": "Vorname Nachname", "role": "Empfang und Organisation"}], title="Unser Team"),
            B("text", title="Was uns wichtig ist",
              text="Vertrauen entsteht im Gespräch. Deshalb erklären wir verständlich, was wir tun und warum."),
        ]),
        P("leistungen", "Leistungen", f"Leistungen von {n} {w} im Überblick – und Antworten auf häufige "
                                      "Fragen vor dem ersten Termin.", [
            B("features", [
                {"icon": "①", "title": "Erstgespräch", "text": "Wir lernen uns kennen und klären Ihr Anliegen."},
                {"icon": "②", "title": "Beratung", "text": "Gemeinsam finden wir den passenden Weg."},
                {"icon": "③", "title": "Begleitung", "text": "Wir bleiben an Ihrer Seite, bis alles erledigt ist."}],
              title="So arbeiten wir", text="", variant="list"),
            B("faq", [{"question": "Was muss ich zum ersten Termin mitbringen?",
                       "answer": "Bitte bringen Sie alle Unterlagen mit, die zu Ihrem Anliegen gehören."},
                      {"question": "Kann ich auch kurzfristig einen Termin bekommen?",
                       "answer": "In dringenden Fällen versuchen wir, Sie noch am selben Tag einzuplanen."},
                      {"question": "Gibt es Parkplätze?", "answer": "Ja, direkt vor dem Haus."}],
              title="Häufige Fragen", bg="soft"),
        ]),
        P("kontakt", "Kontakt", f"Kontakt und Terminanfrage bei {n} {w}: Adresse, Telefon, E-Mail und Formular für Ihre Anfrage.", [
            B("contact", title="Kontakt", text="Wir sind gern für Sie da.",
              address=f"{n}\nMusterstraße 1\n12345 {o}", email="info@beispiel.de", phone=""),
            B("form", title="Termin anfragen",
              text="Nennen Sie uns gern zwei, drei Zeiten, die Ihnen passen. Wir bestätigen den Termin."),
        ]),
    ]


def gastro(n, o, w, today):
    return [
        P("", "Startseite", f"{n} {w}: frische, regionale Küche, gemütliche Atmosphäre. Öffnungszeiten, "
                            "Speisekarte und Tischreservierung.", [
            B("hero", title=n, text=f"Frische Küche, regionale Zutaten und ein Platz, an dem man gern bleibt – {w}.",
              button_text="Tisch reservieren", button_link="/kontakt/"),
            B("text_image", title="Unsere Küche",
              text="Wir kochen, was die Saison hergibt – mit Zutaten von Höfen aus der Region.\n\nOb "
                   "Mittagstisch, Abendessen oder Feier im kleinen Kreis: Bei uns sind Sie richtig."),
            B("hours", [{"days": "Dienstag–Freitag", "time": "11:30–14:30 und 17:30–22:00 Uhr"},
                        {"days": "Samstag", "time": "17:30–23:00 Uhr"},
                        {"days": "Sonntag", "time": "11:30–21:00 Uhr"}],
              title="Öffnungszeiten", note="Montag ist Ruhetag.", bg="soft"),
            B("gallery", title="Eindrücke"),
            B("quotes", [{"text": "Das beste Essen weit und breit – und so herzlicher Service!",
                          "name": "Vorname Nachname", "role": "Gast"}], title="Unsere Gäste sagen",
              variant="big", bg="tint"),
            B("cta", title="Wir freuen uns auf Ihren Besuch", text="Reservieren Sie Ihren Tisch ganz einfach online.",
              button_text="Tisch reservieren", button_link="/kontakt/"),
        ]),
        P("speisekarte", "Speisekarte", f"Die Speisekarte von {n}: Vorspeisen, Hauptgerichte und Desserts "
                                        "aus regionalen Zutaten.", [
            B("pricing", [{"name": "Tagessuppe", "price": "6,50 €", "features": "Fragen Sie nach unserer Suppe des Tages."},
                          {"name": "Bunter Salat", "price": "8,90 €", "features": "Mit Kernen und Hausdressing."}],
              title="Vorspeisen", text="", variant="list"),
            B("pricing", [{"name": "Gericht der Saison", "price": "16,90 €",
                           "features": "Mit Beilagen nach Wahl."},
                          {"name": "Vegetarisches Gericht", "price": "14,50 €",
                           "features": "Frisches Gemüse aus der Region."},
                          {"name": "Fisch des Tages", "price": "19,50 €",
                           "features": "Mit Kartoffeln und Kräuterbutter."}],
              title="Hauptgerichte", text="", variant="list", bg="soft"),
            B("pricing", [{"name": "Hausgemachter Kuchen", "price": "4,50 €"},
                          {"name": "Eis mit Früchten", "price": "5,90 €"}],
              title="Desserts", text="Alle Preise inklusive Mehrwertsteuer.", variant="list"),
        ]),
        P("kontakt", "Kontakt", f"Tisch reservieren bei {n}: Adresse, Telefon und Reservierungsanfrage – wir freuen uns auf Sie.", [
            B("contact", title="So finden Sie uns", text="",
              address=f"{n}\nMusterstraße 1\n12345 {o}", email="info@beispiel.de", phone=""),
            B("form", title="Tisch reservieren",
              text="Nennen Sie Tag, Uhrzeit und Anzahl der Personen. Für Gruppen ab acht Personen rufen Sie "
                   "uns am besten an.", button_text="Anfrage senden",
              thanks="Danke! Wir bestätigen Ihre Reservierung so bald wie möglich."),
        ]),
    ]


def event(n, o, w, today):
    day = today + datetime.timedelta(days=60)
    when = f"{day.day}. {('Januar Februar März April Mai Juni Juli August September Oktober November Dezember').split()[day.month - 1]} {day.year}"
    return [
        P("", "Startseite", f"{n} am {when} {w}: Programm, Tickets und Anmeldung. Seien Sie dabei!", [
            B("hero", title=n, text=f"Am {when} {w} – ein Tag voller Begegnungen, Ideen und guter Laune.",
              button_text="Jetzt anmelden", button_link="/anmeldung/"),
            B("stats", [{"value": "1", "label": "Tag"}, {"value": "20+", "label": "Programmpunkte"},
                        {"value": "500", "label": "Gäste erwartet"}], title=""),
            B("features", [
                {"icon": "🎤", "title": "Vorträge", "text": "Spannende Gäste und Themen, die bewegen."},
                {"icon": "🛠", "title": "Mitmachen", "text": "Workshops und Aktionen zum Ausprobieren."},
                {"icon": "🎶", "title": "Essen und Musik", "text": "Zum Ausklang feiern wir gemeinsam."}],
              title="Das erwartet Sie", text=""),
            B("events", [ev(day, "10:00", "Eröffnung", "Hauptbühne"), ev(day, "11:00", "Vorträge und Workshops",
                                                                             "alle Räume"),
                         ev(day, "14:00", "Mitmach-Aktionen", "Außengelände"),
                         ev(day, "18:00", "Ausklang mit Musik", "Hauptbühne")], title="Programm", bg="soft"),
            B("faq", [{"question": "Brauche ich ein Ticket?",
                       "answer": "Ja, bitte melden Sie sich an. So können wir besser planen."},
                      {"question": "Ist die Veranstaltung barrierefrei?",
                       "answer": "Ja, alle Bereiche sind stufenlos erreichbar."},
                      {"question": "Kann ich Kinder mitbringen?", "answer": "Sehr gern – Kinder haben freien Eintritt."}],
              title="Gut zu wissen"),
            B("sponsors", [{"name": "Ihr Partner"}], title="Partner und Förderer", bg="soft"),
            B("cta", title="Seien Sie dabei!", text="Sichern Sie sich jetzt Ihren Platz.",
              button_text="Jetzt anmelden", button_link="/anmeldung/"),
        ]),
        P("anmeldung", "Anmeldung", f"Tickets und Anmeldung für {n} am {when}: Preise im Überblick und Anmeldung in einer Minute.", [
            B("pricing", [{"name": "Tagesticket", "price": "15 €", "features": "Alle Vorträge\nAlle Workshops"},
                          {"name": "Ermäßigt", "price": "8 €", "note": "Schüler, Studierende",
                           "features": "Alle Vorträge\nAlle Workshops"},
                          {"name": "Kinder", "price": "frei", "note": "bis 14 Jahre", "features": "In Begleitung"}],
              title="Tickets", text=""),
            B("form", title="Anmeldung", text="Name, E-Mail und die Zahl der Personen genügen. Sie bekommen "
                                              "eine Bestätigung.", button_text="Anmelden",
              thanks="Danke für Ihre Anmeldung! Wir schicken Ihnen eine Bestätigung."),
        ]),
        P("anfahrt", "Anfahrt", f"So kommen Sie zu {n}: Adresse, Parken und Anreise mit Bus und Bahn.", [
            B("contact", title="So finden Sie uns", text="Parkplätze gibt es direkt am Gelände.",
              address=f"Veranstaltungsort\nMusterstraße 1\n12345 {o}", email="info@beispiel.de", phone=""),
            B("text", title="Mit Bus und Bahn",
              text="Die Haltestelle liegt fünf Gehminuten entfernt. Kommen Sie am besten mit dem Rad oder "
                   "öffentlich – das schont Nerven und Umwelt."),
        ]),
    ]


BUILD = {"verein": verein, "handwerk": handwerk, "praxis": praxis, "gastro": gastro, "event": event}


def build(theme, style, name, place="", primary=None, accent=None, logo=None, today=None):
    """Eine fertige Seite aus Thema und Stil. Wirft OpError bei unbekannten Angaben."""
    if theme not in THEMES:
        raise model.OpError("Unbekanntes Thema.")
    if style not in model.STYLES:
        raise model.OpError("Unbekannter Stil.")
    n = model.clean_line(name)
    if not n:
        raise model.OpError("Die Seite braucht einen Namen.")
    o = model.clean_line(place)
    w = f"in {o}" if o else "bei Ihnen vor Ort"
    pr = preset(theme)
    primary, accent = primary or pr[1], accent or pr[2]
    for c in (primary, accent):
        if not model.COLOR_RE.match(str(c)):
            raise model.OpError("Farbe bitte als #RRGGBB.")
    today = today or datetime.date.today()
    site = model.empty_site(n)
    pages = BUILD[theme](n, o or "Ort", w, today)
    st = model.STYLES[style]
    for p in pages:
        for b in p["blocks"]:
            if b["type"] == "hero":
                b["variant"] = st["hero"]
            if b["type"] == "cta":
                b["variant"] = st["cta"]
    legal = site["pages"][1:]
    legal[0]["blocks"][0]["text"] = (f"Angaben gemäß § 5 DDG:\n\n{n}\nStraße Nr.\nPLZ {o or 'Ort'}\n\n"
                                     "Vertreten durch: …\nKontakt: …")
    site["pages"] = pages + legal
    site["design"].update(primary=primary.lower(), accent=accent.lower(), style=style, font=st["font"],
                          logo=model.clean_image(logo), kind=theme)
    return site


def catalog():
    """Was der Editor zur Auswahl zeigt."""
    return {"themes": [dict(id=k, pages=[p["title"] for p in BUILD[k]("X", "Ort", "vor Ort", datetime.date.today())],
                            primary=preset(k)[1], accent=preset(k)[2], **{x: v[x] for x in ("label", "icon", "hint")})
                       for k, v in THEMES.items()],
            "styles": [dict(id=k, label=v["label"], hint=v["hint"]) for k, v in model.STYLES.items()]}
