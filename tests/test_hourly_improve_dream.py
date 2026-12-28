"""Training rows for the night dream from the hourly loop's attempts."""

from __future__ import annotations

import json
from pathlib import Path

from hourly_world import GOOD, MOD, NOOP, make_deps, make_remote, policy, repo_row

from agora_control.cli import main
from agora_control.hourly_improve import dream_export, runner


def test_passing_answers_become_examples_and_a_pass_against_a_failure_a_preference_pair(tmp_path: Path, capsys) -> None:
    make_remote(tmp_path, "xaviercallens/proj", {"pkg/mod.py": MOD})
    deps, _, _ = make_deps(tmp_path, answers=[NOOP, GOOD])
    runner.run_once(deps, policy(), [repo_row("xaviercallens/proj")])
    deps.ledger.append("attempt", deps.now(), repo="o/r", attempt_id="old", run_id="none", draws=[{"draw": 0, "ok": True}])  # no saved prompt: skipped
    deps.ledger.append("attempt", deps.now(), repo="o/r", attempt_id="dry", run_id="none", draws=[{"draw": 0, "ok": True}], dry_run=True)
    dream = tmp_path / "dream"
    dream.mkdir()
    (dream / dream_export.SFT_FILE).write_text('{"scenario_id": "S1"}\nnot json\n', encoding="utf-8")
    assert dream_export.export(deps.state_dir, dream) == {dream_export.SFT_FILE: 1, dream_export.DPO_FILE: 1}
    sft = [json.loads(x) for x in (dream / dream_export.SFT_FILE).read_text(encoding="utf-8").splitlines()[2:]]
    dpo = [json.loads(x) for x in (dream / dream_export.DPO_FILE).read_text(encoding="utf-8").splitlines()]
    assert sft[0]["messages"][2]["content"] == GOOD and sft[0]["epistemic_tier"] == "C" and "pkg/mod.py" in sft[0]["messages"][1]["content"]
    assert dpo[0]["chosen"] == GOOD and dpo[0]["rejected"] == NOOP
    assert dream_export.export(deps.state_dir, dream) == {dream_export.SFT_FILE: 0, dream_export.DPO_FILE: 0}  # once
    assert main(["autonomy", "export-dream", "--state-dir", str(deps.state_dir), "--dream-dir", str(dream)]) == 0
    assert json.loads(capsys.readouterr().out)["added"] == {dream_export.SFT_FILE: 0, dream_export.DPO_FILE: 0}
