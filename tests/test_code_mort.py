"""Phase 3, lot (b) : code mort retiré (note docs/notes/2026-11-27-phase3-schema-code-mort.md, critères 7 et 9)."""

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "cop_corpus"
DOC = Path(__file__).resolve().parents[1] / "docs" / "architecture.md"

# Seuls appels au modèle de langage du serveur : extraction des positions (comptes rendus, Bluesky).
# La démo (demo.py) appelle le modèle directement, avec ses propres plafonds ; embed.py calcule des vecteurs.
PURPOSES = {"positions", "positions-bluesky"}
OPENAI_MODULES = {"llm.py", "demo.py", "embed.py"}

RETIRES = ["COP_BRIEFS", "COP_BRIEF_HOURS", "COP_LLM_WRITE_MODEL", "COP_SUB_AUTO_ANALYSE", "COP_SUB_ANALYSE_SINCE",
           "COP_DEMO_BOOST_UNTIL", "COP_DEMO_BOOST_PER_ACCOUNT_DAY"]


def _modules():
    for path in sorted(SRC.glob("*.py")):
        yield path.name, ast.parse(path.read_text(encoding="utf-8"))


def test_appels_ia_du_serveur_limites_a_l_extraction_des_positions():
    """Critère 7 : chaque `llm.json_call` porte un `purpose` littéral de la liste fermée ; aucun autre module
    n'importe le client OpenAI."""
    found, bad = set(), []
    for name, tree in _modules():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                called = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", None)
                if called != "json_call":
                    continue
                purpose = next((k.value for k in node.keywords if k.arg == "purpose"), None)
                if not (isinstance(purpose, ast.Constant) and purpose.value in PURPOSES):
                    bad.append(f"{name}:{node.lineno}")
                else:
                    found.add(purpose.value)
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
                if any(m.split(".")[0] == "openai" for m in mods) and name not in OPENAI_MODULES:
                    bad.append(f"{name}:{node.lineno} (import openai)")
    assert not bad, bad
    assert found == PURPOSES  # le test voit bien les appels existants


def test_reglages_retires_de_config_et_de_la_doc():
    """Critère 9 : réglages retirés ensemble de config.py et de architecture.md §7."""
    config = (SRC / "config.py").read_text(encoding="utf-8")
    doc = DOC.read_text(encoding="utf-8")
    assert [v for v in RETIRES if v in config] == []
    assert [v for v in RETIRES if v in doc] == []


def test_modules_et_fonctions_retires():
    from cop_corpus import auth, demo, live, llm, soumissions

    assert not (SRC / "briefs.py").exists() and not (SRC / "live_worker.py").read_text().count("briefs")
    for mod, names in ((soumissions, ["analyze", "compare", "analyse_tick", "pending_analysis", "ANALYSE_SYSTEM",
                                      "COMPARE_SYSTEM", "AUTO_SINCE"]),
                       (live, ["add_note", "notes"]), (auth, ["read_cookie"]), (llm, ["usage_summary", "WRITE_MODEL"]),
                       (demo, ["quote_found", "BOOST_UNTIL", "boost_active"])):
        assert [n for n in names if hasattr(mod, n)] == [], mod.__name__
