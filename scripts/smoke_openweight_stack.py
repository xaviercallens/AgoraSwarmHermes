#!/usr/bin/env python3
"""CPU smoke test of the open-weight Hermes stack against a FAKE Ollama (no GPU, no model, no network beyond 127.0.0.1).

It starts HiveMind's ``scripts/e16_fake_ollama.py`` in-process, starts the GWAYA-Lite gateway with the pack's own
``gateway_launch.json`` arguments (parsed by gwaya_lite's real parser; only the port and the Ollama URL are redirected), and then
sends requests the way Hermes would: an OpenAI-client style ``POST /v1/chat/completions`` with the model, base URL and key
placeholder read from the generated Hermes profile.  It checks the verdict field and the refusal behaviour:

  VERIFIED   tests supplied and passed          AUDITED     no tests supplied (must never be called VERIFIED)
  FAILED     only the visible test passes       UNVERIFIED  sandbox disabled (nothing was checked; must never be VERIFIED)
  403 for a non-loopback Host header, 400 for an empty request, exit 3 for a non-loopback bind, SSE frames end with the verdict.

Exit codes: 0 all checks passed, 1 a check failed, 2 not run (HiveMind checkout / pack / sandbox missing: never reported as success).
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pack_openweight_stack as pack  # noqa: E402

PROMPT = "Write a function add_two(a, b) that returns the sum of a and b."
REF = "def add_two(a, b):\n    return a + b\n"
T1, T2 = "assert add_two(1, 2) == 3", "assert add_two(2, 2) == 4"
NOT_RUN = 2


class NotRun(RuntimeError):
    """A precondition is missing: the smoke test did not run (exit 2)."""


def import_hivemind(root: Path) -> Dict[str, Any]:
    scripts = root / "scripts"
    for f in ("gwaya_lite.py", "e16_fake_ollama.py", "e16_ollama.py", "e15_gate.py"):
        if not (scripts / f).is_file():
            raise NotRun(f"{scripts / f} missing (set --hivemind-root / HIVEMIND_ROOT to a HiveMind checkout)")
    os.environ["CUDA_VISIBLE_DEVICES"] = ""  # CPU only; the fake never touches a GPU
    sys.path.insert(0, str(scripts))
    import e15_gate as gate_mod  # noqa: E402
    import e16_fake_ollama as fk  # noqa: E402
    import e16_ollama as oll  # noqa: E402
    import gwaya_lite as G  # noqa: E402
    return {"gate": gate_mod, "fk": fk, "oll": oll, "G": G}


class RunningGateway:
    """The gateway started through ``cmd_serve`` (the same code path as ``gwaya_lite.py serve``) in a thread."""

    def __init__(self, hm: Dict[str, Any], launch: Dict[str, Any], fake: Any) -> None:
        G, oll = hm["G"], hm["oll"]
        argv = list(launch["argv"])
        if "serve" not in argv:
            raise NotRun("gateway_launch.json has no 'serve' argument")
        args = G.build_parser().parse_args(argv[argv.index("serve"):])
        self.host_cfg, self.port_cfg, self.ollama_cfg = args.host, args.port, args.ollama_url  # what the pack asked for
        args.port, args.ollama_url = 0, fake.url  # only these two are redirected (ephemeral port, fake Ollama)
        self.holder: Dict[str, Any] = {}
        client = oll.Client(fake.url, retries=0)
        self.thread = threading.Thread(target=lambda: self.holder.setdefault("rc", G.cmd_serve(args, client, ready=lambda h: self.holder.setdefault("h", h))), daemon=True)
        self.thread.start()
        for _ in range(200):
            if "h" in self.holder or "rc" in self.holder:
                break
            time.sleep(0.05)
        if "h" not in self.holder:
            raise NotRun(f"gateway did not start (rc={self.holder.get('rc')})")
        self.port = self.holder["h"].server_address[1]

    def request(self, method: str, path: str, body: Optional[Dict[str, Any]] = None, headers: Optional[Dict[str, str]] = None) -> Tuple[int, str]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        raw = json.dumps(body).encode() if body is not None else None
        h = {"Content-Type": "application/json", **(headers or {})}
        conn.request(method, path, body=raw, headers=h)
        r = conn.getresponse()
        data = r.read().decode("utf-8", "replace")
        conn.close()
        return r.status, data

    def stop(self) -> int:
        self.holder["h"].shutdown()
        self.thread.join(30)
        return int(self.holder.get("rc", -1))


def hermes_request(profile: Dict[str, Any], content: str, **extra: Any) -> Tuple[str, Dict[str, Any], Dict[str, str]]:
    """(path, body, headers) as an OpenAI-compatible client configured by the Hermes profile would send them."""
    m = profile["model"]
    path = urlsplit(m["base_url"]).path.rstrip("/") + "/chat/completions"
    body = {"model": m["default"], "messages": [{"role": "system", "content": "You are a careful coding assistant."}, {"role": "user", "content": content}],
            "temperature": 0.2, "max_tokens": 512, "stream": False, **extra}
    return path, body, {"Authorization": f"Bearer {m['api_key']}", "User-Agent": "OpenAI/Python 1.99.0", "Accept": "application/json"}


def run(pack_out: Path, hivemind_root: Path, out: Callable[[str], None] = print) -> int:
    results: List[Tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, bool(ok), detail))
        out(f"  [{'ok  ' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail and not ok else ""))

    try:
        pm_path = pack_out / "pack_manifest.json"
        if not pm_path.is_file():
            raise NotRun(f"{pm_path} missing: build the pack first (pack_openweight_stack.py plan)")
        pm = pack.load_json(pm_path)
        launch = pack.load_json(pack_out / "gateway_launch.json")
        import yaml  # local import: pyyaml is a project dependency
        profile = yaml.safe_load((Path(pm["hermes_home"]) / "config.yaml").read_text(encoding="utf-8"))
        hm = import_hivemind(hivemind_root)
    except (OSError, ValueError, KeyError) as exc:
        raise NotRun(f"cannot read the pack: {type(exc).__name__}: {exc}") from exc
    gate_mod, fk, oll, G = hm["gate"], hm["fk"], hm["oll"], hm["G"]
    if not gate_mod.gate_available():
        raise NotRun("the E15 sandbox is unavailable on this host: every verdict would be UNVERIFIED, nothing to test")

    out("pack / profile checks")
    check("pack verifies (hashes, loopback-only Hermes profile)", not pack.verify_pack(pack_out), "; ".join(pack.verify_pack(pack_out))[:200])
    m = profile["model"]
    check("profile points at the loopback gateway and model id", pack.url_is_loopback(m["base_url"]) and m["default"] == G.SERVED_MODEL_ID and m["provider"] == "custom")
    check("profile has no fallback provider", profile.get("fallback_providers") == [] and "fallback_model" not in profile)
    check("launch config binds loopback", launch["argv"][launch["argv"].index("serve") + 1:][:2] == ["--host", "127.0.0.1"])

    # E16's fake GPU: patch the readers so no nvidia-smi is called.
    patched: List[Tuple[str, Any]] = []

    def patch(fake: Any) -> None:
        for name, fn in (("gpu_info", lambda *a, **k: {"name": "FakeGPU", "memory_total_mib": 15360, "driver": "0"}), ("gpu_memory_used_mib", lambda *a, **k: fake.gpu_read()),
                         ("gpu_compute_processes", lambda *a, **k: fake.procs())):
            patched.append((name, getattr(oll, name)))
            setattr(oll, name, fn)

    def unpatch() -> None:
        for name, fn in reversed(patched):
            setattr(oll, name, fn)
        patched.clear()

    def case(label: str, fake_kw: Dict[str, Any], content: str, expect: str, sandbox: bool = True, **extra: Any) -> None:
        fake = fk.FakeOllama({PROMPT: REF}, **fake_kw)
        fake.url = fake.start()
        patch(fake)
        gate_mod.set_sandbox_enabled(sandbox)
        gw = None
        try:
            gw = RunningGateway(hm, launch, fake)
            path, body, headers = hermes_request(profile, content, **extra)
            status, text = gw.request("POST", path, body, headers)
            obj = json.loads(text) if text.startswith("{") else {}
            v = (obj.get("gwaya") or {}).get("verdict")
            reply = (((obj.get("choices") or [{}])[0]).get("message") or {}).get("content", "")
            check(f"{label}: HTTP 200 and gwaya.verdict == {expect}", status == 200 and v == expect, f"status {status}, verdict {v}")
            check(f"{label}: reply text states the verdict and the caveat", f"GWAYA-Lite: {expect}" in reply and "never 'correct'" in reply)
            if expect != "VERIFIED":
                verdict_lines = [ln for ln in reply.splitlines() if ln.startswith("GWAYA-Lite: ")]
                check(f"{label}: the verdict line never says VERIFIED", len(verdict_lines) == 1 and "VERIFIED" not in verdict_lines[0].replace("UNVERIFIED", ""), str(verdict_lines))
            check(f"{label}: model id echoed", obj.get("model") == G.SERVED_MODEL_ID)
        finally:
            if gw is not None:
                gw.stop()
            gate_mod.set_sandbox_enabled(True)
            unpatch()
            fake.stop()

    out("requests as Hermes would send them (fake Ollama, CPU)")
    tests_block = f"\n\n```tests\n{T1}\n{T2}\n```\n"
    case("verified", {"ability": {"1.5b": 1.0}}, PROMPT + tests_block, "VERIFIED")
    case("no tests", {"ability": {"1.5b": 1.0}}, PROMPT, "AUDITED")
    case("wrong answer", {"ability": {"1.5b": 0, "3b": 0, "7b": 0}, "repair_ability": 0, "wrong": "cheat"}, PROMPT + tests_block, "FAILED")
    case("sandbox off", {"ability": {"1.5b": 1.0}}, PROMPT + tests_block, "UNVERIFIED", sandbox=False)

    out("protocol refusals and streaming")
    fake = fk.FakeOllama({PROMPT: REF}, ability={"1.5b": 1.0})
    fake.url = fake.start()
    patch(fake)
    gw = RunningGateway(hm, launch, fake)
    try:
        path, body, headers = hermes_request(profile, PROMPT + tests_block)
        s, _ = gw.request("POST", path, body, {**headers, "Host": "evil.example"})
        check("non-loopback Host header refused (403)", s == 403, f"status {s}")
        s, _ = gw.request("POST", path, {"model": G.SERVED_MODEL_ID, "messages": []}, headers)
        check("empty messages refused (400)", s == 400, f"status {s}")
        s, text = gw.request("GET", urlsplit(m["base_url"]).path.rstrip("/") + "/models", None, headers)
        check("/v1/models lists the model id", s == 200 and json.loads(text)["data"][0]["id"] == G.SERVED_MODEL_ID, f"status {s}")
        p2, b2, h2 = hermes_request(profile, PROMPT + tests_block, stream=True)
        s, text = gw.request("POST", p2, b2, h2)
        frames = [ln[6:] for ln in text.splitlines() if ln.startswith("data: ")]
        stop = [json.loads(f) for f in frames if f != "[DONE]" and json.loads(f)["choices"][0]["finish_reason"] == "stop"]
        check("streamed reply ends with a stop frame carrying the verdict and [DONE]", s == 200 and frames[-1] == "[DONE]" and bool(stop) and stop[0].get("gwaya", {}).get("verdict") == "VERIFIED")
    finally:
        rc = gw.stop()
        unpatch()
        fake.stop()
    check("gateway stops cleanly on shutdown (exit 0)", rc == 0, f"rc {rc}")
    rc_bind = G.main(["serve", "--host", "0.0.0.0", "--port", "0"], oll.Client("http://127.0.0.1:1", retries=0))
    check("non-loopback bind refused without a key (exit 3)", rc_bind == 3, f"rc {rc_bind}")

    failed = [n for n, ok, _ in results if not ok]
    if not results:
        raise NotRun("no check ran")
    out(f"{len(results) - len(failed)}/{len(results)} checks passed" + (f"; FAILED: {failed}" if failed else ""))
    return 1 if failed else 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="CPU smoke test: gateway + fake Ollama + a Hermes-style client (exit 0 pass, 1 fail, 2 not run)")
    ap.add_argument("--pack-out", required=True, help="a pack directory built by pack_openweight_stack.py plan")
    ap.add_argument("--hivemind-root", default=os.environ.get("HIVEMIND_ROOT", "~/HiveMind"))
    args = ap.parse_args(argv)
    try:
        return run(Path(args.pack_out), Path(args.hivemind_root).expanduser())
    except NotRun as exc:
        print(f"NOT RUN: {exc}", file=sys.stderr)
        return NOT_RUN


if __name__ == "__main__":
    sys.exit(main())
