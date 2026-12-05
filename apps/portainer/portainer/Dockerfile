# Portainer CE, gebaut über dem offiziellen Abbild (RFC-0122 §8, D16: nur
# die Community Edition). Wir ändern nichts an Portainer. Davor liegt nur
# ein Einstiegsschritt, der das Kennwort des lokalen Admins aus den
# Geheimnissen der Instanz als Datei übergibt (--admin-password-file): So
# gibt es kein Einrichtungsfenster, in dem ein anderer den ersten Admin
# anlegen könnte (Stufe 0, M1).
#
# Das Abbild hat keine Shell. busybox (statisch) kommt nur für den
# Einstiegsschritt dazu, unter /oaap, nicht im Suchpfad.
#
# Version festgenagelt (care.rebuild: self): ein exakter Tag. Ein neues
# Portainer ist eine neue Paketversion.
FROM busybox:1.37.0-musl AS bb

FROM portainer/portainer-ce:2.45.4

COPY --from=bb /bin/busybox /oaap/busybox
COPY entrypoint.sh /oaap/entrypoint
RUN ["/oaap/busybox", "chmod", "755", "/oaap/busybox", "/oaap/entrypoint"]
RUN ["/oaap/busybox", "mkdir", "-p", "/oaap/run"]

ENTRYPOINT ["/oaap/entrypoint"]
