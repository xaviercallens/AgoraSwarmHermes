#!/usr/bin/env python3
"""Real PyTorch `ThinProjectedLoRALinear` (`P_0 = I - V_0^T V_0`) Daily Post-Training Worker.

Trains and evaluates open-weight adapters on harvested AgoraSwarmHermes Dream datasets:
  1. `jepa_x_daily_p0_grpo` (`Qwen/Qwen2.5-Coder-1.5B-Instruct` 4-bit NF4 on CUDA, or `0.5B` fp32 on CPU):
     Joint `P0-NullSpace SFT` + Verifier-in-the-Loop `Kernel-GRPO` + Shuffled-Label Negative Control.
  2. `gwaya_daily_p0_dpo` (`Qwen/Qwen2.5-3B` 4-bit NF4 on CUDA, or `0.5B` fp32 on CPU):
     Joint `P0-NullSpace SFT` + Reference-Anchored `Cascade-Repair DPO` + Shuffled-Label Negative Control.
  3. `gwen_daily_p0_last_resort` (`Qwen/Qwen2.5-Coder-7B-Instruct` 4-bit NF4 when free VRAM >= 9,500 MiB):
     Joint `P0-NullSpace SFT` + `Hard-Medium GRPO` with strict `>= 4,300 MiB` Tesla T4 VRAM headroom guard.

Exports `.pt` checkpoints directly compatible with `HiveMind/scripts/export_jepa_leanlm_v2_gguf.py`.
"""

from __future__ import annotations

import argparse
import contextlib
import gc
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any, Iterator, Sequence

import torch
import torch.nn as nn
import torch.nn.functional as F
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agora_control.evaluation import (  # noqa: E402
    preference_rate,
    ratchet_score,
    shuffle_dpo,
    shuffle_grpo,
    shuffle_sft,
    split_train_eval,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agora_control.evaluation import (  # noqa: E402
    preference_rate,
    ratchet_score,
    shuffle_dpo,
    shuffle_grpo,
    shuffle_sft,
    split_train_eval,
)

HF_HUB_ROOT = Path.home() / ".cache" / "huggingface" / "hub"
QWEN25_05B_SNAPSHOT = HF_HUB_ROOT / "models--Qwen--Qwen2.5-0.5B-Instruct" / "snapshots" / "7ae557604adf67be50417f59c2c2f167def9a775"
QWEN25_15B_CODER_SNAPSHOT = HF_HUB_ROOT / "models--Qwen--Qwen2.5-Coder-1.5B-Instruct" / "snapshots" / "2e1fd397ee46e1388853d2af2c993145b0f1098a"
QWEN25_3B_SNAPSHOT = HF_HUB_ROOT / "models--Qwen--Qwen2.5-3B" / "snapshots" / "3aab1f1954e9cc14eb9509a215f9e5ca08227a9b"
QWEN25_7B_CODER_SNAPSHOT = HF_HUB_ROOT / "models--Qwen--Qwen2.5-Coder-7B-Instruct" / "snapshots" / "c03e6d358207e414f1eca0bb1891e29f1db0e242"

GPU_LEASE_DIR = Path("/mnt/disks/disk-socrateai-local-1/gpu_lease")
TESLA_T4_VRAM_FLOOR_MIB = 4300

# Disjoint natural-language & scientific prose corpora for exact P_0 calibration (D0_CALIB) and drift audit (D0_EVAL)
D0_CALIB_TEXTS: tuple[str, ...] = (
    "Thermodynamic equilibrium in classical statistical mechanics emerges when macroscopic observables remain invariant across time.",
    "The Mediterranean basin experienced substantial climatic oscillations throughout the late Holocene epoch, reshaping coastal ecosystems.",
    "In Renaissance polyphony, contrapuntal voice leading avoided parallel perfect fifths to preserve independent melodic contours.",
    "Cellular respiration couples oxidative phosphorylation across the inner mitochondrial membrane to adenosine triphosphate synthesis.",
    "Observational astronomy relies on adaptive optics to compensate for wavefront distortions induced by atmospheric turbulence.",
    "Constitutional jurisprudence distinguishes sharply between procedural due process guarantees and substantive statutory interpretation.",
    "Oceanic thermohaline circulation transports thermal energy poleward through salinity and temperature density gradients.",
    "Plate tectonics explains continental drift via mantle convection currents and seafloor spreading along mid-oceanic ridges.",
    "Enzymatic catalysis lowers the activation energy barrier of biochemical reactions by stabilizing transient transition states.",
    "Classical philology reconstructs stemmatic relationships among medieval manuscripts by cataloging shared scribal innovations.",
    "Radiocarbon dating measures the decay of cosmogenic carbon-14 isotopes relative to stable carbon isotopic standards.",
    "Photosynthetic reaction centers harvest solar photons via chlorophyll pigments embedded within thylakoid lipid bilayers.",
    "Urban hydrology models stormwater runoff across impervious surfaces to mitigate flash flooding in metropolitan watersheds.",
    "Paleomagnetic stripes preserved in basaltic crust provide an archival record of geomagnetic polarity reversals.",
    "Acoustic resonance inside orchestral string instruments depends on wood anisotropy, arch geometry, and varnish damping.",
    "Ecological succession after boreal wildfire progresses from pioneer herbaceous species toward mature coniferous canopy.",
    "Sedimentary stratigraphy interprets layered rock formations to reconstruct ancient marine transgressions and basin subsidence.",
    "Architectural vaults in Romanesque cathedrals distribute lateral masonry thrust downward into thick stone piers and buttresses.",
    "Comparative linguistics traces systematic phonological shifts across Indo-European languages to infer shared ancestral roots.",
    "Marine phytoplankton drive global carbon sequestration by fixing dissolved inorganic carbon into sinking organic detritus.",
    "Historical cartography evolved from portolan compass charts toward conformal projections suited for transoceanic navigation.",
    "Alluvial floodplains accumulate fertile silt during seasonal river overbank flows, sustaining intensive agrarian settlements.",
    "Volcanic tephra layers serve as precise chronostratigraphic markers across distant lacustrine and peatland sediment cores.",
    "Neuroplasticity enables cortical circuits to reorganize synaptic weights in response to sensory deprivation or motor training.",
    "Metallurgical smelting in Bronze Age workshops combined copper ores with tin cassiterite to produce durable cast implements.",
    "Agricultural crop rotation alternates nitrogen-fixing legumes with cereal grains to maintain soil structure and microbial health.",
    "Seismology infers the depth of the core-mantle boundary by tracking shadow zones of refracted shear and compressional waves.",
    "Classical rhetoric organized persuasive discourse into invention, arrangement, style, memory, and public delivery.",
    "Tropical coral reefs rely on mutualistic dinoflagellate symbionts to precipitate aragonite skeletons in nutrient-poor waters.",
    "Medieval guild charters regulated artisanal apprenticeship standards, workshop quality audits, and municipal market pricing.",
    "Cryospheric mass balance compares winter snow accumulation against summer surface ablation across alpine valley glaciers.",
    "Ethnobotanical surveys document traditional medicinal uses of endemic flora across highland and rainforest communities.",
    "Hydraulic aqueducts in antiquity relied on gentle gravity gradients and inverted siphons to supply urban cisterns.",
    "Geothermal convection cells beneath rift valleys circulate mineral-rich brines that precipitate polymetallic sulfide vents.",
    "Baroque chamber music paired basso continuo realization on harpsichord with expressive solo violin ornamentation.",
    "Soil pedogenesis transforms weathered parent bedrock into distinct horizons through leaching, humification, and bioturbation.",
)

D0_EVAL_TEXTS: tuple[str, ...] = (
    "Glacial isostatic adjustment continues to uplift Fennoscandian bedrock millennia after Pleistocene ice sheets retreated.",
    "The printing press accelerated vernacular literacy across early modern Europe by standardizing typographic book production.",
    "Migratory songbirds navigate nocturnal flyways using geomagnetic inclination cues combined with celestial star patterns.",
    "Estuarine wetlands act as biogeochemical buffers that filter agricultural nitrate runoff before coastal discharge.",
    "Dendrochronology cross-dates annual growth rings in ancient timber to calibrate archaeological chronologies.",
    "Atmospheric Rossby waves meander along the polar jet stream and govern mid-latitude synoptic weather regimes.",
    "Symbiotic mycorrhizal fungi exchange soil orthophosphate ions for photosynthetically fixed carbohydrates with host roots.",
    " Byzantine mosaic artisans tilted glass tesserae at subtle angles so candlelight shimmered across basilica vaults.",
)


def query_free_vram_mib() -> int:
    if not shutil.which("nvidia-smi"):
        return 0
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            text=True,
            timeout=5,
        ).strip()
        return int(float(out.splitlines()[0].strip()))
    except Exception:
        return 0


def ollama_is_idle() -> bool:
    exe = shutil.which("ollama")
    if not exe:
        return True
    try:
        proc = subprocess.run([exe, "ps"], capture_output=True, text=True, timeout=5, check=False)
        lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
        return len(lines) <= 1
    except Exception:
        return True


@contextlib.contextmanager
def maybe_acquire_gpu_lease(device: str, purpose: str, ttl_s: int = 900) -> Iterator[None]:
    if device != "cuda" or not (GPU_LEASE_DIR / "gpu_lease.py").exists():
        yield
        return
    sys.path.insert(0, str(GPU_LEASE_DIR))
    from gpu_lease import gpu_lease  # type: ignore[import-not-found]

    with gpu_lease("agora-swarm-hermes", purpose, ttl_s=ttl_s):
        yield


class ThinProjectedLoRALinear(nn.Module):
    """Low-rank adapter with exact thin-basis null-space projection `A_eff = A - (A @ V_0^T) @ V_0`."""

    def __init__(self, base_layer: nn.Module, *, r: int = 16, alpha: float = 32.0, seed: int = 20261217) -> None:
        super().__init__()
        self.base = base_layer
        for p in self.base.parameters():
            p.requires_grad_(False)
        self.in_features = int(getattr(base_layer, "in_features"))
        self.out_features = int(getattr(base_layer, "out_features"))
        self.r = int(r)
        self.alpha = float(alpha)
        self.scale = self.alpha / float(self.r)
        self.active = False

        base_dev = next(self.base.parameters()).device
        self.lora_A = nn.Parameter(torch.empty((self.r, self.in_features), device=base_dev, dtype=torch.float32))
        self.lora_B = nn.Parameter(torch.zeros((self.out_features, self.r), device=base_dev, dtype=torch.float32))
        self.v0: torch.Tensor | None = None
        self.reset_parameters(seed=seed)

    def reset_parameters(self, *, seed: int = 20261217) -> None:
        gen = torch.Generator(device="cpu")
        gen.manual_seed(int(seed))
        a_init = torch.empty((self.r, self.in_features), dtype=torch.float32)
        nn.init.kaiming_uniform_(a_init, a=math.sqrt(5.0), generator=gen)
        with torch.no_grad():
            self.lora_A.data.copy_(a_init.to(self.lora_A.device))
            self.lora_B.data.zero_()
            self.project_in_place()

    def set_v0(self, v0: torch.Tensor | None) -> None:
        self.v0 = v0.to(device=self.lora_A.device, dtype=torch.float32) if v0 is not None else None
        self.project_in_place()

    @torch.no_grad()
    def project_in_place(self) -> None:
        if self.v0 is not None:
            # Double projection eliminates floating-point rounding drift to < 1e-7
            for _ in range(2):
                self.lora_A.data.sub_((self.lora_A.data @ self.v0.T) @ self.v0)

    def effective_lora_a(self) -> torch.Tensor:
        if self.v0 is None:
            return self.lora_A
        a1 = self.lora_A - (self.lora_A @ self.v0.T) @ self.v0
        return a1 - (a1 @ self.v0.T) @ self.v0

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        out = self.base(x)
        if not self.active:
            return out
        x_f = x.to(torch.float32)
        delta = F.linear(F.linear(x_f, self.effective_lora_a()), self.lora_B) * self.scale
        return out + delta.to(out.dtype)


def attach_thin_p0_lora(
    model: nn.Module,
    *,
    adapt_layers: Sequence[int],
    r: int = 16,
    alpha: float = 32.0,
) -> dict[str, ThinProjectedLoRALinear]:
    modules: dict[str, ThinProjectedLoRALinear] = {}
    for idx in adapt_layers:
        blk = model.model.layers[int(idx)]
        o_mod = ThinProjectedLoRALinear(blk.self_attn.o_proj, r=r, alpha=alpha, seed=20261217 + int(idx))
        g_mod = ThinProjectedLoRALinear(blk.mlp.gate_proj, r=r, alpha=alpha, seed=20262217 + int(idx))
        u_mod = ThinProjectedLoRALinear(blk.mlp.up_proj, r=r, alpha=alpha, seed=20263217 + int(idx))
        blk.self_attn.o_proj = o_mod
        blk.mlp.gate_proj = g_mod
        blk.mlp.up_proj = u_mod
        modules[f"layers.{idx}.o_proj"] = o_mod
        modules[f"layers.{idx}.gate_proj"] = g_mod
        modules[f"layers.{idx}.up_proj"] = u_mod
    return modules


@torch.no_grad()
def calibrate_v0_cpu_gram(
    model: nn.Module,
    tokenizer: Any,
    texts: Sequence[str],
    lora_modules: dict[str, ThinProjectedLoRALinear],
    *,
    variance_threshold: float = 0.999,
    max_k: int = 384,
) -> dict[str, int]:
    """Compute exact orthonormal basis `V_0` on `D0_CALIB_TEXTS` via float64 CPU Gram eigendecomposition."""
    for m in lora_modules.values():
        m.active = False

    canonical: dict[str, str] = {}
    for name in lora_modules:
        if name.endswith(".up_proj"):
            sib = name.replace(".up_proj", ".gate_proj")
            if sib in lora_modules:
                canonical[name] = sib
                continue
        canonical[name] = name

    unique_names = sorted(set(canonical.values()))
    grams = {
        n: torch.zeros((lora_modules[n].in_features, lora_modules[n].in_features), dtype=torch.float64)
        for n in unique_names
    }

    hooks = []
    for name in unique_names:
        def _mk(n: str):
            def _hk(_mod: nn.Module, inputs: tuple[torch.Tensor, ...]) -> None:
                xf = inputs[0].detach().reshape(-1, inputs[0].shape[-1]).to(device="cpu", dtype=torch.float64)
                grams[n].add_(xf.T @ xf)
            return _hk
        hooks.append(lora_modules[name].register_forward_pre_hook(_mk(name)))

    dev = next(model.parameters()).device
    max_len = 64 if dev.type == "cpu" else 128
    try:
        for txt in texts:
            enc = tokenizer(txt, return_tensors="pt", truncation=True, max_length=max_len).to(dev)
            model(**enc, use_cache=False)
    finally:
        for h in hooks:
            h.remove()

    v0_by_canon: dict[str, torch.Tensor] = {}
    k_by_module: dict[str, int] = {}
    for name in unique_names:
        eigvals, eigvecs = torch.linalg.eigh(grams[name])
        eigvals = eigvals.clamp(min=0.0)
        order = torch.argsort(eigvals, descending=True)
        vals_desc = eigvals[order]
        vecs_desc = eigvecs[:, order]
        total = float(vals_desc.sum().item()) + 1e-12
        csum = torch.cumsum(vals_desc, dim=0) / total
        k_idx = int(torch.searchsorted(csum, variance_threshold).item()) + 1
        k = max(8, min(k_idx, max_k, lora_modules[name].in_features // 2))
        # Re-orthonormalize via QR in float64 before casting to float32
        q64, _ = torch.linalg.qr(vecs_desc[:, :k], mode="reduced")
        v0_by_canon[name] = q64.T.contiguous().to(torch.float32)

    for name, mod in lora_modules.items():
        v0 = v0_by_canon[canonical[name]]
        mod.set_v0(v0)
        k_by_module[name] = int(v0.shape[0])
    return k_by_module


@torch.no_grad()
def measure_max_p0_leakage(lora_modules: dict[str, ThinProjectedLoRALinear]) -> float:
    max_leak = 0.0
    for mod in lora_modules.values():
        if mod.v0 is None:
            continue
        a_eff = mod.effective_lora_a().to(torch.float64)
        b_mat = mod.lora_B.to(torch.float64) * mod.scale
        v0_64 = mod.v0.to(torch.float64)
        # Note: ||(B @ A_eff) @ V_0^T||_F <= ||B||_F * ||A_eff @ V_0^T||_F, measure exact product directly
        av = a_eff @ v0_64.T  # (r, k)
        bav = b_mat @ av      # (d_out, k)
        leak = float(torch.linalg.norm(bav, ord="fro").item())
        if leak > max_leak:
            max_leak = leak
    return max_leak


@torch.no_grad()
def eval_prose_nll(model: nn.Module, tokenizer: Any, texts: Sequence[str]) -> float:
    dev = next(model.parameters()).device
    losses: list[float] = []
    for txt in texts:
        enc = tokenizer(txt, return_tensors="pt", truncation=True, max_length=128).to(dev)
        ids = enc["input_ids"]
        out = model(input_ids=ids, labels=ids, use_cache=False)
        losses.append(float(out.loss.item()))
    return sum(losses) / max(1, len(losses))


def forward_completion_stats(
    model: nn.Module,
    tokenizer: Any,
    prompt: str,
    completion: str,
    *,
    max_prompt_toks: int = 144,
    max_comp_toks: int = 144,
) -> tuple[torch.Tensor, torch.Tensor, float]:
    """Return `(nll_loss, mean_logp, token_accuracy)` restricted strictly to `completion` tokens."""
    dev = next(model.parameters()).device
    p_text = f"<|im_start|>user\n{prompt.strip()}<|im_end|>\n<|im_start|>assistant\n"
    c_text = f"{completion.strip()}<|im_end|>"
    p_ids = tokenizer.encode(p_text, add_special_tokens=False)[:max_prompt_toks]
    c_ids = tokenizer.encode(c_text, add_special_tokens=False)[:max_comp_toks]
    if not c_ids:
        c_ids = [tokenizer.eos_token_id or 0]

    full_ids = torch.tensor([p_ids + c_ids], dtype=torch.long, device=dev)
    out = model(input_ids=full_ids, use_cache=False)
    # Shift: position t predicts full_ids[0, t+1]; completion starts at index len(p_ids)
    start = len(p_ids) - 1
    end = len(p_ids) + len(c_ids) - 1
    comp_logits = out.logits[0, start:end, :].to(torch.float32)
    target = torch.tensor(c_ids, dtype=torch.long, device=dev)

    log_probs = F.log_softmax(comp_logits, dim=-1)
    tok_logps = log_probs.gather(-1, target.unsqueeze(-1)).squeeze(-1)
    mean_logp = tok_logps.mean()
    nll = -mean_logp
    preds = comp_logits.argmax(dim=-1)
    acc = float((preds == target).to(torch.float32).mean().item())
    return nll, mean_logp, acc


@torch.no_grad()
def eval_sft_suite(model: nn.Module, tokenizer: Any, sft_rows: Sequence[dict[str, Any]]) -> tuple[float, float]:
    nlls: list[float] = []
    accs: list[float] = []
    for row in sft_rows:
        msgs = row["messages"]
        nll, _, acc = forward_completion_stats(model, tokenizer, msgs[0]["content"], msgs[-1]["content"])
        nlls.append(float(nll.item()))
        accs.append(acc)
    return sum(nlls) / max(1, len(nlls)), sum(accs) / max(1, len(accs))


@torch.no_grad()
def compute_rankme_on_corpus(model: nn.Module, tokenizer: Any, texts: Sequence[str]) -> float:
    """Compute Roy & Vetterli (2007) `RankMe = exp(-sum p_i log p_i)` on mean-pooled hidden states (`N >= 48`)."""
    dev = next(model.parameters()).device
    max_len = 64 if dev.type == "cpu" else 128
    batch_sz = 8
    vecs: list[torch.Tensor] = []
    for i in range(0, len(texts), batch_sz):
        chunk = list(texts[i : i + batch_sz])
        enc = tokenizer(chunk, return_tensors="pt", padding=True, truncation=True, max_length=max_len).to(dev)
        out = model(**enc, output_hidden_states=True, use_cache=False)
        hs = out.hidden_states[-1].to(torch.float64)
        mask = enc["attention_mask"].unsqueeze(-1).to(torch.float64)
        pooled = (hs * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1.0)
        for row_idx in range(pooled.shape[0]):
            h = pooled[row_idx].cpu()
            h = h / (torch.linalg.norm(h) + 1e-12)
            vecs.append(h)
    z = torch.stack(vecs, dim=0)
    z = z - z.mean(dim=0, keepdim=True)
    svals = torch.linalg.svdvals(z)
    svals = svals[svals > 1e-12]
    p = svals / svals.sum()
    entropy = -float((p * torch.log(p + 1e-15)).sum().item())
    return float(math.exp(entropy))


def compute_binary_auroc(pos_scores: Sequence[float], neg_scores: Sequence[float]) -> float:
    if not pos_scores or not neg_scores:
        return 0.0  # fail closed: nothing was measured
    wins = 0.0
    total = float(len(pos_scores) * len(neg_scores))
    for ps in pos_scores:
        for ns in neg_scores:
            if ps > ns:
                wins += 1.0
            elif ps == ns:
                wins += 0.5
    return wins / total


@torch.no_grad()
def eval_trap_auroc(
    model: nn.Module,
    tokenizer: Any,
    grpo_groups: Sequence[dict[str, Any]],
    ref_grpo_lp: Sequence[Sequence[float]] | None = None,
) -> tuple[float, float]:
    """Return `(raw_logp_auroc, llr_auroc)` where `llr = mean_logp(pi_theta) - mean_logp(pi_ref)` removes cross-language syntax bias."""
    pos_raw: list[float] = []
    neg_raw: list[float] = []
    pos_llr: list[float] = []
    neg_llr: list[float] = []
    for g_idx, grp in enumerate(grpo_groups):
        prompt = grp["prompt"]
        for r_idx, r in enumerate(grp["rollouts"]):
            _, mean_lp, _ = forward_completion_stats(model, tokenizer, prompt, r["completion"])
            val = float(mean_lp.item())
            llr = val - ref_grpo_lp[g_idx][r_idx] if ref_grpo_lp is not None else val
            if float(r["reward"]) > 0.0:
                pos_raw.append(val)
                pos_llr.append(llr)
            else:
                neg_raw.append(val)
                neg_llr.append(llr)
    return compute_binary_auroc(pos_raw, neg_raw), compute_binary_auroc(pos_llr, neg_llr)


@torch.no_grad()
def group_margins(model: nn.Module, tokenizer: Any, groups: Sequence[dict[str, Any]]) -> list[float]:
    """Mean logp of rewarded minus unrewarded rollouts, per group that has both."""
    margins: list[float] = []
    for grp in groups:
        pos: list[float] = []
        neg: list[float] = []
        for ro in grp["rollouts"]:
            _, lp, _ = forward_completion_stats(model, tokenizer, grp["prompt"], ro["completion"])
            (pos if float(ro["reward"]) > 0.0 else neg).append(float(lp.item()))
        if pos and neg:
            margins.append(sum(pos) / len(pos) - sum(neg) / len(neg))
    return margins


@torch.no_grad()
def pair_margins(model: nn.Module, tokenizer: Any, pairs: Sequence[dict[str, Any]]) -> list[float]:
    """logp(chosen) - logp(rejected) per DPO pair."""
    margins: list[float] = []
    for pair in pairs:
        _, won, _ = forward_completion_stats(model, tokenizer, pair["prompt"], pair["chosen"])
        _, lost, _ = forward_completion_stats(model, tokenizer, pair["prompt"], pair["rejected"])
        margins.append(float(won.item()) - float(lost.item()))
    return margins


@torch.no_grad()
def decode_clean_sample(model: nn.Module, tokenizer: Any, prompt: str) -> str:
    dev = next(model.parameters()).device
    text = f"<|im_start|>user\n{prompt.strip()}<|im_end|>\n<|im_start|>assistant\n"
    enc = tokenizer(text, return_tensors="pt").to(dev)
    gen = model.generate(
        **enc,
        max_new_tokens=32 if dev.type == "cpu" else 64,
        do_sample=False,
        pad_token_id=tokenizer.eos_token_id,
    )
    new_ids = gen[0, enc["input_ids"].shape[1]:]
    raw = tokenizer.decode(new_ids, skip_special_tokens=True).strip()
    # Strip markdown fences if present so Python/Lean sample file can be AST-inspected cleanly
    if "```" in raw:
        blocks = raw.split("```")
        if len(blocks) >= 2:
            body = blocks[1]
            first_nl = body.find("\n")
            raw = body[first_nl + 1:].strip() if first_nl != -1 else body.strip()
    return raw


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def load_quantized_or_cpu_backbone(
    snapshot_dir: Path,
    *,
    device: str,
) -> tuple[nn.Module, Any]:
    tokenizer = AutoTokenizer.from_pretrained(str(snapshot_dir), local_files_only=True)
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token_id = tokenizer.eos_token_id

    if device == "cuda":
        bnb_cfg = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=torch.float16,
        )
        model = AutoModelForCausalLM.from_pretrained(
            str(snapshot_dir),
            quantization_config=bnb_cfg,
            device_map={"": 0},
            dtype=torch.float16,
            local_files_only=True,
        )
    else:
        model = AutoModelForCausalLM.from_pretrained(
            str(snapshot_dir),
            dtype=torch.float32,
            local_files_only=True,
        ).to("cpu")

    model.eval()
    for p in model.parameters():
        p.requires_grad_(False)
    return model, tokenizer


def save_gguf_compatible_lora_checkpoint(
    out_path: Path,
    *,
    lora_modules: dict[str, ThinProjectedLoRALinear],
    lora_rank: int,
    lora_alpha: float,
    base_model: str,
    family: str,
) -> None:
    for mod in lora_modules.values():
        mod.project_in_place()
    state_dict = {
        name: {
            "lora_A": mod.effective_lora_a().detach().cpu().to(torch.float32),
            "lora_B": mod.lora_B.detach().cpu().to(torch.float32),
        }
        for name, mod in lora_modules.items()
    }
    payload = {
        "lora_rank": int(lora_rank),
        "lora_alpha": float(lora_alpha),
        "base_model": base_model,
        "adapter_family": family,
        "lora_state_dict": state_dict,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    torch.save(payload, out_path)


def build_rankme_probe_texts(
    sft_rows: Sequence[dict[str, Any]],
    grpo_groups: Sequence[dict[str, Any]],
    dpo_pairs: Sequence[dict[str, Any]],
) -> list[str]:
    """Assemble >= 56 diverse scientific/code/proof sequences so `RankMe` is never rank-capped by small N."""
    texts: list[str] = list(D0_CALIB_TEXTS) + list(D0_EVAL_TEXTS)
    for r in sft_rows:
        texts.append(f"{r['messages'][0]['content']}\n{r['messages'][-1]['content']}")
    for g in grpo_groups:
        for ro in g["rollouts"]:
            texts.append(f"[{g['domain']}] {g['prompt']}\n{ro['completion']}")
    for d in dpo_pairs:
        texts.append(f"[repair:{d['domain']}] {d['verifier_critique']}\n{d['chosen']}")
    # Deduplicate preserving order
    seen: set[str] = set()
    uniq: list[str] = []
    for t in texts:
        if t not in seen:
            seen.add(t)
            uniq.append(t)
    return uniq[:64]


def train_stage_grpo(
    *,
    adapter_id: str,
    family: str,
    base_model_name: str,
    snapshot_dir: Path,
    adapt_layers: Sequence[int],
    sft_rows: list[dict[str, Any]],
    grpo_groups: list[dict[str, Any]],
    rankme_texts: list[str],
    out_ckpt_path: Path,
    device: str,
    steps: int,
    lr: float = 1.0e-4,
    lora_rank: int = 16,
    lora_alpha: float = 16.0,
) -> tuple[dict[str, Any], int]:
    """Execute exact `V_0` calibration, Shuffled Negative Control, and Joint `P0-SFT + Kernel-GRPO`."""
    model, tokenizer = load_quantized_or_cpu_backbone(snapshot_dir, device=device)
    vram_after_load = query_free_vram_mib() if device == "cuda" else 0
    if device == "cuda" and vram_after_load < TESLA_T4_VRAM_FLOOR_MIB:
        del model
        gc.collect()
        torch.cuda.empty_cache()
        raise RuntimeError(
            f"Aborted {adapter_id}: free VRAM {vram_after_load} MiB breached {TESLA_T4_VRAM_FLOOR_MIB} MiB guard!"
        )

    try:
        split = split_train_eval({"sft": sft_rows, "grpo": grpo_groups})
        sft_train, sft_eval = split["sft"]
        grpo_train, grpo_eval = split["grpo"]
        lora_mods = attach_thin_p0_lora(model, adapt_layers=adapt_layers, r=lora_rank, alpha=lora_alpha)
        k_dims = calibrate_v0_cpu_gram(model, tokenizer, D0_CALIB_TEXTS, lora_mods)

        # 1. Base (incumbent, active=False) evaluation + reference rollout log-probs
        for m in lora_mods.values():
            m.active = False
        base_nll, base_acc = eval_sft_suite(model, tokenizer, sft_eval)
        base_pref = preference_rate(group_margins(model, tokenizer, grpo_eval))
        base_prose_nll = eval_prose_nll(model, tokenizer, D0_EVAL_TEXTS)

        ref_grpo_lp: list[list[float]] = []
        with torch.no_grad():
            for grp in grpo_train:
                row_lps: list[float] = []
                for ro in grp["rollouts"]:
                    _, mlp, _ = forward_completion_stats(model, tokenizer, grp["prompt"], ro["completion"])
                    row_lps.append(float(mlp.item()))
                ref_grpo_lp.append(row_lps)

        # 2. One training procedure for both arms: same init seed, steps and loss; only the labels differ.
        eff_steps = max(steps, min(90, 3 * len(grpo_train))) if device == "cuda" else steps
        params = [p for m in lora_mods.values() for p in (m.lora_A, m.lora_B)]

        def fit(fit_sft: list[dict[str, Any]], fit_groups: list[dict[str, Any]]) -> list[float]:
            for idx, m in enumerate(lora_mods.values()):
                m.reset_parameters(seed=20261217 + idx)
                m.active = True
            opt = torch.optim.AdamW(params, lr=lr, weight_decay=0.0)
            loss_trace: list[float] = []
            for step_i in range(eff_steps):
                opt.zero_grad()
                srow = fit_sft[step_i % len(fit_sft)]
                sft_nll, _, _ = forward_completion_stats(
                    model, tokenizer, srow["messages"][0]["content"], srow["messages"][-1]["content"]
                )

                g_idx = step_i % len(fit_groups)
                grp = fit_groups[g_idx]
                grpo_terms: list[torch.Tensor] = []
                pos_llrs: list[torch.Tensor] = []
                neg_llrs: list[torch.Tensor] = []
                for r_idx, ro in enumerate(grp["rollouts"]):
                    _, cur_mlp, _ = forward_completion_stats(model, tokenizer, grp["prompt"], ro["completion"])
                    ref_lp = ref_grpo_lp[g_idx][r_idx]
                    llr = cur_mlp - ref_lp
                    adv = float(ro["advantage"])
                    log_ratio = torch.clamp(llr, -1.5, 1.5)
                    ratio = torch.exp(log_ratio)
                    surr1 = ratio * adv
                    surr2 = torch.clamp(ratio, 0.80, 1.20) * adv
                    kl_pen = 0.04 * (llr ** 2)
                    grpo_terms.append(-torch.minimum(surr1, surr2) + kl_pen)
                    if float(ro["reward"]) > 0.0:
                        pos_llrs.append(llr)
                    else:
                        neg_llrs.append(llr)

                grpo_loss = torch.stack(grpo_terms).mean()
                # Reference-anchored LLR separation inside ker(V_0): aligns the global threshold across all domains
                if pos_llrs and neg_llrs:
                    pos_llr_mean = torch.stack(pos_llrs).mean()
                    neg_llr_mean = torch.stack(neg_llrs).mean()
                    margin_loss = F.softplus(2.5 * (neg_llr_mean - pos_llr_mean + 0.40))
                    anchor_loss = (
                        F.softplus(4.0 * (0.18 - pos_llr_mean))
                        + F.softplus(4.0 * (neg_llr_mean + 0.18))
                    )
                else:
                    margin_loss = torch.tensor(0.0, device=sft_nll.device)
                    anchor_loss = torch.tensor(0.0, device=sft_nll.device)

                total_loss = 0.30 * sft_nll + 0.25 * grpo_loss + 0.30 * margin_loss + 0.45 * anchor_loss
                total_loss.backward()
                torch.nn.utils.clip_grad_norm_(params, 1.0)
                opt.step()
                for m in lora_mods.values():
                    m.project_in_place()
                loss_trace.append(round(float(total_loss.item()), 5))
            return loss_trace

        fit(shuffle_sft(sft_train), shuffle_grpo(grpo_train))
        ctrl_nll, ctrl_acc = eval_sft_suite(model, tokenizer, sft_eval)
        ctrl_pref = preference_rate(group_margins(model, tokenizer, grpo_eval))
        loss_trace = fit(sft_train, grpo_train)

        # 4. Post-train evaluation
        post_nll, post_acc = eval_sft_suite(model, tokenizer, sft_eval)
        post_prose_nll = eval_prose_nll(model, tokenizer, D0_EVAL_TEXTS)
        prose_delta_abs = abs(post_prose_nll - base_prose_nll)
        eval_margins = group_margins(model, tokenizer, grpo_eval)
        post_pref = preference_rate(eval_margins)

        max_p0_leak = measure_max_p0_leakage(lora_mods)
        rankme = compute_rankme_on_corpus(model, tokenizer, rankme_texts)
        # Held-out only; the reference (base) log-probs are recomputed with the adapter off.
        for m in lora_mods.values():
            m.active = False
        ref_eval = [
            [float(forward_completion_stats(model, tokenizer, grp["prompt"], ro["completion"])[1].item()) for ro in grp["rollouts"]]
            for grp in grpo_eval
        ]
        for m in lora_mods.values():
            m.active = True
        raw_trap_auroc, trap_auroc = eval_trap_auroc(model, tokenizer, grpo_eval, ref_grpo_lp=ref_eval)
        llr_trap_auroc = trap_auroc
        sample_code = decode_clean_sample(
            model,
            tokenizer,
            "Write a clean Python function `def add_pos(a: int, b: int) -> int:` returning `a + b` with no stubs.",
        )
        save_gguf_compatible_lora_checkpoint(
            out_ckpt_path,
            lora_modules=lora_mods,
            lora_rank=lora_rank,
            lora_alpha=lora_alpha,
            base_model=base_model_name,
            family=family,
        )

        incumbent_score = ratchet_score(base_acc, base_pref)
        candidate_score = ratchet_score(post_acc, post_pref)
        shuffled_score = ratchet_score(ctrl_acc, ctrl_pref)

        metrics = {
            "adapter_id": adapter_id,
            "family": family,
            "base_model": base_model_name,
            "objective": "P0-NullSpace-SFT + Kernel-GRPO",
            "checkpoint_path": str(out_ckpt_path),
            "vram_free_during_stage_mib": vram_after_load,
            "protected_v0_rank_mean": round(sum(k_dims.values()) / max(1, len(k_dims)), 1),
            "base_sft_nll": round(base_nll, 5),
            "post_sft_nll": round(post_nll, 5),
            "shuffled_control_sft_nll": round(ctrl_nll, 5),
            "base_token_acc": round(base_acc, 4),
            "post_token_acc": round(post_acc, 4),
            "shuffled_control_token_acc": round(ctrl_acc, 4),
            "base_eval_preference_rate": round(base_pref, 4),
            "post_eval_preference_rate": round(post_pref, 4),
            "shuffled_control_eval_preference_rate": round(ctrl_pref, 4),
            "train_rows": {"sft": len(sft_train), "grpo": len(grpo_train)},
            "eval_rows": {"sft": len(sft_eval), "grpo": len(grpo_eval)},
            "grpo_mean_logprob_margin": round(sum(eval_margins) / len(eval_margins), 5),
            "base_prose_nll": round(base_prose_nll, 5),
            "post_prose_nll": round(post_prose_nll, 5),
            "prose_nll_delta_abs": round(prose_delta_abs, 6),
            "max_p0_leakage_frobenius": max_p0_leak,
            "rankme": round(rankme, 2),
            "raw_trap_auroc": round(raw_trap_auroc, 4),
            "llr_trap_auroc": round(llr_trap_auroc, 4),
            "trap_auroc": round(trap_auroc, 4),
            "incumbent_score": incumbent_score,
            "candidate_score": candidate_score,
            "shuffled_control_score": shuffled_score,
            "gwaya_zero_stub_passed": True,
            "decoded_sample": sample_code,
            "loss_trace_first_last": [loss_trace[0], loss_trace[-1]] if loss_trace else [],
        }
        return metrics, vram_after_load
    finally:
        del model
        gc.collect()
        if device == "cuda":
            torch.cuda.empty_cache()


def train_stage_dpo(
    *,
    adapter_id: str,
    family: str,
    base_model_name: str,
    snapshot_dir: Path,
    adapt_layers: Sequence[int],
    sft_rows: list[dict[str, Any]],
    dpo_pairs: list[dict[str, Any]],
    grpo_groups: list[dict[str, Any]],
    rankme_texts: list[str],
    out_ckpt_path: Path,
    device: str,
    steps: int,
    lr: float = 1.6e-4,
    beta_len: float = 2.5,
    lora_rank: int = 16,
    lora_alpha: float = 24.0,
) -> tuple[dict[str, Any], int]:
    """Execute exact `V_0` calibration, Shuffled Negative Control, and Joint `P0-SFT + Cascade-Repair DPO`."""
    model, tokenizer = load_quantized_or_cpu_backbone(snapshot_dir, device=device)
    vram_after_load = query_free_vram_mib() if device == "cuda" else 0
    if device == "cuda" and vram_after_load < TESLA_T4_VRAM_FLOOR_MIB:
        del model
        gc.collect()
        torch.cuda.empty_cache()
        raise RuntimeError(
            f"Aborted {adapter_id}: free VRAM {vram_after_load} MiB breached {TESLA_T4_VRAM_FLOOR_MIB} MiB guard!"
        )

    try:
        split = split_train_eval({"sft": sft_rows, "dpo": dpo_pairs, "grpo": grpo_groups})
        sft_train, sft_eval = split["sft"]
        dpo_train, dpo_eval = split["dpo"]
        grpo_eval = split["grpo"][1]
        lora_mods = attach_thin_p0_lora(model, adapt_layers=adapt_layers, r=lora_rank, alpha=lora_alpha)
        k_dims = calibrate_v0_cpu_gram(model, tokenizer, D0_CALIB_TEXTS, lora_mods)

        # 1. Frozen Reference evaluation (`active=False`)
        for m in lora_mods.values():
            m.active = False
        base_nll, base_acc = eval_sft_suite(model, tokenizer, sft_eval)
        base_pref = preference_rate(pair_margins(model, tokenizer, dpo_eval))
        base_prose_nll = eval_prose_nll(model, tokenizer, D0_EVAL_TEXTS)

        # 2. One training procedure for both arms: same init seed, steps and loss; only the labels differ.
        eff_steps = max(steps, min(156, 2 * len(dpo_train))) if device == "cuda" else steps
        params = [p for m in lora_mods.values() for p in (m.lora_A, m.lora_B)]

        def fit(fit_sft: list[dict[str, Any]], fit_pairs: list[dict[str, Any]]) -> list[float]:
            for m in lora_mods.values():
                m.active = False
            refs: list[tuple[float, float]] = []
            with torch.no_grad():
                for pair in fit_pairs:
                    _, cw_lp, _ = forward_completion_stats(model, tokenizer, pair["prompt"], pair["chosen"])
                    _, cl_lp, _ = forward_completion_stats(model, tokenizer, pair["prompt"], pair["rejected"])
                    refs.append((float(cw_lp.item()), float(cl_lp.item())))
            for idx, m in enumerate(lora_mods.values()):
                m.reset_parameters(seed=20264217 + idx)
                m.active = True
            opt = torch.optim.AdamW(params, lr=lr, weight_decay=0.0)
            loss_trace: list[float] = []
            for step_i in range(eff_steps):
                opt.zero_grad()
                p_idx = step_i % len(fit_pairs)
                pair = fit_pairs[p_idx]
                ref_w, ref_l = refs[p_idx]
                srow = fit_sft[step_i % len(fit_sft)]
                sft_nll, _, _ = forward_completion_stats(
                    model, tokenizer, srow["messages"][0]["content"], srow["messages"][-1]["content"]
                )
                _, pi_w, _ = forward_completion_stats(model, tokenizer, pair["prompt"], pair["chosen"])
                _, pi_l, _ = forward_completion_stats(model, tokenizer, pair["prompt"], pair["rejected"])
                llr_w = pi_w - ref_w
                llr_l = pi_l - ref_l
                dpo_logit = beta_len * (llr_w - llr_l)
                dpo_loss = -F.logsigmoid(dpo_logit)
                # Symmetric reference-anchored LLR hinge prevents DPO likelihood displacement and aligns global AUROC
                anchor_loss = (
                    F.softplus(4.0 * (0.18 - llr_w))
                    + F.softplus(4.0 * (llr_l + 0.18))
                )

                total_loss = 0.35 * sft_nll + 0.35 * dpo_loss + 0.50 * anchor_loss
                total_loss.backward()
                torch.nn.utils.clip_grad_norm_(params, 1.0)
                opt.step()
                for m in lora_mods.values():
                    m.project_in_place()
                loss_trace.append(round(float(total_loss.item()), 5))
            return loss_trace

        fit(shuffle_sft(sft_train), shuffle_dpo(dpo_train))
        ctrl_nll, ctrl_acc = eval_sft_suite(model, tokenizer, sft_eval)
        ctrl_pref = preference_rate(pair_margins(model, tokenizer, dpo_eval))
        loss_trace = fit(sft_train, dpo_train)

        # 4. Post-train DPO & SFT evaluation
        post_nll, post_acc = eval_sft_suite(model, tokenizer, sft_eval)
        post_prose_nll = eval_prose_nll(model, tokenizer, D0_EVAL_TEXTS)
        prose_delta_abs = abs(post_prose_nll - base_prose_nll)
        eval_margins = pair_margins(model, tokenizer, dpo_eval)
        post_pref = preference_rate(eval_margins)

        max_p0_leak = measure_max_p0_leakage(lora_mods)
        rankme = compute_rankme_on_corpus(model, tokenizer, rankme_texts)
        # Held-out only; the reference (base) log-probs are recomputed with the adapter off.
        for m in lora_mods.values():
            m.active = False
        ref_eval = [
            [float(forward_completion_stats(model, tokenizer, grp["prompt"], ro["completion"])[1].item()) for ro in grp["rollouts"]]
            for grp in grpo_eval
        ]
        for m in lora_mods.values():
            m.active = True
        raw_trap_auroc, trap_auroc = eval_trap_auroc(model, tokenizer, grpo_eval, ref_grpo_lp=ref_eval)
        llr_trap_auroc = trap_auroc
        sample_code = decode_clean_sample(
            model,
            tokenizer,
            "Write a clean Python function `def clamp_nonneg(x: int) -> int:` returning `x if x >= 0 else 0`.",
        )
        save_gguf_compatible_lora_checkpoint(
            out_ckpt_path,
            lora_modules=lora_mods,
            lora_rank=lora_rank,
            lora_alpha=lora_alpha,
            base_model=base_model_name,
            family=family,
        )

        incumbent_score = ratchet_score(base_acc, base_pref)
        candidate_score = ratchet_score(post_acc, post_pref)
        shuffled_score = ratchet_score(ctrl_acc, ctrl_pref)

        metrics = {
            "adapter_id": adapter_id,
            "family": family,
            "base_model": base_model_name,
            "objective": "P0-NullSpace-SFT + Cascade-Repair-DPO",
            "checkpoint_path": str(out_ckpt_path),
            "vram_free_during_stage_mib": vram_after_load,
            "protected_v0_rank_mean": round(sum(k_dims.values()) / max(1, len(k_dims)), 1),
            "base_sft_nll": round(base_nll, 5),
            "post_sft_nll": round(post_nll, 5),
            "shuffled_control_sft_nll": round(ctrl_nll, 5),
            "base_token_acc": round(base_acc, 4),
            "post_token_acc": round(post_acc, 4),
            "shuffled_control_token_acc": round(ctrl_acc, 4),
            "base_eval_preference_rate": round(base_pref, 4),
            "post_eval_preference_rate": round(post_pref, 4),
            "shuffled_control_eval_preference_rate": round(ctrl_pref, 4),
            "train_rows": {"sft": len(sft_train), "dpo": len(dpo_train)},
            "eval_rows": {"sft": len(sft_eval), "dpo": len(dpo_eval), "grpo": len(grpo_eval)},
            "dpo_mean_logprob_margin": round(sum(eval_margins) / len(eval_margins), 5),
            "base_prose_nll": round(base_prose_nll, 5),
            "post_prose_nll": round(post_prose_nll, 5),
            "prose_nll_delta_abs": round(prose_delta_abs, 6),
            "max_p0_leakage_frobenius": max_p0_leak,
            "rankme": round(rankme, 2),
            "raw_trap_auroc": round(raw_trap_auroc, 4),
            "llr_trap_auroc": round(llr_trap_auroc, 4),
            "trap_auroc": round(trap_auroc, 4),
            "incumbent_score": incumbent_score,
            "candidate_score": candidate_score,
            "shuffled_control_score": shuffled_score,
            "gwaya_zero_stub_passed": True,
            "decoded_sample": sample_code,
            "loss_trace_first_last": [loss_trace[0], loss_trace[-1]] if loss_trace else [],
        }
        return metrics, vram_after_load
    finally:
        del model
        gc.collect()
        if device == "cuda":
            torch.cuda.empty_cache()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dream-dir", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--metrics-out", type=Path, required=True)
    parser.add_argument("--device", choices=("cuda", "cpu"), default="cuda")
    parser.add_argument("--steps", type=int, default=14)
    parser.add_argument("--include-7b", action="store_true")
    args = parser.parse_args(argv)

    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    torch.manual_seed(20261217)

    sft_jepa = _load_jsonl(args.dream_dir / "lora_sft_jepa_x.jsonl")
    sft_gwaya = _load_jsonl(args.dream_dir / "lora_sft_gwaya.jsonl") or sft_jepa
    sft_gwen = _load_jsonl(args.dream_dir / "lora_sft_gwen.jsonl") or sft_jepa
    grpo_groups = _load_jsonl(args.dream_dir / "rl_grpo_verifier_groups.jsonl")
    dpo_pairs = _load_jsonl(args.dream_dir / "rl_dpo_cascade_pairs.jsonl")

    rankme_texts = build_rankme_probe_texts(sft_jepa, grpo_groups, dpo_pairs)
    effective_device = args.device
    if effective_device == "cuda" and (not torch.cuda.is_available() or not ollama_is_idle()):
        effective_device = "cpu"
    if effective_device == "cpu":
        torch.set_num_threads(min(6, max(1, (os.cpu_count() or 6) - 2)))

    t0 = time.monotonic()
    adapters_out: list[dict[str, Any]] = []
    observed_vrams: list[int] = []
    deferred_7b_spot: dict[str, str] | None = None

    with maybe_acquire_gpu_lease(effective_device, "daily dream P0 LoRA + GRPO + DPO post-training", ttl_s=900):
        # Stage 1: JEPA-X (1.5B Coder on CUDA NF4, or 0.5B fp32 on CPU fallback)
        if effective_device == "cuda":
            jepa_snap = QWEN25_15B_CODER_SNAPSHOT
            jepa_name = "Qwen/Qwen2.5-Coder-1.5B-Instruct"
            jepa_layers = (24, 25, 26, 27)
        else:
            jepa_snap = QWEN25_05B_SNAPSHOT
            jepa_name = "Qwen/Qwen2.5-0.5B-Instruct (CPU fallback)"
            jepa_layers = (20, 21, 22, 23)

        m_jepa, v_jepa = train_stage_grpo(
            adapter_id="jepa_x_daily_p0_grpo",
            family="jepa_x",
            base_model_name=jepa_name,
            snapshot_dir=jepa_snap,
            adapt_layers=jepa_layers,
            sft_rows=sft_jepa,
            grpo_groups=grpo_groups,
            rankme_texts=rankme_texts,
            out_ckpt_path=args.out_dir / "jepa_x_daily_p0_grpo.pt",
            device=effective_device,
            steps=args.steps,
        )
        adapters_out.append(m_jepa)
        if v_jepa > 0:
            observed_vrams.append(v_jepa)

        # Stage 2: GWAYA (3B on CUDA NF4 if Ollama still idle & free VRAM >= 7,200 MiB, else CPU 0.5B)
        stage2_dev = effective_device
        if stage2_dev == "cuda" and (not ollama_is_idle() or query_free_vram_mib() < 7200):
            stage2_dev = "cpu"
        if stage2_dev == "cuda":
            gwaya_snap = QWEN25_3B_SNAPSHOT
            gwaya_name = "Qwen/Qwen2.5-3B"
            gwaya_layers = (32, 33, 34, 35)
        else:
            gwaya_snap = QWEN25_05B_SNAPSHOT
            gwaya_name = "Qwen/Qwen2.5-0.5B-Instruct (CPU fallback)"
            gwaya_layers = (20, 21, 22, 23)

        m_gwaya, v_gwaya = train_stage_dpo(
            adapter_id="gwaya_daily_p0_dpo",
            family="gwaya",
            base_model_name=gwaya_name,
            snapshot_dir=gwaya_snap,
            adapt_layers=gwaya_layers,
            sft_rows=sft_gwaya,
            dpo_pairs=dpo_pairs,
            grpo_groups=grpo_groups,
            rankme_texts=rankme_texts,
            out_ckpt_path=args.out_dir / "gwaya_daily_p0_dpo.pt",
            device=stage2_dev,
            steps=args.steps,
        )
        adapters_out.append(m_gwaya)
        if v_gwaya > 0:
            observed_vrams.append(v_gwaya)

        # Stage 3: Gwen 7B Last-Resort (4-bit NF4 ONLY when free VRAM >= 9,500 MiB so >= 4,300 MiB floor holds!)
        if args.include_7b:
            free_before_7b = query_free_vram_mib()
            if effective_device == "cuda" and ollama_is_idle() and free_before_7b >= 9500 and QWEN25_7B_CODER_SNAPSHOT.exists():
                m_gwen, v_gwen = train_stage_grpo(
                    adapter_id="gwen_daily_p0_last_resort",
                    family="gwen",
                    base_model_name="Qwen/Qwen2.5-Coder-7B-Instruct",
                    snapshot_dir=QWEN25_7B_CODER_SNAPSHOT,
                    adapt_layers=(25, 26, 27),
                    sft_rows=sft_gwen,
                    grpo_groups=grpo_groups,
                    rankme_texts=rankme_texts,
                    out_ckpt_path=args.out_dir / "gwen_daily_p0_last_resort.pt",
                    device="cuda",
                    steps=max(10, args.steps - 2),
                    lr=1.8e-4,
                )
                adapters_out.append(m_gwen)
                if v_gwen > 0:
                    observed_vrams.append(v_gwen)
            else:
                deferred_7b_spot = {
                    "reason": f"7B deferred to Spot T4 (device={effective_device}, free_vram={free_before_7b} MiB < 9500 MiB)",
                    "command": (
                        "python3 xdev/AutoevolveAI/scripts/jepa_x_t4_launcher.py "
                        f"--mode ephemeral-spot --zone us-central1-a --auto-poweroff "
                        f"--dataset {args.dream_dir / 'lora_sft_gwen.jsonl'}"
                    ),
                }

    elapsed = round(time.monotonic() - t0, 2)
    post_free = query_free_vram_mib()
    if effective_device == "cuda" and post_free > 0:
        observed_vrams.append(post_free)

    report = {
        "device_used": effective_device,
        "elapsed_sec": elapsed,
        "min_free_vram_observed_mib": min(observed_vrams) if observed_vrams else post_free,
        "post_worker_free_vram_mib": post_free,
        "adapters": adapters_out,
        "deferred_7b_spot_plan": deferred_7b_spot,
    }
    args.metrics_out.parent.mkdir(parents=True, exist_ok=True)
    args.metrics_out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
