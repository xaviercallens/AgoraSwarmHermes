"""Task bank with executable ground truth, split by *family* so evaluation uses unseen problem types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agora_control.verified.tasks_lean_ramp import LEAN_RAMP
from agora_control.verified.tasks_v2 import LEAN_V2, PYTHON_V2, QUANTUM_V2


@dataclass(frozen=True)
class Task:
    task_id: str
    family: str
    domain: str
    split: str  # "train" | "test"
    prompt: str
    kind: str  # "python" | "lean" | "sql"
    check: dict[str, Any] = field(default_factory=dict)


PY = "Write a Python function `solve({sig})` that {spec}. Answer with one ```python block containing only the code."
QC = ("Using Qiskit (`from qiskit import QuantumCircuit`), write `solve({sig})` returning a QuantumCircuit {spec}. "
      "No measurements. Qubit 0 is the least significant bit. Answer with one ```python block.")
LEAN = ("Prove this Lean 4 theorem using core Lean only (no Mathlib). Give only the tactic proof that follows `:= by`, "
        "in one ```lean block.\n\ntheorem t {statement}")

# (family, domain, split, signature, spec template, reference template, cases, instances)
_PYTHON: list[tuple[str, str, str, str, str, str, str, list[int]]] = [
    ("sum_multiples", "code", "train", "n", "returns the sum of the integers in [1, n] divisible by {k}", "def solve(n): return sum(i for i in range(1,n+1) if i%{k}==0)", "[(0,),(1,),(17,),(100,)]", [3, 4, 7]),
    ("clamp_list", "code", "train", "xs", "returns xs with every value clamped to [-{k}, {k}]", "def solve(xs): return [max(-{k},min({k},x)) for x in xs]", "[([],),([1,-9,30,4],),([100,-100,0],)]", [2, 5, 10]),
    ("count_digit", "code", "train", "n", "returns how many times the digit {k} appears in the decimal form of abs(n)", "def solve(n): return str(abs(n)).count('{k}')", "[(0,),(1203,),(-777717,),(9090909,)]", [0, 7, 9]),
    ("rotate_list", "code", "train", "xs", "returns the list xs rotated left by {k} positions", "def solve(xs): return xs[{k}%len(xs):]+xs[:{k}%len(xs)] if xs else []", "[([],),([1],),([1,2,3,4,5],)]", [1, 2, 7]),
    ("caesar", "code", "train", "s", "shifts each lowercase ASCII letter of s by {k} positions cyclically, leaving other characters unchanged", "def solve(s): return ''.join(chr((ord(c)-97+{k})%26+97) if 'a'<=c<='z' else c for c in s)", "[('',),('abc xyz!',),('Hello World',)]", [1, 3, 13]),
    ("pair_sum", "solver", "train", "xs", "returns the sorted list of distinct pairs [a, b] with a <= b taken from two different positions of xs with a + b == {k}", "def solve(xs): return sorted({{tuple(sorted((xs[i],xs[j]))) for i in range(len(xs)) for j in range(i+1,len(xs)) if xs[i]+xs[j]=={k}}})", "[([],),([1,4,2,3,4,1],),([5,0,5,0],)]", [5, 6, 8]),
    ("linear_dioph", "solver", "train", "n", "returns the number of pairs of non-negative integers (x, y) with {k}*x + 5*y == n", "def solve(n): return sum(1 for x in range(n//{k}+1) if (n-{k}*x)%5==0)", "[(0,),(7,),(60,),(101,)]", [2, 3, 7]),
    ("smallest_crt", "solver", "train", "a, b", "returns the smallest non-negative integer x with x % {k} == a and x % 11 == b (0 <= a < {k}, 0 <= b < 11)", "def solve(a,b): return next(x for x in range({k}*11) if x%{k}==a and x%11==b)", "[(0,0),(1,3),(2,10)]", [3, 7, 13]),
    ("gc_count", "bio", "train", "seq", "returns the number of windows of length {k} of the DNA string seq that contain at least {k}-1 bases that are G or C", "def solve(seq): return sum(1 for i in range(len(seq)-{k}+1) if sum(c in 'GC' for c in seq[i:i+{k}])>={k}-1)", "[('',),('ATGCGCGTATGCCC',),('AAAA',),('GGGGGGG',)]", [3, 4, 5]),
    ("rev_comp_kmers", "bio", "train", "seq", "returns the sorted distinct {k}-mers of seq whose reverse complement also occurs in seq (DNA alphabet ACGT)", "def solve(seq):\n    K={{seq[i:i+{k}] for i in range(len(seq)-{k}+1)}}\n    return sorted(x for x in K if x[::-1].translate(str.maketrans('ACGT','TGCA')) in K)", "[('',),('ACGTACGGATCC',),('AAAAATTTTT',)]", [2, 3, 4]),
    # ---- unseen families, evaluation only
    ("run_length", "code", "test", "s", "run-length encodes s as a list of [char, count] pairs, splitting runs longer than {k} into several pairs of at most {k}", "def solve(s):\n    out=[]\n    for c in s:\n        if out and out[-1][0]==c and out[-1][1]<{k}: out[-1][1]+=1\n        else: out.append([c,1])\n    return out", "[('',),('aaaaaaaabccc',),('abab',)]", [2, 3, 5]),
    ("kth_distinct", "code", "test", "xs", "returns the {k}-th largest distinct value of xs, or None if there are fewer distinct values", "def solve(xs):\n    d=sorted(set(xs),reverse=True)\n    return d[{k}-1] if len(d)>={k} else None", "[([],),([3,3,3],),([5,1,9,9,7,2],)]", [1, 2, 3]),
    ("window_max", "code", "test", "xs", "returns the maximum of every contiguous window of length {k} (empty list if xs is shorter)", "def solve(xs): return [max(xs[i:i+{k}]) for i in range(len(xs)-{k}+1)]", "[([],),([1,3,-1,-3,5,3,6,7],),([4],)]", [1, 3, 4]),
    ("digit_root_filter", "code", "test", "xs", "returns the elements of xs (non-negative integers) whose repeated digit sum (digital root) equals {k}", "def solve(xs): return [x for x in xs if (0 if x==0 else 1+(x-1)%9)=={k}]", "[([],),([0,9,18,19,10,1,29,999],),([11,2,20],)]", [1, 2, 9]),
    ("coin_ways", "solver", "test", "n", "returns the number of ways to make amount n with unlimited coins 1, {k} and 7 (order ignored)", "def solve(n):\n    w=[1]+[0]*n\n    for c in (1,{k},7):\n        for a in range(c,n+1): w[a]+=w[a-c]\n    return w[n]", "[(0,),(1,),(20,),(53,)]", [2, 3, 5]),
    ("subset_sum", "solver", "test", "xs", "returns True if some non-empty subset of xs sums to exactly {k}, else False", "def solve(xs):\n    S=set()\n    for x in xs: S|={{s+x for s in S}}|{{x}}\n    return {k} in S", "[([],),([3,34,4,12,5,2],),([-1,1],),([10,20],)]", [0, 9, 30]),
    ("grid_paths", "solver", "test", "r, c", "returns the number of monotone lattice paths from (0,0) to (r,c) (steps +1 row or +1 column) that never visit a cell where row == column + {k}", "def solve(r,c):\n    from functools import lru_cache\n    @lru_cache(None)\n    def f(i,j):\n        if i<0 or j<0 or i==j+{k}: return 0\n        return 1 if i==j==0 else f(i-1,j)+f(i,j-1)\n    return f(r,c)", "[(0,0),(3,3),(6,4),(8,10)]", [1, 2, 4]),
    ("orf_lengths", "bio", "test", "seq", "returns the sorted lengths in codons (start included, stop excluded) of the forward-strand ORFs of the DNA string seq in reading frame {k}: an ORF starts at the first ATG after the previous stop and ends at TAA, TAG or TGA", "def solve(seq):\n    out=[];n=None\n    for i in range({k},len(seq)-2,3):\n        c=seq[i:i+3]\n        if n is None:\n            if c=='ATG': n=1\n        elif c in ('TAA','TAG','TGA'): out.append(n); n=None\n        else: n+=1\n    return sorted(out)", "[('',),('ATGAAATAGATGCCCGGGTGA',),('CATGATGTTTTAACATGGGATAG',),('AATGCCCTGAATGTAG',)]", [0, 1, 2]),
    ("hamming_clusters", "bio", "test", "seqs", "returns the number of connected components when equal-length DNA strings in seqs are linked if their Hamming distance is at most {k}", "def solve(seqs):\n    p=list(range(len(seqs)))\n    def f(x):\n        while p[x]!=x: x=p[x]\n        return x\n    for i in range(len(seqs)):\n        for j in range(i):\n            if sum(a!=b for a,b in zip(seqs[i],seqs[j]))<={k}: p[f(i)]=f(j)\n    return len({{f(i) for i in range(len(seqs))}})", "[([],),(['AAAA','AAAT','AATT','GGGG','GGGC','CCCC'],),(['ACGT','TGCA'],)]", [0, 1, 2]),
]

_QUANTUM: list[tuple[str, str, str, str, str, str, list[int]]] = [
    ("ghz", "train", "", "on {k} qubits preparing the GHZ state (|0...0> + |1...1>)/sqrt(2)", "def solve():\n    q=QuantumCircuit({k}); q.h(0)\n    for i in range({k}-1): q.cx(i,i+1)\n    return q", "[()]", [2, 3, 5]),
    ("basis", "train", "", "on 4 qubits preparing the computational basis state of the integer {k}", "def solve():\n    q=QuantumCircuit(4)\n    for i in range(4):\n        if {k}>>i&1: q.x(i)\n    return q", "[()]", [5, 9, 14]),
    ("uniform_subset", "train", "", "on 4 qubits whose {k} lowest qubits are in uniform superposition and all others are |0>", "def solve():\n    q=QuantumCircuit(4)\n    for i in range({k}): q.h(i)\n    return q", "[()]", [1, 2, 3]),
    ("w_like_pair", "train", "theta", "on 2 qubits with P(|00>) = cos(theta/2)^2 and P(|11>) = sin(theta/2)^2 after applying only real rotations", "def solve(theta):\n    q=QuantumCircuit(2); q.ry(theta,0); q.cx(0,1); return q", "[(0.3,),(1.2,),(2.5,)]", [0]),
    ("parity_state", "test", "", "on {k} qubits preparing the uniform superposition of all basis states with an even number of ones", "def solve():\n    q=QuantumCircuit({k})\n    for i in range({k}-1): q.h(i); q.cx(i,{k}-1)\n    return q", "[()]", [2, 3, 4]),
    ("complement_pair", "test", "", "on 4 qubits preparing (|x> + |15-x>)/sqrt(2) for x = {k}", "def solve():\n    q=QuantumCircuit(4); q.h(0)\n    for i in range(1,4): q.cx(0,i)\n    for i in range(4):\n        if {k}>>i&1: q.x(i)\n    return q", "[()]", [3, 5, 6]),
    ("biased_register", "test", "p", "on {k} qubits where every qubit is independently measured as 1 with probability p", "def solve(p):\n    q=QuantumCircuit({k})\n    for i in range({k}): q.ry(2*math.asin(math.sqrt(p)),i)\n    return q", "[(0.1,),(0.5,),(0.9,)]", [1, 2, 3]),
]

# (family, split, statement template, reference proof, instances)
_LEAN: list[tuple[str, str, str, str, list[int]]] = [
    ("add_shift", "train", "(n : Nat) : n + {k} = {k} + n", "omega", [1, 4, 9]),
    ("mul_two", "train", "(n : Nat) : {k} * n + n = ({k} + 1) * n", "omega", [2, 3, 5]),
    ("len_append", "train", "(xs : List Nat) : (xs ++ List.replicate {k} 0).length = xs.length + {k}", "simp", [1, 2, 6]),
    ("le_succ", "train", "(a b : Nat) (h : a + {k} ≤ b) : a < b", "omega", [1, 3, 8]),
    ("even_double", "train", "(n : Nat) : (2 * n + {k} * 2) % 2 = 0", "omega", [1, 5, 7]),
    ("max_le", "test", "(a b : Nat) : min a (b + {k}) ≤ max a b + {k}", "omega", [1, 2, 7]),
    ("sum_replicate", "test", "(n : Nat) : (List.replicate n {k}).sum = n * {k}", "induction n with\n| zero => simp\n| succ m ih => simp [List.replicate_succ, ih, Nat.succ_mul, Nat.add_comm]", [2, 3, 5]),
    ("map_len", "test", "(xs : List Nat) : ((xs.map (· + {k})).reverse).length = xs.length", "simp", [1, 4, 9]),
    ("foldl_count", "test", "(xs : List Nat) : xs.foldl (fun acc _ => acc + {k}) 0 = {k} * xs.length", "have h : ∀ (ys : List Nat) (a : Nat), ys.foldl (fun acc _ => acc + {k}) a = a + {k} * ys.length := by\n  intro ys\n  induction ys with\n  | nil => simp\n  | cons y ys ih =>\n    intro a\n    simp only [List.foldl_cons, List.length_cons, ih]\n    omega\nsimpa using h xs 0", [1, 2, 3]),
    ("mod_step", "test", "(n : Nat) : (n + {k}) % {k} = n % {k}", "exact Nat.add_mod_right n _", [3, 5, 12]),
]

_SCHEMA = ("DuckDB tables: experiments(exp_id, exp_num, wave, title, status, outcome_class, oreo_score, oreo_tier); "
           "cohorts(cohort_id, name, cancer_type, source_repo, n_samples, is_restricted_holdout); "
           "contrasts(contrast_id, exp_id, cohort_id, endpoint, metric_name, arm_value, baseline_value, delta); "
           "lessons(lesson_id, lesson_num, title); scripts(script_id, exp_id, kind, line_count, has_selftest).")

# (family, split, question template, reference query, instances)
_SQL: list[tuple[str, str, str, str, list[int]]] = [
    ("wave_count", "train", "return one column: the number of experiments in wave {k}", "select count(*) from experiments where wave={k}", [0, 1, 2]),
    ("long_scripts", "train", "return script_id of scripts with more than {k} lines", "select script_id from scripts where line_count>{k}", [200, 400, 600]),
    ("tier_count", "train", "return oreo_tier and the number of experiments per tier, only for experiments with exp_num > {k}", "select oreo_tier,count(*) from experiments where exp_num>{k} group by oreo_tier", [10, 100, 200]),
    ("lessons_after", "train", "return lesson_id and title of lessons whose lesson_num is greater than {k}", "select lesson_id,title from lessons where lesson_num>{k}", [10, 25, 38]),
    ("cohort_reuse", "test", "return cohort_id and the number of distinct experiments, for cohorts that appear in the contrasts of at least {k} distinct experiments", "select cohort_id,count(distinct exp_id) from contrasts where cohort_id is not null group by cohort_id having count(distinct exp_id)>={k}", [2, 3, 5]),
    ("positive_delta", "test", "return the distinct exp_id of experiments of wave at least {k} that have at least one contrast with delta > 0", "select distinct e.exp_id from experiments e join contrasts c on c.exp_id=e.exp_id where e.wave>={k} and c.delta>0", [1, 2, 4]),
    ("selftest_share", "test", "return script kind and the number of scripts having a selftest, for kinds with at least {k} such scripts", "select kind,count(*) from scripts where has_selftest group by kind having count(*)>={k}", [1, 5, 20]),
    ("open_cohorts", "test", "return cohort_id of cohorts that are not restricted holdouts and have cancer_type containing the letter combination given by position {k} of the list ['br','lu','co']", "select cohort_id from cohorts where not is_restricted_holdout and cancer_type ilike '%'||(['br','lu','co'])[{k}]||'%'", [1, 2, 3]),
]


def build_tasks(bank: str = "v2") -> list[Task]:
    """`v1` = original 130 tasks; `v2` = 212 tasks; `lean_ramp` / `v2_lean_ramp` add the opt-in LeanLib easy ramp."""
    if bank not in ("v1", "v2", "lean_ramp", "v2_lean_ramp"):
        raise ValueError("bank must be v1, v2, lean_ramp, or v2_lean_ramp")
    tasks: list[Task] = []
    if bank == "lean_ramp":
        for fam, rung, split, statement, proof, ks in LEAN_RAMP:
            for k in ks:
                st = statement.replace("{k}", str(k))
                tasks.append(
                    Task(
                        f"{fam}-{k}",
                        fam,
                        "lean",
                        split,
                        LEAN.format(statement=st),
                        "lean",
                        {"statement": st, "reference": proof.replace("{k}", str(k)), "rung": rung},
                    )
                )
        return tasks

    v2 = bank in ("v2", "v2_lean_ramp")
    for fam, dom, split, sig, spec, ref, cases, ks in _PYTHON + (PYTHON_V2 if v2 else []):
        legacy = (fam, dom, split, sig, spec, ref, cases, ks) in _PYTHON  # v1 rows keep str.format (they use {{ }})
        for k in ks:
            tasks.append(Task(f"{fam}-{k}", fam, dom, split, PY.format(sig=sig, spec=spec.format(k=k)), "python",
                              {"reference": ref.format(k=k) if legacy else ref.replace("{k}", str(k)), "cases": cases}))
    for fam, split, sig, spec, ref, cases, ks in _QUANTUM + (QUANTUM_V2 if v2 else []):
        for k in ks:
            reference = "import math\nfrom qiskit import QuantumCircuit\n" + ref.replace("{k}", str(k))
            tasks.append(Task(f"{fam}-{k}", fam, "quantum", split, QC.format(sig=sig, spec=spec.replace("{k}", str(k))), "python",
                              {"reference": reference, "cases": cases}))
    lean_rows = _LEAN + (LEAN_V2 if v2 else [])
    for fam, split, statement, proof, ks in lean_rows:
        for k in ks:
            st = statement.replace("{k}", str(k))
            tasks.append(Task(f"{fam}-{k}", fam, "lean", split, LEAN.format(statement=st), "lean",
                              {"statement": st, "reference": proof.replace("{k}", str(k))}))
    if bank == "v2_lean_ramp":
        for fam, rung, split, statement, proof, ks in LEAN_RAMP:
            for k in ks:
                st = statement.replace("{k}", str(k))
                tasks.append(
                    Task(
                        f"{fam}-{k}",
                        fam,
                        "lean",
                        split,
                        LEAN.format(statement=st),
                        "lean",
                        {"statement": st, "reference": proof.replace("{k}", str(k)), "rung": rung},
                    )
                )
    for fam, split, question, query, ks in _SQL:
        for k in ks:
            tasks.append(Task(f"{fam}-{k}", fam, "biodata_sql", split,
                              f"{_SCHEMA}\nWrite one SELECT query to {question.format(k=k)}. Answer with one ```sql block.",
                              "sql", {"reference": query.replace("{k}", str(k))}))
    return tasks
