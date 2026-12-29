# Demande : pilote exploratoire sur T4 (GCP)

Destinataire : **À COMPLÉTER** (responsable de la machine). Ces commandes sont à lire avant de les lancer ; elles n'envoient rien et ne modifient rien hors du dossier du dépôt.

Tâches : T02, T03, T04 de `PLAN-TACHES-TESTS.md`. Statut : exploratoire (palier X), non réutilisable en confirmatoire.

```bash
mkdir -p pilot/t4
# 1. Sonde d'environnement (lecture seule)
python scripts/env_probe.py > pilot/t4/env.json

# 2. Sonde d'énergie (fail-closed ; UNMEASURED est un résultat valable)
pip install nvidia-ml-py   # seulement si absent ; fournit le module pynvml
python scripts/energy_probe.py 5 > pilot/t4/energy_probe.json

# 3. Tests Rust et Python (cible CPU)
(cd rust && cargo test)
(cd python && uv sync --locked && uv run pytest)

# 4. EB-JEPA épinglé, puis tests
(cd python && uv sync --locked --group world-model && uv run pytest)
```

À renvoyer par PR : les fichiers `pilot/t4/*.json`, la sortie des tests, et le fichier `python/RTX2070.md` corrigé si un réglage a dû changer. **Ne pas lancer d'entraînement long** avant instruction de Xav (T04 viendra dans une demande séparée une fois T02 et T03 lus).

Points à signaler s'ils se produisent : `torch 2.6.0` indisponible pour Python 3.12 sous Windows, `bf16_supported` à `true` ou `false`, énergie NVML `UNMEASURED`.

Particularités du T4 : machine virtuelle GCP, donc **RAPL probablement absent** (la sonde le dira) ; Turing comme la 2070, donc `float16` ; 16 Go de VRAM. La création et le coût de la machine sont du ressort de son propriétaire : rien n'est créé par cette demande.
