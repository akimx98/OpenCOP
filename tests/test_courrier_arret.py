"""Serveur SMTP : SIGTERM (docker stop) = sortie propre, code 0, port refermé
(note docs/notes/2026-12-17-courrier-arret-propre.md)."""

import os
import signal
import socket
import subprocess
import sys
import time


def _port_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_sigterm_arrete_proprement_le_serveur(tmp_path):
    port = _port_libre()
    env = {**os.environ, "COP_DATA_DIR": str(tmp_path), "COP_MAIL_CERT": str(tmp_path / "absent.crt"),
           "COP_MAIL_KEY": str(tmp_path / "absent.key")}
    p = subprocess.Popen([sys.executable, "-c", f"from cop_corpus import mailin; mailin.serve('127.0.0.1', {port})"],
                         env=env, stderr=subprocess.PIPE, text=True)
    try:
        assert "[mail] SMTP sur" in p.stderr.readline()   # serveur prêt (contrôleur démarré)
        time.sleep(0.2)   # le gestionnaire est posé juste après l'annonce
        with socket.create_connection(("127.0.0.1", port), timeout=2):
            pass
        p.send_signal(signal.SIGTERM)
        assert p.wait(timeout=5) == 0   # sans gestionnaire : tué par le signal (-15), ou SIGKILL de Docker en PID 1
        assert "arrêt demandé" in p.stderr.read()
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            ouvert = True
        except OSError:
            ouvert = False
        assert not ouvert   # ctl.stop() a refermé le port
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
