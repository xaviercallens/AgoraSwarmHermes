# Hermes open-weight stack (GWAYA-Lite gateway + isolated Hermes profile)

Goal: let Hermes use a **local, open-weight, verdict-labelled** model through an OpenAI-compatible endpoint, with no frontier provider anywhere in the loop. This page is the packaging layer only: `scripts/pack_openweight_stack.py` (build), `scripts/smoke_openweight_stack.py` (CPU smoke test), `tests/test_pack_openweight_stack.py`.

## What is and is not claimed

Claimed (each is checked by a test or read from a receipt):
- the pack is **fail closed**: with the default manifest it contains the stock Qwen2.5-Coder 1.5B / 3B / 7B-Instruct tiers (served by Ollama through HiveMind's `gwaya_lite.py serve`) and **no adapter**; the model card says so;
- the generated Hermes profile has one provider (`custom`, `http://127.0.0.1:8099/v1`, model `gwaya-lite`), an empty `fallback_providers`, no key material (only the placeholder `no-key-required`), no enabled toolset, and every auxiliary task pinned to the same loopback endpoint; `verify` scans it for any non-loopback URL, provider name, fallback, key or credential file and fails (exit 1) on a hit;
- the gateway verdicts behave as documented against a **fake** Ollama (`smoke_openweight_stack.py`: VERIFIED, AUDITED, FAILED, UNVERIFIED, 403 / 400 refusals, SSE frames, loopback-only bind).

Not claimed:
- **no JEPA-X⁴ weights are packaged.** JEPA-X⁴ is specified as a router/critic that never generates; its Stage-1 convergence is fail-closed pending GPU receipts (E17, E7b, GW-H1/H2; see HiveMind `docs/GWAYA2_JEPA_X4_INTERLOCKED_ARCHITECTURE.md`);
- **no claim that any LoRA adapter improves generated code.** The registry's adapters are JEPA-X² DPO adapters judged by held-out **AUROC** (discrimination of valid vs invalid items), not by generation pass-rate. The v1 `bio` and `quantum` adapters were MET, and their v2 re-runs were NOT_MET: the MET did not replicate. `rust_verus` was evaluated once. The model card tables all of this with confidence intervals, read from the receipts at build time;
- `VERIFIED` means "zero-stub audit clean and **your** tests passed in the sandbox", not "correct": in E16, 5-7 % of VERIFIED solutions failed the hidden tests (MBPP, n = 257; the card quotes pass@1 with Wilson 95 % intervals read from the E16 report);
- nothing about agentic tool use through Hermes: the profile turns tools off, and no real Hermes session, real model or GPU run was done for this PR;
- no safety against a hostile local user: the gateway is loopback with no auth, and the E15 sandbox has no seccomp filter.

## Install

```bash
cd <AgoraSwarmHermes checkout>
# 1. optional: copy and edit the manifest (defaults = base models only, hermes home = .../agora_control/hermes_home_openweight)
cp configs/openweight_pack_manifest.example.json /mnt/disks/disk-socrateai-local-1/agora_control/packs/my_manifest.json
# 2. build the pack (files only; nothing is executed on a GPU, no export step is run)
python3 scripts/pack_openweight_stack.py plan --manifest /mnt/disks/disk-socrateai-local-1/agora_control/packs/my_manifest.json
#    -> <agora_control>/packs/<name>/{MODEL_CARD.md, Modelfile, export_gguf.sh, gateway_launch.json, start_gateway.sh, stop_gateway.sh, adapter_decision.json, pack_manifest.json}
#    -> <hermes home>/{config.yaml, profile.json}  (the ONLY two files; never the shared hermes_home)
# 3. re-check it at any time
python3 scripts/pack_openweight_stack.py verify --out <agora_control>/packs/<name>
# 4. CPU smoke test against HiveMind's fake Ollama (exit 0 pass, 1 fail, 2 not run)
HIVEMIND_ROOT=~/HiveMind python3 scripts/smoke_openweight_stack.py --pack-out <agora_control>/packs/<name>
```

`plan` refuses (exit 3) to write into, under or around the shared control-center `hermes_home`, and `--strict` makes "an adapter was requested but refused" exit 2.

## Start / stop (needs the GPU: later)

Prerequisites: Ollama on `127.0.0.1:11434` with `qwen2.5-coder:1.5b`, `qwen2.5-coder:3b`, `qwen2.5-coder:7b-instruct` pulled; the T4 free (the gateway budget is `--max-resident-mib 7500`, which respects the `>= 4,300 MiB` free-VRAM guard on the 15,360 MiB card). Check with HiveMind's `python3 scripts/gwaya_lite.py doctor`.

```bash
<pack>/start_gateway.sh      # background, loopback only, pidfile + log in the pack dir
curl -s http://127.0.0.1:8099/health
<pack>/stop_gateway.sh       # SIGTERM to the pidfile's process only; the gateway unloads its Ollama models on exit
```

## Use with Hermes

Point Hermes at the isolated home for one command at a time; never export it globally and never run `hermes setup` against the shared home:

```bash
HERMES_HOME=/mnt/disks/disk-socrateai-local-1/agora_control/hermes_home_openweight hermes   # interactive
```

To get a `VERIFIED` label the request must carry tests: put a fenced block in the user message,

````text
Write a function add_two(a, b) that returns the sum of a and b.

```tests
assert add_two(1, 2) == 3
```
````

or send `"gwaya": {"tests": [...]}` in the request body. Without tests the best possible label is `AUDITED`. The label is in the last lines of the reply (`GWAYA-Lite: <verdict>`) and in the JSON `gwaya.verdict` field.

Unverified here: the installed Hermes currently reports "no dependency environment is committed for this install; run `hermes pm repair`". That repair touches the install, so it was **not** run. The profile follows the `model:` / `custom_providers:` / `fallback_providers:` / `platform_toolsets:` keys read from the Hermes source (`hermes_cli/config.py`), but two details have to be confirmed on the first live run with `hermes doctor`: that `platform_toolsets.cli: []` really means "no tools", and that the `auxiliary.<task>` keys (guessed task names) are honoured. If Hermes ignores them, the `compression`, `memory`, `stt` and `updates` switches already disabled in the profile are what keep side calls off any other provider.

## Adding an adapter (opt-in, GPU day)

1. Edit the manifest: `"adapter": {"select": "<domain or adapter dir>", "acknowledge_unreplicated": true, "base_model_path": "<local HF snapshot>"}`.
2. `plan` re-verifies the registry entry (MET and promotable), the adapter file hashes and the receipt hash; any mismatch gives status `REJECTED` and a base-only pack with the reasons in the card. Without `acknowledge_unreplicated` it is also `REJECTED`: an unreplicated adapter is never applied silently.
3. Review `MODEL_CARD.md` (it tables the whole registry, including the NOT_MET v2 entries), then run `export_gguf.sh` yourself: CPU merge (about 15 GB RAM), HF to GGUF f16, `llama-quantize` Q4_K_M (this binary is not built in `~/gwaya-lite/llama.cpp/build/bin` yet; the script builds it), `ollama create`. None of this was run for this PR.
4. The gateway ladder is fixed to the stock Ollama tags; the merged model is a **separate** Ollama tag (`<name>-<domain>-lora:7b-q4km`) for direct, deliberate use. Wiring it into the gateway would need a change in HiveMind (`TIER_MODELS`) and a held-out *generation* measurement first.

## Roll back

- stop: `<pack>/stop_gateway.sh`;
- Hermes: simply stop exporting `HERMES_HOME`; the shared control-center home was never touched. Remove the profile with `rm -r /mnt/disks/disk-socrateai-local-1/agora_control/hermes_home_openweight` (two generated files);
- adapter model: `ollama rm <name>-<domain>-lora:7b-q4km` and delete `<pack>/export/`;
- the pack: delete `<agora_control>/packs/<name>`; re-running `plan` with the default manifest regenerates a base-only pack.

## What needs the GPU (or the real services) later

1. `ollama pull` of the three tiers if absent, `gwaya_lite.py doctor`, then one real request through the gateway (the fake smoke test proves the plumbing, not the model);
2. `hermes pm repair` (or an equivalent working Hermes install) and a live Hermes turn against the profile, including the two unverified profile details above;
3. only if an adapter is wanted: `export_gguf.sh` and a *generation* benchmark (the registry numbers are AUROC, not pass-rate), with the base model and a control, with confidence intervals.
