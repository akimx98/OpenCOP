#!/usr/bin/env bash
# Installe le cron du rapport de santé de l'hôte sur le VPS (note 2026-11-29-phase4-acces-sante). Lancé depuis le Mac :
#
#   scripts/install-health-cron.sh
#
# 1. copie scripts/opencop-health-cron vers un temporaire sur le VPS ;
# 2. l'installe en /etc/cron.d/opencop-health (root:root, 644) seulement s'il est absent ou différent ;
# 3. affiche `ls /etc/cron.d` avant et après : un seul fichier ajouté (ou aucun s'il était déjà là).
#
# Ne touche à aucun autre fichier de /etc/cron.d ; ne lit ni n'écrit aucun secret. Hôte : COP_VPS, comme ship.sh.
set -euo pipefail

VPS="${COP_VPS:-debian@152.228.141.68}"
SOURCE="scripts/opencop-health-cron"
CIBLE="/etc/cron.d/opencop-health"
TMP="/home/debian/.opencop-health-cron.tmp"

# Contrôles locaux du fichier cron : fin de ligne finale (sinon cron ignore la dernière ligne), aucun « % ».
verifier() {
  local f="$1"
  [ -f "$f" ] || { echo "fichier introuvable : $f" >&2; return 1; }
  [ -z "$(tail -c 1 "$f")" ] || { echo "refusé : $f doit finir par une fin de ligne" >&2; return 1; }
  if grep -v '^#' "$f" | grep -q '%'; then
    echo "refusé : « % » dans une ligne de $f (cron le change en fin de ligne)" >&2
    return 1
  fi
}

# Script exécuté sur le VPS (entrée standard de `bash -s`) ; valeurs passées par printf %q.
script_distant() {
  printf 'CIBLE=%q\nTMP=%q\n' "$1" "$2"
  cat <<'DISTANT'
set -euo pipefail
trap 'rm -f "$TMP"' EXIT
echo "  /etc/cron.d avant : $(ls /etc/cron.d | tr '\n' ' ')"
[ -x /home/debian/opencop-health.sh ] || echo "  ATTENTION : /home/debian/opencop-health.sh absent (scripts/install-health-key.sh)" >&2
if [ -f "$CIBLE" ] && cmp -s "$TMP" "$CIBLE"; then
  echo "  $CIBLE identique : rien à faire"
else
  sudo install -m 644 -o root -g root "$TMP" "$CIBLE"
  echo "  $CIBLE installé"
fi
echo "  /etc/cron.d après : $(ls /etc/cron.d | tr '\n' ' ')"
ls -l "$CIBLE"
DISTANT
}

main() {
  [ $# = 0 ] || { echo "usage : $0 (sans argument)" >&2; exit 2; }
  cd "$(dirname "${BASH_SOURCE[0]}")/.."
  verifier "$SOURCE"

  echo "▶ copie de $SOURCE vers $VPS:$TMP"
  scp -q -o ConnectTimeout=15 "$SOURCE" "$VPS:$TMP"

  echo "▶ installation dans $CIBLE"
  script_distant "$CIBLE" "$TMP" | ssh -o ConnectTimeout=15 "$VPS" bash -s

  echo "▶ à vérifier dans 10 min : ssh $VPS 'ls -l /home/debian/RAG_cop_climat/data/health_host.json'"
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  main "$@"
fi
