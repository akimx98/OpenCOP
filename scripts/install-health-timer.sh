#!/usr/bin/env bash
# Installe le timer systemd du rapport de santé de l'hôte sur le VPS (note 2026-11-29-phase4-acces-sante).
# Le VPS n'a pas cron (on ne l'installe pas : des crontabs dormantes d'autres projets se mettraient à tourner).
# Lancé depuis le Mac, idempotent :
#
#   scripts/install-health-timer.sh
#
# 1. copie scripts/opencop-health-write.sh en /home/debian/opencop-health-write.sh (temporaire puis mv, 755) ;
# 2. installe deploy/systemd/opencop-health.{service,timer} en /etc/systemd/system (root:root, 644) seulement
#    s'ils sont absents ou différents ; daemon-reload ; enable --now du timer ;
# 3. supprime /etc/cron.d/opencop-health s'il existe (notre ancien fichier, inerte) ;
# 4. affiche la liste des timers et les unités opencop avant et après.
#
# Ne touche à aucune autre unité ni aucun autre fichier. Hôte : COP_VPS, comme ship.sh.
set -euo pipefail

VPS="${COP_VPS:-debian@152.228.141.68}"
ECRIT="scripts/opencop-health-write.sh"
UNITES=(opencop-health.service opencop-health.timer)
CIBLE_ECRIT="/home/debian/opencop-health-write.sh"
TMP_DIR="/home/debian/.opencop-health-timer.tmp"

# Script exécuté sur le VPS (entrée standard de `bash -s`) ; $1 = dossier temporaire où sont déposés les fichiers.
script_distant() {
  printf 'TMP=%q\nCIBLE_ECRIT=%q\n' "$1" "$2"
  cat <<'DISTANT'
set -euo pipefail
trap 'rm -rf "$TMP"' EXIT
ETC="${_OPENCOP_ETC:-/etc/systemd/system}"
echo "  avant : $(ls "$ETC" | grep opencop | tr '\n' ' ')"
systemctl list-timers opencop-health.timer --no-pager || true
[ -x /home/debian/opencop-health.sh ] || echo "  ATTENTION : /home/debian/opencop-health.sh absent (scripts/install-health-key.sh)" >&2
cp "$TMP/opencop-health-write.sh" "$CIBLE_ECRIT.new"
chmod 755 "$CIBLE_ECRIT.new"
mv -f "$CIBLE_ECRIT.new" "$CIBLE_ECRIT"
echo "  $CIBLE_ECRIT posé"
for u in opencop-health.service opencop-health.timer; do
  if [ -f "$ETC/$u" ] && cmp -s "$TMP/$u" "$ETC/$u"; then
    echo "  $ETC/$u identique : rien à faire"
  else
    sudo install -m 644 -o root -g root "$TMP/$u" "$ETC/$u"
    echo "  $ETC/$u installé"
  fi
done
sudo systemctl daemon-reload
sudo systemctl enable --now opencop-health.timer
CRON="${_OPENCOP_CRON:-/etc/cron.d/opencop-health}"
if [ -e "$CRON" ]; then
  sudo rm -f "$CRON"
  echo "  $CRON supprimé (inerte : le VPS n'a pas cron)"
fi
echo "  après : $(ls "$ETC" | grep opencop | tr '\n' ' ')"
systemctl list-timers opencop-health.timer --no-pager || true
DISTANT
}

main() {
  [ $# = 0 ] || { echo "usage : $0 (sans argument)" >&2; exit 2; }
  cd "$(dirname "${BASH_SOURCE[0]}")/.."
  local f
  for f in "$ECRIT" "${UNITES[@]/#/deploy/systemd/}"; do
    [ -f "$f" ] || { echo "fichier introuvable : $f" >&2; exit 1; }
  done

  echo "▶ copie vers $VPS:$TMP_DIR"
  ssh -o ConnectTimeout=15 "$VPS" "rm -rf '$TMP_DIR' && mkdir -m 700 '$TMP_DIR'"
  scp -q -o ConnectTimeout=15 "$ECRIT" "deploy/systemd/${UNITES[0]}" "deploy/systemd/${UNITES[1]}" "$VPS:$TMP_DIR/"

  echo "▶ installation"
  script_distant "$TMP_DIR" "$CIBLE_ECRIT" | ssh -o ConnectTimeout=15 "$VPS" bash -s

  echo "▶ à vérifier dans 10 min : ssh $VPS 'ls -l /home/debian/RAG_cop_climat/data/health_host.json'"
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  main "$@"
fi
