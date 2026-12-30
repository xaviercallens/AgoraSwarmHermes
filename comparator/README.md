# AMCP statements apart from their proofs

**Status (30 December 2026): written by an AI (Claude Code). No human has read the statements yet.** Nothing new is proved here.

`AmcpChallenge.lean` holds five definitions and three statements about AMCP events: who may send a decision, when an event is
accepted, and that an invalid signature is refused. To know what is claimed, read that file and nothing else.
`lake comparator` (part of Lean since 4.35) then checks that `lean4/AgoraSpec/GovernanceAmcp.lean` proves exactly these
statements, from these definitions, with the three usual axioms, and replays the proofs in the kernel.

| comparison | what is altered | expected verdict |
|---|---|---|
| `accept` | nothing | accepted |
| `reject_statement` | the longest lifetime, 60 s instead of 3600 s | refused: statement |
| `reject_definition` | an AI agent may also send a decision | refused: definition |
| `reject_axiom` | `propext` not permitted | refused: axiom |

`python3 comparator/run_comparator.py` runs the four in a temporary copy of `lean4/` on Lean 4.36. `lean4/` itself keeps its
version and its certificate. It needs `elan` and `bubblewrap`, and takes about 15 seconds once Lean 4.36 is installed.

## What this does not say

- That the statements mean what their names say. That is for a human reader.
- That the Python code follows them. `tests/test_amcp_conformance.py` compares the Python verifier with a hand copy of
  `amcpAccepts` on a grid of cases. It is a test, not a proof.
- Anything about the signature. AMCP events are signed with HMAC-SHA256 and a shared key: whoever can check an event can also
  sign one, under any sender name. The Lean model takes "the signature is valid" as an input.

## Two locks, two strengths

- `agora_control.lean_lock` compares text before Lean runs. It is quick, strict, and used by `verify_lean_file`.
- The comparator compares what Lean elaborated. It is the stronger check, but it needs a Lake project and a statement file.
