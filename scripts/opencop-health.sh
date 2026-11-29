#!/usr/bin/env bash
# Rapport de santé d'OpenCOP, en JSON, pour la surveillance à distance (note 2026-11-29-phase4-acces-sante).
#
# Installé en COPIE dans /home/debian/opencop-health.sh par scripts/install-health-key.sh (jamais par ship.sh), et
# lancé comme commande forcée d'une clé SSH dédiée (`restrict,command="/home/debian/opencop-health.sh"`).
#
# Sécurité : n'accepte aucun argument et ignore la commande demandée par le client SSH (elle n'est jamais lue) ;
# n'écrit rien ; ne lit jamais l'entrée standard (toutes les commandes reçoivent /dev/null). Sortie : un seul objet
# JSON, même en cas d'échec d'une partie (champ `erreur`), d'où `set -u` sans `set -e`.
# Délais : chaque partie au plus 20 s, et un budget global de 60 s (une partie qui n'a plus de temps est sautée).
set -u
set -o pipefail
# Environnement fixe : PATH connu, langue C (les variables LC_* et LANG transmises par le client SSH sont écrasées).
# _OPENCOP_HEALTH_TEST_PATH : RÉSERVÉE AUX TESTS (faux docker, sudo… placés devant le PATH fixe). Elle ne peut pas
# venir d'un client SSH : sshd n'accepte que les variables listées dans AcceptEnv (Debian : LANG LC_*).
export PATH="${_OPENCOP_HEALTH_TEST_PATH:+${_OPENCOP_HEALTH_TEST_PATH}:}/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
export LC_ALL=C LANG=C
unset _OPENCOP_HEALTH_TEST_PATH

# Une exécution à la fois : verrou sur le script lui-même (lecture seule, aucun fichier écrit).
exec 9<"$0"
flock -n 9 || { printf '{"erreur": "occupe"}\n'; exit 0; }

DIR="/home/debian/RAG_cop_climat"
URL="https://opencop.org"
BUDGET=55          # secondes ; l'assemblage du JSON tient dans les 5 dernières
START=$SECONDS

# Délai d'une partie : 20 s au plus, et jamais au-delà du budget global. 0 : plus de temps.
delai() {
  local reste=$((BUDGET - (SECONDS - START)))
  [ "$reste" -gt 20 ] && reste=20
  [ "$reste" -lt 0 ] && reste=0
  echo "$reste"
}

# Lance une commande bornée dans le temps, entrée fermée ; sortie standard seulement (stderr jeté).
borne() {
  local d
  d=$(delai)
  if [ "$d" -le 0 ]; then echo "__SAUTE__"; return 124; fi
  timeout -k 2 "$d" "$@" </dev/null 2>/dev/null
}

if ! cd "$DIR" 2>/dev/null; then
  CD_ERR="repertoire $DIR introuvable"
else
  CD_ERR=""
fi

# 1. conteneurs cop31-*
P_PS=$(borne sudo docker ps -a --filter "name=cop31-" --format '{{.Names}}	{{.State}}	{{.Status}}	{{.RunningFor}}')
R_PS=$?

# 2. mémoire du cgroup de chaque conteneur actif (noms filtrés : jamais de nom arbitraire passé à docker)
P_MEM=""
while IFS=$'\t' read -r nom etat _; do
  [[ "$nom" =~ ^cop31-[A-Za-z0-9_-]+$ ]] || continue
  [ "$etat" = "running" ] || continue
  sortie=$(borne sudo docker exec "$nom" sh -c \
    'cat /sys/fs/cgroup/memory.stat; echo @@; cat /sys/fs/cgroup/memory.max; echo @@; cat /sys/fs/cgroup/memory.events')
  P_MEM+="##${nom}"$'\n'"${sortie}"$'\n'
done <<< "$P_PS"

# 3. codes de sortie des conteneurs sur 26 h (journal du démon Docker)
if [ "$(delai)" -le 0 ]; then
  P_EXIT="__SAUTE__"
else
  P_EXIT=$(borne sudo journalctl -u docker --since "26 hours ago" --no-pager -o cat | grep -oE 'exitCode[^0-9]{0,5}[0-9]+')
fi

# 4. sondes HTTP publiques
P_HZ=$(borne curl -s -o /dev/null -m 10 -w '%{http_code} %{time_total}' "$URL/healthz")
P_HZD=$(borne curl -s -o /dev/null -m 10 -w '%{http_code} %{time_total}' "$URL/healthz/deep")

# 5. rapport de l'application (base en lecture seule, dans le conteneur du site)
P_APP=$(borne sudo docker compose -f deploy/docker-compose.yml exec -T app cop health)
R_APP=$?

export CD_ERR P_PS R_PS P_MEM P_EXIT P_HZ P_HZD P_APP R_APP
DUREE=$((SECONDS - START))
export DUREE

if ! command -v python3 >/dev/null 2>&1; then
  printf '{"erreur": "python3 absent de l\x27hote", "duree_s": %s}\n' "$DUREE"
  exit 0
fi

timeout -k 2 5 python3 - <<'PY' || printf '{"erreur": "assemblage du rapport en echec"}\n'
import json, os, re

def env(k):
    return os.environ.get(k, "")

def saute(v):
    return v.strip() == "__SAUTE__"

out = {"duree_s": int(env("DUREE") or 0)}
if env("CD_ERR"):
    out["erreur_repertoire"] = env("CD_ERR")

# conteneurs
if saute(env("P_PS")):
    out["conteneurs"] = {"erreur": "délai global dépassé"}
elif env("R_PS") != "0":
    out["conteneurs"] = {"erreur": f"docker ps : code {env('R_PS')}"}
else:
    lignes = [l.split("\t") for l in env("P_PS").splitlines() if l.strip()]
    out["conteneurs"] = [{"nom": c[0], "etat": c[1] if len(c) > 1 else None,
                          "statut": c[2] if len(c) > 2 else None, "cree": c[3] if len(c) > 3 else None}
                         for c in lignes if re.fullmatch(r"cop31-[A-Za-z0-9_-]+", c[0])]

# mémoire
mem = {}
for bloc in env("P_MEM").split("##")[1:]:
    nom, _, reste = bloc.partition("\n")
    if saute(reste):
        mem[nom] = {"erreur": "délai global dépassé"}
        continue
    parts = reste.split("@@")
    if len(parts) < 3:
        mem[nom] = {"erreur": "cgroup illisible"}
        continue
    stat = dict(l.split(None, 1) for l in parts[0].splitlines() if len(l.split()) == 2)
    events = dict(l.split(None, 1) for l in parts[2].splitlines() if len(l.split()) == 2)
    mx = parts[1].strip()
    def n(v):
        try:
            return int(v)
        except (TypeError, ValueError):
            return None
    mem[nom] = {"anon_mo": (n(stat.get("anon")) or 0) >> 20, "file_mo": (n(stat.get("file")) or 0) >> 20,
                "max_mo": (n(mx) >> 20) if n(mx) is not None else mx[:20],
                "evenements": {k: n(v) for k, v in events.items() if k in ("low", "high", "max", "oom", "oom_kill")}}
out["memoire"] = mem

# codes de sortie (grep sans résultat : code 1, ce n'est pas une erreur)
if saute(env("P_EXIT")):
    out["codes_sortie_26h"] = {"erreur": "délai global dépassé"}
else:
    codes = {}
    for m in re.finditer(r"(\d+)\s*$", env("P_EXIT"), re.M):
        codes[m.group(1)] = codes.get(m.group(1), 0) + 1
    out["codes_sortie_26h"] = codes

# sondes HTTP
for cle, var in (("healthz", "P_HZ"), ("healthz_deep", "P_HZD")):
    v = env(var).split()
    if v and v[0] != "__SAUTE__":
        try:
            out[cle] = {"statut": int(v[0]), "duree_s": round(float(v[1]), 3) if len(v) > 1 else None}
        except ValueError:
            out[cle] = {"erreur": "réponse illisible"}
    else:
        out[cle] = {"erreur": "délai global dépassé" if v else "pas de réponse"}

# rapport de l'application
brut = env("P_APP").strip()
if saute(brut):
    out["application"] = {"erreur": "délai global dépassé"}
else:
    try:
        out["application"] = json.loads(brut)
    except ValueError:
        out["application"] = {"erreur": f"cop health : code {env('R_APP')}, sortie non JSON ({len(brut)} car.)"}

print(json.dumps(out))   # ASCII : sortie sûre quelle que soit la langue (LC_ALL=C)
PY
exit 0
