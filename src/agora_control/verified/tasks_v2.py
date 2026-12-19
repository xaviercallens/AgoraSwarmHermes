"""Bank v2: 26 additional problem families. v1 is unchanged so earlier results stay comparable.

Each row is a family with a few numeric instances; the oracle (not the model) decides every answer, and every reference
must pass `scripts/selfcheck_oracles.py` before any run. Splits are by family, as in v1.
"""

from __future__ import annotations

# (family, domain, split, signature, spec template, reference template, cases, instances)
PYTHON_V2: list[tuple[str, str, str, str, str, str, str, list[int]]] = [
    ("prefix_sums_mod", "code", "train", "xs", "returns the list of prefix sums of xs, each taken modulo {k}",
     "def solve(xs):\n    s=0;o=[]\n    for x in xs:\n        s=(s+x)%{k}; o.append(s)\n    return o", "[([],),([1,2,3],),([5,9,14,2],)]", [3, 5, 7, 10]),
    ("count_greater", "code", "train", "xs", "returns how many elements of xs are strictly greater than {k}",
     "def solve(xs): return sum(1 for x in xs if x>{k})", "[([],),([1,5,9,12],),([7,7,7],)]", [0, 5, 7, 10]),
    ("repeat_chars", "code", "train", "s", "returns s with every character repeated {k} times",
     "def solve(s): return ''.join(c*{k} for c in s)", "[('',),('ab',),('xyz',)]", [2, 3, 4]),
    ("stairs_ways", "solver", "train", "n", "returns the number of ways to climb n stairs taking 1 or {k} steps at a time (order matters)",
     "def solve(n):\n    w=[1]+[0]*n\n    for i in range(1,n+1):\n        w[i]=w[i-1]+(w[i-{k}] if i>={k} else 0)\n    return w[n]", "[(0,),(1,),(5,),(9,)]", [2, 3, 4]),
    ("divisors_sum", "solver", "train", "n", "returns the sum of the divisors d of n (1 <= d <= n) with d % {k} == 0",
     "def solve(n): return sum(d for d in range(1,n+1) if n%d==0 and d%{k}==0)", "[(1,),(12,),(36,),(60,)]", [1, 2, 3]),
    ("gc_content", "bio", "train", "seq", "returns the fraction of G or C bases in the DNA string seq rounded to {k} decimals, 0.0 for the empty string",
     "def solve(seq): return round(sum(c in 'GC' for c in seq)/len(seq),{k}) if seq else 0.0", "[('',),('ACGT',),('GGGCAT',)]", [2, 3, 4]),
    ("kmer_count", "bio", "train", "seq", "returns the number of distinct {k}-mers of the DNA string seq",
     "def solve(seq): return len({seq[i:i+{k}] for i in range(len(seq)-{k}+1)})", "[('',),('ACGTAC',),('AAAAAA',)]", [2, 3, 4]),
    ("top_k_sum", "code", "test", "xs", "returns the sum of the {k} largest values of xs (all of xs if it has fewer than {k} values)",
     "def solve(xs): return sum(sorted(xs,reverse=True)[:{k}])", "[([],),([3,1,2],),([5,5,1,9,4],)]", [1, 2, 3]),
    ("every_kth", "code", "test", "xs", "returns the elements of xs at indices 0, {k}, 2*{k}, ... in order",
     "def solve(xs): return xs[::{k}]", "[([],),([1,2,3,4,5,6,7],),([9],)]", [2, 3, 4]),
    ("pair_diff_count", "code", "test", "xs", "returns the number of index pairs i < j with xs[j] - xs[i] == {k}",
     "def solve(xs): return sum(1 for i in range(len(xs)) for j in range(i+1,len(xs)) if xs[j]-xs[i]=={k})", "[([],),([1,3,5,7],),([4,4,6,8,6],)]", [2, 0, 4]),
    ("lis_threshold", "solver", "test", "xs", "returns the length of the longest strictly increasing subsequence of the elements of xs that are >= {k} (0 if none)",
     "def solve(xs):\n    ys=[x for x in xs if x>={k}]\n    best=[1]*len(ys)\n    for i in range(len(ys)):\n        for j in range(i):\n            if ys[j]<ys[i]: best[i]=max(best[i],best[j]+1)\n    return max(best,default=0)", "[([],),([3,1,4,1,5,9,2,6],),([5,4,3],)]", [0, 2, 4]),
    ("grid_paths_mod", "solver", "test", "r, c", "returns the number of monotone lattice paths from (0,0) to (r,c) with unit steps right or down, modulo {k}",
     "def solve(r,c):\n    from math import comb\n    return comb(r+c,r)%{k}", "[(0,0),(2,3),(5,5),(8,6)]", [7, 11, 13]),
    ("min_coins", "solver", "test", "n", "returns the minimum number of coins from the denominations 1, {k} and 9 needed to make amount n",
     "def solve(n):\n    INF=10**9\n    d=[0]+[INF]*n\n    for i in range(1,n+1):\n        for c in (1,{k},9):\n            if i>=c: d[i]=min(d[i],d[i-c]+1)\n    return d[n]", "[(0,),(7,),(18,),(23,)]", [4, 5, 6]),
    ("codons_offset", "bio", "test", "seq", "returns the list of codons (3 letters, a trailing partial codon is dropped) of the DNA string seq read from offset {k}",
     "def solve(seq):\n    s=seq[{k}:]\n    return [s[i:i+3] for i in range(0,len(s)-len(s)%3,3)]", "[('',),('ATGGCCTAA',),('ACGTACGTAC',)]", [0, 1, 2]),
    ("motif_gap", "bio", "test", "seq", "returns the sorted start positions i where seq[i:i+2] == 'GA', exactly {k} arbitrary bases follow, and the next base is 'T'",
     "def solve(seq): return [i for i in range(len(seq)-{k}-2) if seq[i:i+2]=='GA' and seq[i+2+{k}]=='T']", "[('',),('GATGACT',),('GAAATGAGGT',)]", [0, 1, 2]),
    ("revcomp_palindromes", "bio", "test", "seq", "returns how many substrings of length {k} of the DNA string seq equal their own reverse complement",
     "def solve(seq):\n    t=str.maketrans('ACGT','TGCA')\n    return sum(1 for i in range(len(seq)-{k}+1) if seq[i:i+{k}]==seq[i:i+{k}].translate(t)[::-1])", "[('',),('GAATTC',),('ACGTACGT',)]", [2, 4, 6]),
]

# (family, split, signature, spec template, reference template, cases, instances)
QUANTUM_V2: list[tuple[str, str, str, str, str, str, list[int]]] = [
    ("ghz_minus", "train", "", "on {k} qubits preparing (|0...0> - |1...1>)/sqrt(2)",
     "def solve():\n    q=QuantumCircuit({k}); q.h(0)\n    for i in range({k}-1): q.cx(i,i+1)\n    q.z(0)\n    return q", "[()]", [2, 3, 4]),
    ("high_bit_one", "train", "", "on {k} qubits preparing the uniform superposition over all {k}-bit strings whose highest bit is 1",
     "def solve():\n    q=QuantumCircuit({k})\n    for i in range({k}-1): q.h(i)\n    q.x({k}-1)\n    return q", "[()]", [2, 3, 4]),
    ("phase_marked", "test", "", "on 3 qubits preparing the uniform superposition over all 8 basis states with the amplitude of |{k}> negated",
     "def solve():\n    q=QuantumCircuit(3); q.h([0,1,2])\n    for i in range(3):\n        if not ({k}>>i)&1: q.x(i)\n    q.h(2); q.ccx(0,1,2); q.h(2)\n    for i in range(3):\n        if not ({k}>>i)&1: q.x(i)\n    return q", "[()]", [0, 3, 5, 6]),
    ("swap_halves", "test", "", "on 4 qubits preparing the basis state whose two low bits and two high bits are swapped relative to the integer {k}",
     "def solve():\n    q=QuantumCircuit(4); m=(({k}&3)<<2)|({k}>>2)\n    for i in range(4):\n        if (m>>i)&1: q.x(i)\n    return q", "[()]", [1, 6, 11, 14]),
]

# (family, split, statement template, reference proof, instances)
LEAN_V2: list[tuple[str, str, str, str, list[int]]] = [
    ("add_zero_shift", "train", "(n : Nat) : n + 0 + {k} = n + {k}", "omega", [1, 2, 3]),
    ("lt_mul", "train", "(a : Nat) (h : 0 < a) : a < a * {k} + a", "omega", [1, 2, 3]),
    ("min_add", "test", "(a b : Nat) : min (a + {k}) (b + {k}) = min a b + {k}", "omega", [1, 3, 7]),
    ("map_mul_len", "test", "(xs : List Nat) : (xs.map (· * {k})).length + 0 = xs.length", "simp", [2, 3, 5]),
    ("div_cancel", "test", "(n : Nat) : ({k} * n) / {k} = n", "omega", [2, 3, 5]),
    ("append_rep_len", "test", "(xs ys : List Nat) : (xs ++ ys ++ List.replicate {k} 0).length = xs.length + ys.length + {k}", "simp <;> omega", [1, 2, 4]),
]
