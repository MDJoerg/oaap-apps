# RFC-0146 Stufen 1-4: Node-RED auf einen exakten Tag festgenagelt, die geprüften
# Zusatzknoten (D3) mit exakten Versionen eingebaut.
FROM nodered/node-red:5.0.10

RUN npm install --no-audit --no-fund --omit=dev --save-exact \
      passport-openidconnect@0.1.2 @flowfuse/node-red-dashboard@1.39.0

# Erst nach npm install: sonst räumt npm das nicht gelistete Paket wieder weg.
COPY --chown=node-red:node-red oaap-setup/package.json oaap-setup/index.js oaap-setup/door.js oaap-setup/config.js \
     oaap-setup/git.js oaap-setup/steps.js oaap-setup/targets.js \
     /usr/src/node-red/node_modules/@oaap/node-red-setup/
# RFC-0146 Stufe 2: die Knoten zu den Türen der Plattform (§12.3).
COPY --chown=node-red:node-red oaap-nodes/package.json oaap-nodes/platform.js oaap-nodes/platform.html oaap-nodes/doors.js      /usr/src/node-red/node_modules/@oaap/node-red-platform/
COPY --chown=node-red:node-red settings.js /usr/src/node-red/oaap-settings.js

# F5: die eingebaute Prüfung des Abbilds verlangt /data/settings.js und meldet
# sonst „unhealthy“. Diese fragt die Anmeldeseite des Editors.
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD node -e "fetch('http://127.0.0.1:1880/editor/auth/login').then(r=>process.exit(r.ok?0:1),()=>process.exit(1))"

CMD ["node", "--max-old-space-size=256", "node_modules/node-red/red.js", "--userDir", "/data", "--settings", "/usr/src/node-red/oaap-settings.js"]
