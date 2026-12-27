"""The record of a node (`noeud.yaml`): what was measured, by whom, and what is still unknown.

Rules written into code, from the preregistration of the node:
- `null` instead of an optimistic status; a value that is not established stays `null`;
- the technical level (proof closed) and the credited level (statement compared with its source by a human) are two fields; the credited level
  is `null` until a human has compared, and a tool never writes it;
- `palier` (the tier) is set by a human only: a tool refuses to write it, and the checker refuses any value that comes with a model's name;
- `verificateur` must be of another model family than `producteur`; when it is the same family the field stays empty and the reserve is written;
- a record only grows: a value that was established cannot be changed or removed by a later write.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from agora_control.node_fidelity.families import distinct, is_model

HUMAN_FIELDS = ("niveau_credite", "palier")
REQUIRED_KEYS = ("noeud", "commit", "compile", "compare_humain", "mutation", "instances", "jouet", "niveau_technique", "niveau_credite", "ecart", "totalisations", "palier", "reserves")
SAME_FAMILY_RESERVE = "audit by the same model family as the producer of the proof"


def blank_record(noeud: str, commit: str | None = None) -> dict[str, Any]:
    """A record in which nothing is established."""
    return {
        "noeud": noeud,
        "commit": commit,
        "compile": {"etat": None, "lean": None, "axiomes": None, "par": None, "date": None},
        "compare_humain": {"etat": "non", "source": None, "par": None},
        "mutation": {"essayes": 0, "tues": None, "survivants": None, "non_concluants": None, "producteur": None, "verificateur": None},
        "instances": [],
        "jouet": {"id": None, "prereg_sha256": None, "verdicts": {}},
        "niveau_technique": None,
        "niveau_credite": None,
        "ecart": None,
        "taxonomie_T1_T6": {f"T{i}": None for i in range(1, 7)},
        "totalisations": [],
        "definitions_locales": None,
        "palier": None,
        "reserves": [],
    }


def set_verifier(block: dict[str, Any], producer: str, verifier: str, reserves: list[str]) -> None:
    """Fill `producteur` and, only if it is another family, `verificateur`; otherwise leave it empty and record the reserve."""
    block["producteur"] = producer
    if distinct(producer, verifier):
        block["verificateur"] = verifier
    else:
        block["verificateur"] = None
        if SAME_FAMILY_RESERVE not in reserves:
            reserves.append(SAME_FAMILY_RESERVE)


def _walk_blocks(doc: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    blocks: list[tuple[str, dict[str, Any]]] = []
    if isinstance(doc.get("mutation"), dict):
        blocks.append(("mutation", doc["mutation"]))
    for i, inst in enumerate(doc.get("instances") or []):
        if isinstance(inst, dict):
            blocks.append((f"instances[{i}]", inst))
    return blocks


def validate(doc: Any) -> list[str]:
    """Problems found in a record; an empty list means the rules above hold (not that anything is true)."""
    if not isinstance(doc, dict):
        return ["the record must be a mapping"]
    errors = [f"missing key '{k}'" for k in REQUIRED_KEYS if k not in doc]
    if doc.get("palier") is not None:
        errors.append("palier must be null: it is set by a human, outside the tools")
    credited, human = doc.get("niveau_credite"), doc.get("compare_humain") or {}
    if credited is not None and not (human.get("etat") == "oui" and human.get("par")):
        errors.append("niveau_credite is set but compare_humain does not name a human who compared the statements")
    if human.get("par") and is_model(str(human["par"])):
        errors.append("compare_humain.par names a model, not a human")
    for where, block in _walk_blocks(doc):
        if block.get("verificateur") and not distinct(block.get("producteur"), block["verificateur"]):
            errors.append(f"{where}: verificateur is of the same family as producteur (or producteur is missing); the field must stay empty")
    comp = doc.get("compile") or {}
    if comp.get("etat") == "oui" and not (comp.get("par") and comp.get("date") and comp.get("axiomes") is not None):
        errors.append("compile.etat is 'oui' without who, when and the axioms")
    return errors


def append_only_violations(old: Any, new: Any, path: str = "") -> list[str]:
    """Places where `new` changes or removes a value that `old` had established (not null, not empty)."""
    out: list[str] = []
    if old is None or old == [] or old == {}:
        return out
    if isinstance(old, dict):
        if not isinstance(new, dict):
            return [f"{path or '/'}: a mapping was replaced"]
        for key, value in old.items():
            if key not in new:
                if value not in (None, [], {}):
                    out.append(f"{path}/{key}: removed")
            else:
                out += append_only_violations(value, new[key], f"{path}/{key}")
        return out
    if isinstance(old, list):
        if not isinstance(new, list) or len(new) < len(old):
            return [f"{path}: a list lost entries"]
        for i, value in enumerate(old):
            out += append_only_violations(value, new[i], f"{path}[{i}]")
        return out
    return [] if old == new else [f"{path}: {old!r} was changed to {new!r}"]


def dump(doc: dict[str, Any]) -> str:
    return yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, default_flow_style=False)


def load(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def write_new(path: Path, doc: dict[str, Any], *, previous: dict[str, Any] | None = None) -> None:
    """Write a record. Refuses an invalid one, a `palier`, or a change to what the previous record had established. Never overwrites a file."""
    problems = validate(doc) + (append_only_violations(previous, doc) if previous is not None else [])
    if problems:
        raise ValueError("; ".join(problems))
    with path.open("x", encoding="utf-8") as f:
        f.write(dump(doc))
