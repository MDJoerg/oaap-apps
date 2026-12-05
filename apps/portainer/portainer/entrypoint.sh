#!/oaap/busybox sh
# Übergibt das Kennwort des lokalen Admins als Datei und startet Portainer
# gegen den Docker-Socket dieses Knotens. Portainer liest die Datei nur,
# solange es noch keinen Admin gibt; danach gilt das Kennwort in Portainer.
# Kein Port wird veröffentlicht: Portainer ist nur durch das Gateway
# erreichbar, und dort nur für den server_admin (RFC-0122 §5.3).
umask 077
BB=/oaap/busybox
if [ -z "$PORTAINER_ADMIN_PASSWORD" ]; then
  echo "PORTAINER_ADMIN_PASSWORD ist leer -- sudo oaap app config set <instanz> PORTAINER_ADMIN_PASSWORD --generate" >&2
  exit 64
fi
if [ ! -S /var/run/docker.sock ]; then
  echo "Kein Docker-Socket -- die Plattform gibt ihn nur mit dem Profil 'stacks' und --confirm-docker-socket (RFC-0122 §8)." >&2
fi
$BB printf '%s' "$PORTAINER_ADMIN_PASSWORD" > /oaap/run/admin-password
exec /portainer \
  --admin-password-file /oaap/run/admin-password \
  -H unix:///var/run/docker.sock \
  --bind :9000 \
  --bind-https 127.0.0.1:9443 \
  --tunnel-addr 127.0.0.1 \
  "$@"
