#!/usr/bin/env bash
# Installe l'accès bridé au rapport de santé sur le VPS (note 2026-11-29-phase4-acces-sante). Lancé depuis le Mac :
#
#   scripts/install-health-key.sh ~/.ssh/opencop_health.pub
#
# 1. copie scripts/opencop-health.sh vers /home/debian/opencop-health.sh (temporaire puis `mv`, chmod 755) ;
# 2. sauvegarde ~/.ssh/authorized_keys en authorized_keys.bak-<date> ;
# 3. AJOUTE (>>) la ligne `restrict,command="/home/debian/opencop-health.sh" <clé publique> opencop-health`,
#    seulement si la clé n'y est pas déjà ; les lignes existantes ne sont jamais réécrites ;
# 4. affiche l'empreinte (sha256) des octets existants avant et après : elles doivent être identiques.
#
# Ne crée aucune clé ; ne lit qu'une clé PUBLIQUE (refuse tout fichier qui ressemble à une clé privée) ; n'affiche
# que son empreinte. Hôte : COP_VPS, comme scripts/ship.sh.
set -euo pipefail

VPS="${COP_VPS:-debian@152.228.141.68}"
CIBLE="/home/debian/opencop-health.sh"
TMP="/home/debian/.opencop-health.sh.tmp"

# Clé publique (type + base64, sans commentaire) lue dans le fichier $1 ; échoue si ce n'est pas une clé publique.
cle_publique() {
  local f="$1" contenu n
  [ -f "$f" ] || { echo "fichier introuvable : $f" >&2; return 1; }
  if grep -q "PRIVATE KEY" "$f"; then
    echo "refusé : $f ressemble à une clé PRIVÉE (attendu : le fichier .pub)" >&2
    return 1
  fi
  n=$(grep -c . "$f" || true)
  [ "$n" = 1 ] || { echo "refusé : $f doit contenir une seule ligne" >&2; return 1; }
  contenu=$(grep . "$f")
  if [[ ! "$contenu" =~ ^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp256|ecdsa-sha2-nistp384|ecdsa-sha2-nistp521)\ ([A-Za-z0-9+/]+=*)(\ .*)?$ ]]; then
    echo "refusé : $f n'est pas une clé publique OpenSSH" >&2
    return 1
  fi
  printf '%s %s\n' "${BASH_REMATCH[1]}" "${BASH_REMATCH[2]}"
}

# Ligne à ajouter à authorized_keys (le commentaire d'origine, qui peut nommer le poste, est remplacé).
ligne_autorisee() {
  local cle
  cle=$(cle_publique "$1") || return 1
  printf 'restrict,command="%s" %s opencop-health\n' "$CIBLE" "$cle"
}

# Script exécuté sur le VPS (envoyé sur l'entrée standard de `bash -s`) ; valeurs passées par printf %q (aucune
# interprétation). Arguments : ligne à ajouter, clé (type + base64), script installé, copie temporaire.
# Clé déjà présente sur une ligne SANS la commande forcée : refus (code 3) avant toute modification.
script_distant() {
  printf 'LIGNE=%q\nCLE=%q\nCIBLE=%q\nTMP=%q\n' "$1" "$2" "$3" "$4"
  cat <<'DISTANT'
set -euo pipefail
AK="$HOME/.ssh/authorized_keys"
# (second grep sans -q : il lit tout, le premier ne reçoit jamais SIGPIPE, ce que pipefail compterait comme échec)
if grep -F -- "$CLE" "$AK" | grep -vF -- "command=\"$CIBLE\"" >/dev/null; then
  rm -f "$TMP"
  echo "  REFUS : cette clé figure déjà dans authorized_keys sur une ligne sans command=\"$CIBLE\" (accès non bridé) ;" >&2
  echo "  retirer ou corriger cette ligne à la main, puis relancer. authorized_keys et le script installé n'ont pas été modifiés." >&2
  exit 3
fi
mv -f "$TMP" "$CIBLE"
chmod 755 "$CIBLE"
TAILLE=$(wc -c < "$AK" | tr -d ' ')
AVANT=$(sha256sum < "$AK" | cut -c1-64)
echo "  avant : $(wc -l < "$AK") ligne(s), $TAILLE octets, sha256 $AVANT"
BAK="$AK.bak-$(date +%Y%m%d-%H%M%S)"
cp -p "$AK" "$BAK"
echo "  sauvegarde : $BAK"
if grep -qF -- "$CLE" "$AK"; then
  echo "  clé déjà présente (avec la commande forcée) : rien ajouté"
else
  # Fichier sans fin de ligne finale : on en ajoute une, sans toucher aux octets existants.
  if [ "$TAILLE" -gt 0 ] && [ -n "$(tail -c 1 "$AK")" ]; then printf '\n' >> "$AK"; fi
  printf '%s\n' "$LIGNE" >> "$AK"
  echo "  ligne ajoutée"
fi
APRES=$(head -c "$TAILLE" "$AK" | sha256sum | cut -c1-64)
echo "  après : $(wc -l < "$AK") ligne(s) ; sha256 des $TAILLE premiers octets $APRES"
if [ "$AVANT" = "$APRES" ]; then
  echo "  lignes existantes inchangées"
else
  echo "  ATTENTION : les lignes existantes ont changé ; sauvegarde : $BAK" >&2
  exit 1
fi
DISTANT
}

main() {
  [ $# = 1 ] || { echo "usage : $0 <chemin de la clé PUBLIQUE (.pub)>" >&2; exit 2; }
  cd "$(dirname "${BASH_SOURCE[0]}")/.."
  local ligne cle
  ligne=$(ligne_autorisee "$1")
  cle=$(cle_publique "$1")
  echo "clé : $(ssh-keygen -lf "$1" 2>/dev/null || echo 'empreinte non calculée')"
  bash -n scripts/opencop-health.sh

  echo "▶ copie du script de santé vers $VPS:$CIBLE"
  scp -q -o ConnectTimeout=15 scripts/opencop-health.sh "$VPS:$TMP"

  echo "▶ authorized_keys : sauvegarde puis ajout"
  script_distant "$ligne" "$cle" "$CIBLE" "$TMP" | ssh -o ConnectTimeout=15 "$VPS" bash -s

  echo "▶ à vérifier : ssh -i <clé privée> $VPS 'id; ls /'  → doit renvoyer le rapport JSON, pas la commande"
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  main "$@"
fi
