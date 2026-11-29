#!/bin/bash
# Écrit le rapport de santé de l'hôte pour /healthz/report (note 2026-11-29-phase4-acces-sante).
# Lancé toutes les 10 min par le timer systemd opencop-health (deploy/systemd/), en tant que debian.
# Lance /home/debian/opencop-health.sh (lecture seule) vers un temporaire ; data/health_host.json (644, lu par le
# conteneur du site) n'est remplacé que si la sortie est non vide, est un objet JSON et n'est pas
# {"erreur": "occupe"} : jamais de fichier à moitié écrit. Aucune sortie.
# Variables _OPENCOP_HEALTH_DATA et _OPENCOP_HEALTH_SCRIPT : réservées aux tests (chemins de substitution).
set -u
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

{
  D="${_OPENCOP_HEALTH_DATA:-/home/debian/RAG_cop_climat/data}"
  S="${_OPENCOP_HEALTH_SCRIPT:-/home/debian/opencop-health.sh}"
  T="$D/health_host.json.tmp"
  "$S" > "$T" && [ -s "$T" ] \
    && python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if isinstance(d,dict) and d.get("erreur")!="occupe" else 1)' "$T" \
    && chmod 644 "$T" && mv -f "$T" "$D/health_host.json"
  rm -f "$T"
} >/dev/null 2>&1
exit 0
