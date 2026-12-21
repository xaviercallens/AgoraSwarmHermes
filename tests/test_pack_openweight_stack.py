"""Open-weight Hermes pack: fail-closed adapter decision, loopback-only Hermes profile scan, and a CPU smoke test against HiveMind's fake Ollama.

No GPU, no network, no model.  The smoke test is skipped (never passed) when no HiveMind checkout with the gateway is available.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import pack_openweight_stack as P  # noqa: E402

HIVEMIND = Path(os.environ.get("HIVEMIND_ROOT", "~/HiveMind")).expanduser()


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def make_registry(tmp: Path, verdict: str = "MET", promotable: bool = True, with_v2: bool = True) -> Path:
    """A tiny registry with one v1 adapter (+ a NOT_MET v2 sibling) whose files and receipt really hash as recorded."""
    entries = {}
    for tag, vd, pr in (("v1", verdict, promotable), ("v2", "NOT_MET", False)):
        if tag == "v2" and not with_v2:
            continue
        d = tmp / tag / "adapter"
        d.mkdir(parents=True)
        (d / "adapter_config.json").write_text('{"r": 8}')
        (d / "adapter_model.safetensors").write_bytes(b"weights-" + tag.encode())
        hashes = {n: sha((d / n).read_bytes()) for n in P.ADAPTER_FILES}
        delta = {"baseline_auroc": 0.5, "treatment_auroc": 0.7, "delta_auroc": 0.2, "ci_low": 0.1, "ci_high": 0.3, "bootstrap_unit": "cluster"}
        rec = {"domain": "quantum", "verdict": vd, "promotable": pr, "adapter_sha256": hashes, "base_model": "Qwen/Qwen2.5-Coder-7B-Instruct", "n_pos": 10, "n_neg": 10,
               "n_clusters": 12, "delta_vs_base": delta, "delta_vs_length": dict(delta, ci_low=0.01), "reasons": [] if pr else ["CI lower bound <= 0"]}
        rp = tmp / tag / "receipt.json"
        rp.write_text(json.dumps(rec))
        entries[str(d)] = {"adapter_sha256": hashes, "base_model": rec["base_model"], "path": str(d), "promotable": pr, "receipt": str(rp),
                           "receipt_file_sha256": sha(rp.read_bytes()), "verdict": vd}
    reg = tmp / "registry.json"
    reg.write_text(json.dumps({"schema": P.REGISTRY_SCHEMA, "adapters": entries}))
    return reg


def manifest(tmp: Path, **adapter) -> dict:
    m = P.merge_defaults(P.DEFAULT_MANIFEST, {"name": "t", "registry": str(tmp / "registry.json"), "hivemind_root": str(HIVEMIND),
                                             "hermes": {"home": str(tmp / "hh")}, "adapter": adapter})
    return m


# ------------------------------------------------------------------ adapter decision
def test_default_is_base_only_and_says_so(tmp_path):
    make_registry(tmp_path)
    pk = P.build_pack(manifest(tmp_path), tmp_path / "out")
    assert pk["adapter_status"] == "BASE_ONLY" and pk["ollama_tag"].endswith("-base:7b")
    card = (tmp_path / "out" / "MODEL_CARD.md").read_text()
    assert "No adapter" in card and "replication" in card.lower() and "Not claimed" in card
    assert "exit 2" in (tmp_path / "out" / "export_gguf.sh").read_text()
    assert P.verify_pack(tmp_path / "out") == []


def test_adapter_requires_explicit_ack(tmp_path):
    make_registry(tmp_path)
    d = P.decide_adapter(manifest(tmp_path, select="quantum"))
    assert d["status"] == "REJECTED" and any("acknowledge_unreplicated" in r for r in d["reasons"])
    assert d["adapter"] is None


def test_adapter_approved_with_ack_carries_warning_and_numbers(tmp_path):
    make_registry(tmp_path)
    m = manifest(tmp_path, select="quantum", acknowledge_unreplicated=True)
    pk = P.build_pack(m, tmp_path / "out")
    assert pk["adapter_status"] == "APPROVED"
    dec = json.loads((tmp_path / "out" / "adapter_decision.json").read_text())
    assert dec["replication_failed_siblings"] and any("did not replicate" in w for w in dec["warnings"])
    card = (tmp_path / "out" / "MODEL_CARD.md").read_text()
    assert "WARNING: replication" in card and "[0.100, 0.300]" in card and "NOT_MET" in card
    sh = (tmp_path / "out" / "export_gguf.sh").read_text()
    assert "merge_and_unload" in sh and "llama-quantize" in sh and "sha256sum -c" in sh and ".eval(" not in sh
    assert "CUDA_VISIBLE_DEVICES=''" in sh
    assert P.verify_pack(tmp_path / "out") == []


@pytest.mark.parametrize("kw", [{"verdict": "NOT_MET", "promotable": False}, {"verdict": "MET", "promotable": False}])
def test_non_promotable_adapter_is_refused(tmp_path, kw):
    make_registry(tmp_path, **kw)
    d = P.decide_adapter(manifest(tmp_path, select="quantum", acknowledge_unreplicated=True))
    assert d["status"] == "REJECTED" and d["adapter"] is None


def test_tampered_adapter_or_receipt_is_refused(tmp_path):
    make_registry(tmp_path)
    m = manifest(tmp_path, select="quantum", acknowledge_unreplicated=True)
    assert P.decide_adapter(m)["status"] == "APPROVED"
    next((tmp_path / "v1" / "adapter").glob("adapter_model.safetensors")).write_bytes(b"tampered")
    d = P.decide_adapter(m)
    assert d["status"] == "REJECTED" and any("changed since evaluation" in r for r in d["reasons"])


def test_missing_registry_falls_back_to_base(tmp_path):
    d = P.decide_adapter(manifest(tmp_path, select="quantum", acknowledge_unreplicated=True))
    assert d["status"] == "REJECTED" and "base models only" in " ".join(d["reasons"])


def test_unknown_selector_is_refused(tmp_path):
    make_registry(tmp_path)
    assert P.decide_adapter(manifest(tmp_path, select="nope", acknowledge_unreplicated=True))["status"] == "REJECTED"


def test_verify_detects_changed_pack_file(tmp_path):
    make_registry(tmp_path)
    P.build_pack(manifest(tmp_path), tmp_path / "out")
    (tmp_path / "out" / "MODEL_CARD.md").write_text("edited")
    assert any("changed since it was built" in p for p in P.verify_pack(tmp_path / "out"))


def test_verify_of_nothing_is_not_clean(tmp_path):
    assert P.verify_pack(tmp_path / "empty")


# ------------------------------------------------------------------ Hermes profile scan
def test_generated_profile_is_clean_and_loopback_only(tmp_path):
    make_registry(tmp_path)
    m = manifest(tmp_path)
    P.build_pack(m, tmp_path / "out")
    home = tmp_path / "hh"
    assert sorted(p.name for p in home.iterdir()) == ["config.yaml", "profile.json"]
    cfg = yaml.safe_load((home / "config.yaml").read_text())
    assert P.scan_hermes_config(cfg) == []
    assert cfg["fallback_providers"] == [] and "fallback_model" not in cfg
    assert cfg["model"]["provider"] == "custom" and cfg["model"]["base_url"] == "http://127.0.0.1:8099/v1" and cfg["model"]["default"] == "gwaya-lite"
    assert cfg["platform_toolsets"] == {"cli": []}
    # every URL anywhere in the raw text is loopback, no frontier name anywhere
    raw = (home / "config.yaml").read_text().lower()
    for url in P.URL_RE.findall(raw):
        assert P.url_is_loopback(url)
    for bad in P.FORBIDDEN_NAMES:
        assert bad not in raw


def good_cfg(tmp_path):
    P.build_pack(manifest(tmp_path), tmp_path / "out")
    return yaml.safe_load((tmp_path / "hh" / "config.yaml").read_text())


@pytest.mark.parametrize("mutate,needle", [
    (lambda c: c["model"].update(base_url="https://openrouter.ai/api/v1"), "non-loopback"),
    (lambda c: c["model"].update(base_url="http://10.0.0.5:8099/v1"), "non-loopback"),
    (lambda c: c["model"].update(base_url="http://localhost.evil.example/v1"), "non-loopback"),
    (lambda c: c["model"].update(provider="anthropic"), "provider"),
    (lambda c: c["model"].update(provider="auto"), "provider"),
    (lambda c: c["model"].update(default="anthropic/claude-opus-4.6"), "forbidden"),
    (lambda c: c.update(fallback_providers=[{"provider": "openrouter"}]), "fallback"),
    (lambda c: c.update(fallback_model={"provider": "custom"}), "fallback"),
    (lambda c: c["model"].update(api_key="sk-abcdefghijklmnop"), "key material"),
    (lambda c: c["model"].update(key_env="ANTHROPIC_API_KEY"), "environment-variable"),
    (lambda c: c.update(platform_toolsets={"cli": ["terminal"]}), "tools must be off"),
    (lambda c: c["auxiliary"]["vision"].update(base_url="https://api.example.com/v1"), "non-loopback"),
    (lambda c: c["custom_providers"].append({"name": "x", "base_url": "http://[::2]:1/v1"}), "non-loopback"),
])
def test_scan_catches_bad_configs(tmp_path, mutate, needle):
    cfg = good_cfg(tmp_path)
    mutate(cfg)
    assert any(needle in f for f in P.scan_hermes_config(cfg)), P.scan_hermes_config(cfg)


def test_scan_fails_closed_on_empty():
    assert P.scan_hermes_config({}) and P.scan_hermes_config(None) and P.scan_hermes_config("x")


def test_scan_dir_flags_credential_files(tmp_path):
    make_registry(tmp_path)
    P.build_pack(manifest(tmp_path), tmp_path / "out")
    (tmp_path / "hh" / ".env").write_text("OPENROUTER_API_KEY=x\n")
    assert any("unexpected files" in f for f in P.scan_hermes_dir(tmp_path / "hh"))
    assert any("hermes:" in p for p in P.verify_pack(tmp_path / "out"))


def test_loopback_helpers():
    assert P.is_loopback_host("127.0.0.1") and P.is_loopback_host("::1") and P.is_loopback_host("localhost") and P.is_loopback_host("127.1.2.3")
    assert not P.is_loopback_host("0.0.0.0") and not P.is_loopback_host("example.com") and not P.is_loopback_host("")
    assert P.url_is_loopback("http://127.0.0.1:8099/v1") and not P.url_is_loopback("https://openrouter.ai/api/v1") and not P.url_is_loopback("127.0.0.1:8099")


def test_shared_hermes_home_is_never_a_target(tmp_path):
    for bad in (P.SHARED_HERMES_HOME, P.SHARED_HERMES_HOME / "sub", P.SHARED_HERMES_HOME.parent):
        with pytest.raises(P.PackError):
            P.assert_not_shared_home(bad)
    m = manifest(tmp_path)
    m["hermes"]["home"] = str(P.SHARED_HERMES_HOME)
    with pytest.raises(P.PackError):
        P.build_pack(m, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_manifest_refuses_non_loopback(tmp_path):
    for key, val in (("host", "0.0.0.0"), ("ollama_url", "http://192.168.1.4:11434")):
        f = tmp_path / "m.json"
        f.write_text(json.dumps({"schema": P.MANIFEST_SCHEMA, "gateway": {key: val}}))
        with pytest.raises(P.PackError):
            P.load_manifest(f)
    f.write_text(json.dumps({"schema": "wrong"}))
    with pytest.raises(P.PackError):
        P.load_manifest(f)


def test_launch_config_and_scripts(tmp_path):
    make_registry(tmp_path)
    P.build_pack(manifest(tmp_path), tmp_path / "out")
    launch = json.loads((tmp_path / "out" / "gateway_launch.json").read_text())
    assert launch["argv"][2] == "serve" and "--allow-nonlocal" not in launch["argv"] and launch["argv"][launch["argv"].index("--host") + 1] == "127.0.0.1"
    assert "kill -TERM" in (tmp_path / "out" / "stop_gateway.sh").read_text() and "pkill" not in (tmp_path / "out" / "stop_gateway.sh").read_text()
    assert "PARAMETER temperature" in (tmp_path / "out" / "Modelfile").read_text()


def test_cli_exit_codes(tmp_path, capsys):
    make_registry(tmp_path)
    mf = tmp_path / "m.json"
    mf.write_text(json.dumps({"schema": P.MANIFEST_SCHEMA, "name": "t", "registry": str(tmp_path / "registry.json"), "hermes": {"home": str(tmp_path / "hh")},
                              "adapter": {"select": "quantum"}}))
    out = tmp_path / "out"
    assert P.main(["plan", "--manifest", str(mf), "--out", str(out)]) == 0
    assert P.main(["plan", "--manifest", str(mf), "--out", str(out), "--strict"]) == 2  # adapter requested but refused
    assert P.main(["verify", "--out", str(out)]) == 0
    assert P.main(["verify", "--out", str(tmp_path / "none")]) == 2
    assert P.main(["scan-hermes", str(tmp_path / "hh" / "config.yaml")]) == 0


def test_no_dot_eval_in_new_code():
    for name in ("pack_openweight_stack.py", "smoke_openweight_stack.py"):
        assert ".eval()" not in (ROOT / "scripts" / name).read_text()


# ------------------------------------------------------------------ smoke test (needs HiveMind's gateway + sandbox)
HAS_HM = (HIVEMIND / "scripts" / "gwaya_lite.py").is_file() and (HIVEMIND / "scripts" / "e16_fake_ollama.py").is_file()


@pytest.mark.skipif(not HAS_HM, reason="no HiveMind checkout (set HIVEMIND_ROOT)")
def test_smoke_against_fake_ollama(tmp_path):
    make_registry(tmp_path)
    P.build_pack(manifest(tmp_path), tmp_path / "out")
    env = dict(os.environ, CUDA_VISIBLE_DEVICES="", HIVEMIND_ROOT=str(HIVEMIND))
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "smoke_openweight_stack.py"), "--pack-out", str(tmp_path / "out")], capture_output=True, text=True, env=env, timeout=240)
    if r.returncode == 2 and "sandbox is unavailable" in r.stderr:
        pytest.skip("E15 sandbox unavailable on this host (smoke exits 2 = not run)")
    assert r.returncode == 0, r.stdout[-2500:] + r.stderr[-1500:]
    assert "checks passed" in r.stdout and "[FAIL]" not in r.stdout


def test_smoke_not_run_exits_2_without_pack(tmp_path):
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "smoke_openweight_stack.py"), "--pack-out", str(tmp_path / "none"), "--hivemind-root", str(tmp_path)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 2 and "NOT RUN" in r.stderr
