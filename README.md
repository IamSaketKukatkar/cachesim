# cachesim

**Eleven cache eviction policies written from their papers, checked against
slow reference implementations, and compared on real production traces.**

When a cache is full, something has to go. *Which* key you throw out decides
how often the cache misses. cachesim implements the classic policies (FIFO,
LRU, CLOCK, LFU, 2Q, ARC, LIRS) and the modern ones (SIEVE, S3-FIFO,
W-TinyLFU), plus Belady's MIN as the best any policy could do, behind one
small interface. You can replay a trace of real requests through all of them
and see the miss ratio of each at several cache sizes, or use any of them as
a real `get`/`put` cache in a Python program. It is about 3,900 lines of
Python with **no runtime dependencies**.

[![CI](https://github.com/IamSaketKukatkar/cachesim/actions/workflows/ci.yml/badge.svg)](https://github.com/IamSaketKukatkar/cachesim/actions/workflows/ci.yml)

## The three results (all measured on 24 Dec 2026)

1. **Correctness.** Every policy is replayed next to a slow, list-based
   reference implementation, and the two must agree on every single request.
   On 10,000 generated random and adversarial traces
   (2,105,674 requests, 110,000 fast-versus-reference
   replays) there were **0 differences**. The same run checks that Belady's
   MIN is never beaten, that MIN equals an exhaustive search, and that
   Mattson's one-pass LRU curve equals direct simulation.
2. **A reproduced paper.** On the traces that the ARC paper's authors
   released, cachesim gives the paper's published hit ratios: **63 of
   the 63 LRU, ARC and MIN numbers I checked match to within 0.02
   percentage points** (largest gap: 0.02). The paper's LFU column and
   one LIRS cell do *not* match, and that is reported below as well.
3. **Speed.** Pure Python, one thread, Apple M5: from 0.3 million (W-TinyLFU) to
   3.1 million (FIFO) requests simulated per CPU-second on the OLTP trace. The
   machine was busy with other jobs during the run, so wall-clock speed was
   a third to a half of that; both are in the table below.

## Why this exists

Almost every system has a cache in front of something slow: a CDN in front of
a web server, Memcached in front of a database, the page cache in front of a
disk. The cache is always smaller than the data, so the eviction policy
matters. A policy that lowers the miss ratio from 20% to 18% removes a tenth
of the slow requests without buying any hardware.

LRU is what most people reach for. Research since the 1990s has produced
policies that beat it on real workloads, and two of the newest (SIEVE and
S3-FIFO) are also *simpler* than LRU. I wanted to understand them properly,
which for me means: write each one from its paper, prove the code is right,
and run them on the same real traces the papers use.

Papers and pages this project follows. I downloaded and read each of these
on 24 Dec 2026 unless it says otherwise:

- **ARC.** Megiddo and Modha, "ARC: A Self-Tuning, Low Overhead Replacement
  Cache", FAST 2003.
  https://www.usenix.org/legacy/events/fast03/tech/full_papers/megiddo/megiddo.pdf
- **SIEVE.** Zhang, Yang, Yue, Vigfusson and Rashmi, "SIEVE is Simpler than
  LRU: an Efficient Turn-Key Eviction Algorithm for Web Caches", NSDI 2024.
  https://www.usenix.org/system/files/nsdi24-zhang-yazhuo.pdf
- **S3-FIFO.** Yang, Zhang, Qiu, Yue and Rashmi, "FIFO queues are all you need
  for cache eviction", SOSP 2023. https://jasony.me/publication/sosp23-s3fifo.pdf
  (the ACM copy at dl.acm.org returned HTTP 403 to my download, so I read the
  author's copy).
- **W-TinyLFU.** Einziger, Friedman and Manes, "TinyLFU: A Highly Efficient
  Cache Admission Policy", ACM Transactions on Storage, 2017.
  https://arxiv.org/abs/1512.00727
- **2Q.** Johnson and Shasha, "2Q: A Low Overhead High Performance Buffer
  Management Replacement Algorithm", VLDB 1994.
  https://www.vldb.org/conf/1994/P439.PDF
- **LIRS.** Jiang and Zhang, "LIRS: An Efficient Low Inter-reference Recency
  Set Replacement Policy to Improve Buffer Cache Performance", SIGMETRICS
  2002. https://ranger.uta.edu/~sjiang/pubs/papers/jiang02_LIRS.pdf
  The text of this PDF would not extract (its fonts have no text mapping), so
  I rendered section 3.3, the algorithm description, to images and read
  those. I did not read the rest of the paper.
- **O(1) LFU.** Shah, Mitra and Matani, "An O(1) algorithm for implementing
  the LFU cache eviction scheme", 2010. https://arxiv.org/abs/2110.11602
- **libCacheSim**, the C simulator by the SIEVE and S3-FIFO authors, for the
  `oracleGeneral` trace format and two sample traces.
  https://github.com/1a1a11a/libCacheSim
- **The ARC traces**, mirrored at https://github.com/moka-rs/cache-trace, and
  Twitter's cache traces, https://github.com/twitter/cache-trace.

Sources I cite but could **not** open, so everything I say about them comes
from the papers above and from textbooks: Belady's 1966 paper on MIN and
Mattson, Gecsei, Slutz and Traiger's 1970 paper on stack algorithms (both in
the IBM Systems Journal; ieeexplore.ieee.org returned an empty page),
Corbato's 1968 report on CLOCK, Cormode and Muthukrishnan's Count-Min sketch
paper, and Bennett and Kruskal's 1975 paper on computing stack distances with
a tree.

## Quick start

```bash
git clone https://github.com/IamSaketKukatkar/cachesim
cd cachesim
python -m pip install -e .

# Compare every policy on a real trace sample that ships with the repo
cachesim run examples/oltp-first-200k.lis.gz --sizes 1000,5000

# The whole LRU miss-ratio curve from one pass, checked against direct simulation
cachesim mrc examples/oltp-first-200k.lis.gz --verify

# Check every policy against its slow reference on 1,000 generated traces
cachesim selfcheck

# Your own trace: one key per line, or a CSV with a key column and a size column
cachesim run requests.txt
cachesim run requests.csv --key-col url --size-col bytes --html report.html
```

Get the full traces used below (about 80 MB of downloads; they are not in the
repository). The ARC files are Zstandard-compressed, so this step needs the
`zstd` command or `pip install zstandard`; without either the script keeps
the `.zst` files and tells you what to run:

```bash
python scripts/fetch_traces.py --dest traces OLTP P3 P6 P8 P12 S1 DS1 twitter52 cloudphysics
```

As a library:

```python
from cachesim import Cache, ThreadSafeCache

cache = ThreadSafeCache(10_000, policy="s3fifo", ttl=300)  # entries, seconds
cache.put("user:42", profile)
profile = cache.get("user:42")  # None on a miss
profile = cache.get_or_load("user:42", lambda: db.load(42))  # load once on a miss
print(cache.stats())  # hits, misses, hit_ratio, evictions, expirations, size
```

## Real example: the OLTP trace from the ARC paper (24 Dec 2026)

OLTP is one hour of disk page requests from a database (914,145 requests for
186,880 distinct pages). It is the trace in Table IV of the ARC paper.

```bash
python scripts/fetch_traces.py --dest traces OLTP
cachesim run traces/OLTP.lis --sizes 1000,2000,5000,10000,15000
```

Real output (the byte miss ratio table is cut: every block in this trace is
512 bytes, so it shows the same percentages; the req/s column is wall-clock
on a machine that was busy with other jobs, see Performance below):

```
trace: traces/OLTP.lis  (arc)
requests: 914,145  distinct keys: 186,880  bytes requested: 468,042,240

miss ratio (lower is better; * = best policy that does not know the future)
policy        c=1,000  c=2,000  c=5,000  c=10,000  c=15,000    req/s
------------  -------  -------  -------  --------  --------  -------
FIFO          71.47%   62.56%   50.32%    42.71%    38.58%   682,444
LRU           67.17%   57.53%   46.35%    39.30%    35.37%   595,679
CLOCK         66.73%   56.97%   46.17%    39.02%    35.23%   530,721
LFU           86.17%   81.85%   72.00%    65.92%    58.64%   266,341
2Q            59.47%   53.49%   44.27%    37.42%    34.28%   368,739
ARC           61.05%   53.92%   44.75%    38.13%    34.60%   287,264
LIRS          65.18%   57.49%   47.20%    39.65%    36.01%   205,584
SIEVE         67.44%   58.81%   48.11%    39.53%    34.90%   499,631
S3-FIFO       59.16%*  52.99%*  44.12%*   37.36%*   33.96%*  325,860
W-TinyLFU     65.33%   58.96%   47.85%    40.50%    37.38%    73,547
OPT (Belady)  46.39%   39.60%   31.73%    26.98%    24.86%   170,309

c = cache size in objects. req/s = requests simulated per second on this machine.
```

How to read it:

- With 1,000 slots LRU misses 67.17% of requests, which is a 32.83% hit ratio,
  exactly the number in the ARC paper.
- S3-FIFO is the best real policy at every size on this trace, but not by
  much: 2Q and ARC are within two points of it everywhere.
- OPT shows how much room is left: 46.39% misses at 1,000 slots, against
  59.16% for the best real policy.
- In-cache LFU is terrible here (86% misses). A page that was hot once keeps
  its high count and never leaves. That is the classic argument against plain
  LFU.

`--html report.html` writes the same numbers as one self-contained page with
the miss-ratio curves drawn as inline SVG. A real one, from the Twitter trace
below, is in [`docs/results/twitter_cluster52.html`](docs/results/twitter_cluster52.html).

## Result 1: every policy agrees with a slow reference

For each policy there are two implementations:

- the fast one in `cachesim/policies/` (ordered dicts, a linked list, a heap),
- a slow one in `cachesim/reference.py` written straight from the paper's
  pseudo-code with plain Python lists, where finding or removing a key scans
  the whole list.

They share no data-structure code, so a bookkeeping bug in one shows up as a
different hit or miss. `cachesim selfcheck` generates traces in seven
patterns (uniform, Zipf, a loop slightly larger than the cache, scans mixed
with a hot set, sudden phase changes, repeated pairs, and a window that
bounces so evicted keys come back while still in ghost lists), at cache sizes
from 1 to 120, and compares the two request by request.

```bash
cachesim selfcheck --traces 10000 --seed 2026
```

Real output:

```
traces checked: 10,000 (uniform 1429, zipf 1429, loop 1429, scan 1429, phase 1428, pairs 1428, bounce 1428)
requests replayed per policy: 2,105,674
fast-vs-reference replays compared: 110,000 (11 policies per trace)
exhaustive-search checks of OPT: 2,000
OK: no differences in 146.8 s (seed 2026)
```

What else that run checks on the same traces:

- **Capacity is never exceeded**, and the key just requested is always in the
  cache afterwards.
- **No policy ever has fewer misses than Belady's MIN.**
- **MIN is really optimal**: on small traces it is compared with an
  exhaustive search that tries every possible eviction choice.
- **LRU inclusion**: the contents of an LRU cache of size c are always a
  subset of the cache of size c + 1.
- **Mattson's algorithm equals direct LRU simulation** at every cache size.

Does the checker actually catch bugs? Three tests break a policy on purpose
(flip ARC's tie-break, give new S3-FIFO keys a wrong starting count, make LRU
never hit) and require the check to fail. It does.

One honest caveat: the reference and the fast version are both *my* reading
of each paper. If I misread a paper, both would be wrong in the same way and
this test would not notice. That is what Result 2 is for.

## Result 2: reproducing the ARC paper

The ARC paper (FAST 2003) reports hit ratios for LRU, ARC and other policies
on 23 traces. The authors released the traces. I downloaded seven of them
and ran `scripts/reproduce_arc.py`, which replays each trace and prints the
paper's number next to mine.

First, the traces really are the same: the request counts and distinct-page
counts I read from the files equal the paper's Table III for all seven
(for example OLTP: 914,145 requests and 186,880 pages in both).

**Table IV of the paper: OLTP, hit ratio in percent.**

| Cache size | LRU paper | LRU mine | ARC paper | ARC mine | MIN paper | MIN mine | LIRS paper | LIRS mine | 2Q paper | 2Q mine | LFU paper | LFU mine |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1,000 | 32.83 | 32.83 | 38.93 | 38.95 | 53.61 | 53.61 | 34.80 | 34.80 | 40.48 | 40.53 | 27.98 | 13.83 |
| 2,000 | 42.47 | 42.47 | 46.08 | 46.08 | 60.40 | 60.40 | 42.51 | 42.51 | 46.53 | 46.51 | 35.21 | 18.15 |
| 5,000 | 53.65 | 53.65 | 55.25 | 55.25 | 68.27 | 68.27 | 47.14 | 52.80 | 55.70 | 55.73 | 44.76 | 28.00 |
| 10,000 | 60.70 | 60.70 | 61.87 | 61.87 | 73.02 | 73.02 | 60.35 | 60.35 | 62.58 | 62.58 | 52.15 | 34.08 |
| 15,000 | 64.63 | 64.63 | 65.40 | 65.40 | 75.13 | 75.14 | 63.99 | 63.99 | 65.82 | 65.72 | 56.22 | 41.36 |

**Tables V and VIII of the paper: LRU and ARC on six more traces.**

| Trace (paper table) | Requests | Cache size | LRU paper | LRU mine | ARC paper | ARC mine |
|---|---:|---:|---:|---:|---:|---:|
| P8 (V) | 42,243,785 | 1,024 | 0.35 | 0.35 | 1.22 | 1.22 |
| P8 (V) | 42,243,785 | 2,048 | 0.45 | 0.45 | 2.43 | 2.44 |
| P8 (V) | 42,243,785 | 4,096 | 0.73 | 0.73 | 5.28 | 5.28 |
| P8 (V) | 42,243,785 | 8,192 | 2.30 | 2.30 | 9.19 | 9.20 |
| P8 (V) | 42,243,785 | 16,384 | 7.37 | 7.37 | 16.48 | 16.48 |
| P8 (V) | 42,243,785 | 32,768 | 17.18 | 17.18 | 27.51 | 27.51 |
| P8 (V) | 42,243,785 | 65,536 | 36.10 | 36.10 | 43.42 | 43.42 |
| P8 (V) | 42,243,785 | 131,072 | 62.10 | 62.10 | 66.35 | 66.35 |
| P8 (V) | 42,243,785 | 262,144 | 89.26 | 89.26 | 89.28 | 89.28 |
| P8 (V) | 42,243,785 | 524,288 | 96.77 | 96.77 | 97.30 | 97.30 |
| P12 (V) | 13,208,930 | 1,024 | 4.09 | 4.08 | 4.16 | 4.16 |
| P12 (V) | 13,208,930 | 2,048 | 4.84 | 4.83 | 4.89 | 4.88 |
| P12 (V) | 13,208,930 | 4,096 | 5.61 | 5.61 | 5.76 | 5.76 |
| P12 (V) | 13,208,930 | 8,192 | 6.22 | 6.22 | 7.14 | 7.15 |
| P12 (V) | 13,208,930 | 16,384 | 7.09 | 7.09 | 10.12 | 10.11 |
| P12 (V) | 13,208,930 | 32,768 | 8.93 | 8.93 | 15.94 | 15.93 |
| P12 (V) | 13,208,930 | 65,536 | 14.43 | 14.43 | 26.09 | 26.09 |
| P12 (V) | 13,208,930 | 131,072 | 29.21 | 29.22 | 38.68 | 38.67 |
| P12 (V) | 13,208,930 | 262,144 | 49.11 | 49.11 | 53.47 | 53.47 |
| P12 (V) | 13,208,930 | 524,288 | 60.91 | 60.91 | 63.56 | 63.56 |
| P3 (VIII) | 3,912,296 | 32,768 | 3.57 | 3.57 | 17.12 | 17.11 |
| P6 (VIII) | 12,672,123 | 32,768 | 4.24 | 4.24 | 23.84 | 23.85 |
| S1 (VIII) | 3,995,316 | 524,288 | 23.71 | 23.71 | 33.43 | 33.43 |
| DS1 (VIII) | 43,704,979 | 2,097,152 | 11.65 | 11.65 | 22.52 | 22.53 |

Summary: of the 63 LRU, ARC and MIN numbers above, 48 are
identical to two decimals and the largest difference is 0.02
percentage points. The full output is in
[`docs/results/arc_reproduction.json`](docs/results/arc_reproduction.json).
LRU for all cache sizes of a trace comes from a single Mattson pass, so these
numbers are also a check of that code on up to 43 million requests.

**Where I differ, and why (as far as I know):**

- **ARC, tiny gaps (up to 0.02 points).** I do not know the cause. The
  paper's adaptation step is a real number and I use a float; with integer
  division the OLTP numbers move by up to 0.18 points and match worse, so
  that is not it. It may be a tie-breaking detail the pseudo-code does not
  pin down. The LRU and MIN columns have no such freedom, and a few of those
  also differ by 0.01, which looks like rounding.
- **LIRS at 5,000 pages: paper 47.14, mine 52.80.** At the four other sizes
  my LIRS matches the paper exactly (run with the paper's unbounded ghost
  stack). In the paper LIRS at 5,000 is lower than LRU (53.65) while at every
  other size it is close to LRU, so I suspect the printed number, but I
  cannot prove that. (With this project's default cap on ghost entries LIRS
  gets 34.82 instead of 34.80 at 1,000 pages; that is the LIRS row in the
  example output above.)
- **2Q: within 0.10 points, not equal.** Expected: the paper tuned 2Q's
  parameters separately for each cache size and does not list the values. I
  use the 2Q paper's fixed defaults (Kin 25%, Kout 50%).
- **LFU: not reproduced.** The paper reports 27.98% at 1,000 pages; my
  in-cache LFU gets 13.83%. In a one-off experiment (not in the repository) I
  also tried "perfect" LFU, which remembers the counts of evicted pages, and
  got 31.09%, which does not match either. The paper
  says it copied its LFU numbers from an earlier paper (reference [23], the
  LRFU paper), which I have not read, so I do not know which LFU variant that
  is. **I do not claim to reproduce the LFU column.**
- Columns I did not attempt because I have not implemented those policies:
  FBR, MQ, LRU-2 and LRFU.

## Result 3: the modern policies on a Twitter key-value trace

The SIEVE and S3-FIFO papers evaluate on thousands of web and key-value
traces (1,559 and 6,594), most of them hundreds of gigabytes. I did not
download those, so **I do not claim to reproduce their dataset-wide numbers**
(for example SIEVE's abstract says it has a lower miss ratio than nine other
algorithms on more than 45% of its traces). What I can do is run one of the
same kind of trace and see whether the direction of the claim holds.

Trace: `twitter_cluster52.csv` from the libCacheSim repository, the first
1,000,000 requests of cluster 52 from Twitter's public cache traces
(143,542 distinct keys, 204 MB of requested objects). Cache sizes are 0.1%,
1% and 10% of the distinct keys; the SIEVE paper uses 0.1% and 10% as its
small and large cache.

```bash
cachesim run traces/twitter_cluster52.csv --key-col object --size-col size --lru-curve \
    --html docs/results/twitter_cluster52.html
```

Miss ratio (lower is better; bold = best real policy in the column):

| Policy | 143 objects (0.1%) | 1,435 objects (1%) | 14,354 objects (10%) | Byte miss ratio at 10% |
|---|---:|---:|---:|---:|
| FIFO | 53.01% | 36.36% | 23.02% | 23.97% |
| LRU | 49.55% | 33.76% | 20.68% | 21.29% |
| CLOCK | 49.33% | 33.71% | 20.74% | 21.29% |
| LFU | 60.99% | 46.25% | 29.02% | 28.82% |
| 2Q | **47.58%** | **29.62%** | 19.22% | 19.65% |
| ARC | 48.51% | 33.12% | 19.97% | 20.44% |
| LIRS | 54.65% | 35.68% | 19.99% | 20.39% |
| SIEVE | 48.84% | 32.16% | 19.73% | 20.09% |
| S3-FIFO | 48.76% | 30.31% | **18.77%** | **19.07%** |
| W-TinyLFU | 53.91% | 33.75% | 19.29% | 19.68% |
| OPT (Belady) | 36.33% | 23.86% | 15.00% | 15.01% |

What this shows:

- At 1% and 10% of the keys, **S3-FIFO and SIEVE both beat LRU and ARC**,
  which is the direction both papers claim for key-value workloads. S3-FIFO
  is the best real policy at 10% and second to 2Q at 1%.
- At the smallest cache (143 objects) the picture is different: 2Q is best,
  ARC is slightly ahead of S3-FIFO and SIEVE, and all three beat LRU.
- **2Q, from 1994, wins two of the three columns.** One trace is not a
  benchmark; the papers' point is the average over thousands of traces.
- The other half of the SIEVE paper's story also shows up. Its section 7.2
  says SIEVE is not scan-resistant and can be worse than LRU on block
  traces. On OLTP above (a block trace) SIEVE is indeed slightly worse than
  LRU at four of five sizes.
- W-TinyLFU with its default 1% window is poor at the small sizes here
  (a 1-slot window at 143 objects). Its paper says a larger window helps on
  some traces; I did not tune it.

## Performance

`scripts/bench.py` loads a trace into memory and times each policy alone
(best of 5 runs), so this is the cost of the policy code and not of file
parsing. OLTP trace, 914,145 requests, cache of 1,000 objects, Python
3.12.16, Apple M5 (10 cores), macOS 26.6, one thread, 24 Dec 2026.

An honest note about the conditions: the machine was running other heavy
jobs at the same time (1-minute load average 35.3 on 10 cores) and was in
Low Power Mode. So the table has two columns. *Per CPU-second* divides by
the CPU time the benchmark process actually received; *wall-clock* divides
by elapsed time, which includes waiting for a core. On an idle machine the
two would be about equal.

| Policy | Requests per CPU-second | Requests per second (wall-clock, busy machine) | Miss ratio |
|---|---:|---:|---:|
| FIFO | 3,075,041 | 1,393,695 | 71.47% |
| LRU | 3,016,244 | 1,385,897 | 67.17% |
| CLOCK | 2,637,388 | 1,212,355 | 66.73% |
| LFU | 1,339,577 | 588,028 | 86.17% |
| 2Q | 1,669,988 | 821,147 | 59.47% |
| ARC | 1,254,228 | 618,571 | 61.05% |
| LIRS | 864,431 | 406,604 | 65.18% |
| SIEVE | 2,260,436 | 988,612 | 67.44% |
| S3-FIFO | 1,408,173 | 509,617 | 59.16% |
| W-TinyLFU | 269,268 | 99,669 | 65.33% |
| OPT (Belady) | 1,005,180 | 315,999 | 46.39% |
| Mattson pass (every LRU size at once) | 193,743 | 62,915 | |
| Parsing the `.lis` file into keys | | 564,050 | |

- A hit in FIFO or LRU is one dict operation, which is why they are fastest.
  W-TinyLFU is slowest because every request updates a Count-Min sketch: six
  hash computations in Python.
- Mattson's pass is slower than a single LRU simulation because each request
  does three walks of a Fenwick tree. It pays off only when you want many
  cache sizes (roughly 15 or more at these speeds) or the whole curve.
- For scale: libCacheSim, written in C, says in its README that it replays
  more than 20 million requests per second. This project is roughly 7 to 75
  times slower. It is for learning and checking, not for billion-request
  traces.
- Earlier the same day, before the other jobs started, `cachesim run` on the
  same trace printed 4.4 million req/s for LRU, 2.0 million for ARC and
  0.43 million for W-TinyLFU (wall-clock). I did not save that output, so
  treat the table as the record and this line as a hint of what an idle
  machine does.

Raw numbers: [`docs/results/bench_oltp.json`](docs/results/bench_oltp.json).

## Which policy should I use?

Drawn only from the numbers in this README (two traces in detail, seven for
LRU against ARC). Treat it as a starting point and then run your own trace:
that is what the tool is for.

| Your situation | Pick | Why, from the numbers above |
|---|---|---|
| Web or key-value cache, want something simple | **SIEVE** | Beat LRU at every size on the Twitter trace; a hit only sets a bit, so it is also the cheapest of the good policies (2.3 million requests per CPU-second here against 1.3 million for ARC). |
| Key-value cache, want the lowest miss ratio | **S3-FIFO** (or 2Q) | Best or near-best real policy on Twitter at 1% and 10%, and also best or near-best on OLTP. |
| Disk blocks or database pages, with scans | **ARC**, 2Q or S3-FIFO | On the ARC traces ARC beats LRU by a wide margin at small sizes (P8 at 4,096 pages: 5.28% hits against 0.73%). SIEVE fell slightly behind LRU on OLTP. |
| You do not know the workload | **ARC or S3-FIFO** | Neither was ever far from the best in any column here, and neither needs tuning. |
| You need the simplest thing that is not terrible | **LRU** or **CLOCK** | Never the best here, never a disaster. CLOCK was within about half a point of LRU on both traces. |
| Avoid | **in-cache LFU**, plain **FIFO** | LFU was the worst real policy in almost every column (86% misses on OLTP at 1,000 pages where LRU had 67%). FIFO was a few points behind LRU everywhere. |

What these numbers cannot tell you: anything about multi-threaded speed
(where SIEVE and S3-FIFO are designed to win), about caches measured in bytes
with objects of very different sizes, or about workloads unlike these two.

## How it works

1. **Read the trace in batches.** `trace.py` yields lists of up to 65,536
   keys (and sizes, if the format has them). Lines are read with a length
   cap, gzip is detected by its magic bytes, and bad lines are counted and
   skipped.
2. **First pass, only if needed.** Counting distinct keys (when sizes are
   given as fractions), building the "next use" array for OPT, or running
   Mattson for `--lru-curve`.
3. **Build one cache per (policy, size).** Each is a small object with an
   `access(key)` method that returns hit or miss.
4. **Replay.** Each batch goes through every cache in a tight loop that
   counts misses and missed bytes. The loop is timed per batch, which gives
   the requests-per-second column.
5. **Report.** Table, JSON, CSV or HTML.

For how each policy works, see [`docs/WALKTHROUGH.md`](docs/WALKTHROUGH.md).

## Design decisions and trade-offs

- **Policies track keys only.** Values, TTLs and locks live in `Cache`. The
  simulator and the real cache therefore run the *same* policy code, so what
  is tested in simulation is what you get in the library.
- **Ordered dicts instead of hand-written linked lists** for every queue
  except SIEVE's (which needs a hand that stays in the middle). They are
  implemented in C, give O(1) delete from the middle, and keep the policies
  short enough to compare with the pseudo-code line by line.
- **Batches, not one request at a time.** Memory is bounded by one batch plus
  the caches, and timing a whole batch keeps the clock out of the hot loop.
- **OPT is the exception to bounded memory.** It needs to know the future:
  8 bytes per request (350 MB for the 43-million-request DS1 trace).
- **Deterministic results.** Python randomises string hashes per process, so
  the Count-Min sketch uses its own hash. Same trace, same numbers, every run.
- **LIRS caps its ghost entries** at twice the cache size by default. The
  paper's stack can grow without limit, which is not acceptable in a real
  cache. The paper's behaviour is available with `ghost_factor=None` and is
  what the reproduction uses.
- **One lock in `ThreadSafeCache`.** Simple and obviously correct, and it
  throws away the scalability advantage of SIEVE and S3-FIFO. See
  limitations.
- **No dependencies.** gzip comes from the standard library. Zstandard does
  not exist in Python 3.11 to 3.13, so `.zst` files are refused with a
  message telling you to run `zstd -d`; `scripts/fetch_traces.py`
  decompresses what it downloads using the `zstd` command or the optional
  `zstandard` module if you have one.

## Trace data: where it comes from

| Trace | Source | Licence | Download size | Used |
|---|---|---|---|---|
| OLTP, P3, P6, P8, P12, S1, DS1 | Released by the ARC paper's authors; fetched from the mirror at github.com/moka-rs/cache-trace (`arc/*.lis.zst`) | "released under the condition that the ARC paper must be cited" (the mirror's README); the mirror repository itself has no licence file | 2.4, 1.5, 2.6, 15.0, 3.3, 7.3, 6.7 MB | whole traces |
| twitter_cluster52.csv | github.com/1a1a11a/libCacheSim, `data/` (Apache-2.0 repository); the data is from github.com/twitter/cache-trace | CC-BY 4.0 (Twitter's README) | 37.7 MB | whole file: 1,000,000 requests |
| cloudPhysicsIO.oracleGeneral.bin | github.com/1a1a11a/libCacheSim, `data/` | Apache-2.0 repository; the README does not state a separate data licence | 2.7 MB | 113,872 requests, for testing the binary reader |

In the repository: `examples/oltp-first-200k.lis.gz` (first 200,000 OLTP
requests, 458 KB) and three slices under `tests/fixtures/` (first 20,000 OLTP
requests, first 5,000 Twitter requests, first 5,000 CloudPhysics records).
Nothing larger is committed. `scripts/fetch_traces.py` downloads the rest
over https from an allowlisted host and checks each file's SHA-256.

Sources I looked at and did not use: the full Twitter traces and the
SIEVE/S3-FIFO datasets are tens to hundreds of gigabytes in Zstandard;
the MSR Cambridge traces on SNIA need a login.

`cachesim synth` writes a synthetic Zipf trace for trying the tool. Its first
line says it is synthetic, and no number in this README comes from it.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success |
| 1 | A check failed: `selfcheck` found a difference, or `mrc --verify` found Mattson and direct LRU disagreeing |
| 2 | Bad usage or bad input: unknown flag or policy, a size of 0, a missing or unreadable file, an empty trace, a malformed line with `--strict` |
| 130 | Interrupted with Ctrl-C |

Errors are one plain line on stderr, for example
`cachesim: error: --sizes must be whole numbers >= 1 separated by commas, got '0'`.

## Limitations

- **Cache size is a number of objects, not bytes.** Object sizes are read and
  used for the byte miss ratio, but no policy uses size to decide what to
  admit or evict. Real CDN and key-value caches have byte budgets and
  size-aware policies (GDSF, AdaptSize, LHD); none of those are here.
- **Single-threaded simulation.** One trace is replayed on one core. The
  scalability claims of the SIEVE and S3-FIFO papers (no lock on a hit) are
  not measured, and `ThreadSafeCache` uses one global lock, so it cannot show
  that advantage.
- **Python speed.** 0.3 to 3 million requests per CPU-second. libCacheSim is
  roughly 7 to 75 times faster. Replaying the 43-million-request DS1 trace through
  one ARC cache plus the Mattson pass took about 9 minutes (on the busy
  machine).
- **Mattson's pass is exact, not sampled.** Tools for very large traces use
  sampling (SHARDS, or libCacheSim's `mrcProfiler`) to get an approximate
  curve much faster. Not implemented.
- **Some policy details are my reading of the paper**: S3-FIFO's `evict`
  frees exactly one slot per miss, CLOCK is the queue form, W-TinyLFU uses
  one byte per counter instead of 4 bits and a fixed 1% window (Caffeine, the
  cache W-TinyLFU comes from, adapts the window size at run time; that is not
  implemented). The LFU has no ageing.
- **TTL in the real cache is lazy.** Expired entries are removed when looked
  up or when you call `purge_expired()`; there is no background thread. The
  simulator ignores TTLs.
- **Only the ARC paper is reproduced.** For SIEVE, S3-FIFO, W-TinyLFU, 2Q and
  LIRS I checked the direction of the papers' claims on one or two traces,
  not their published numbers.
- **Not implemented:** LRU-K, MQ, LRFU, FBR, CAR, CLOCK-Pro, LeCaR, Hyperbolic,
  and reading Zstandard directly.
- **CSV header detection is simple.** A header is recognised when columns are
  chosen by name, or when a size column is given and the first row's size is
  not a number. Otherwise the first row is treated as data.

## Project layout

```
cachesim/
  policies/
    base.py        the Policy interface
    classic.py     FIFO, LRU, CLOCK, LFU
    twoq.py        2Q
    arc.py         ARC
    lirs.py        LIRS
    sieve.py       SIEVE
    s3fifo.py      S3-FIFO
    sketch.py      Count-Min sketch + doorkeeper
    tinylfu.py     W-TinyLFU
    belady.py      Belady's MIN (offline optimum)
  cache.py         Cache and ThreadSafeCache (values, TTL, lock)
  trace.py         streaming readers: plain, csv, arc (.lis), oracleGeneral
  simulate.py      replay a trace against policies x sizes
  mrc.py           Mattson's stack algorithm (one-pass LRU curve)
  reference.py     slow list-based reference implementations
  selfcheck.py     differential testing and property checks
  synth.py         generated request patterns (test input only)
  report.py        table, JSON, CSV, HTML with inline SVG
  cli.py           the cachesim command
scripts/
  fetch_traces.py  download the public traces (https, allowlist, SHA-256)
  reproduce_arc.py re-run the ARC paper's tables
  bench.py         requests per second per policy
docs/
  WALKTHROUGH.md   every file explained, plus interview questions
  results/         real output from the runs quoted in this README
examples/          a 200,000-request slice of the real OLTP trace
tests/             335 tests; fixtures are slices of real traces
```

## Running the tests

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/pytest -q
```

335 tests, no network; 16 seconds when the machine was quiet, over a minute
when it was busy. They cover every
policy by hand-worked examples, the differential check on generated traces
and on slices of three real traces, deliberate bugs that the checker must
catch, every trace format with CRLF line endings, a BOM, emoji keys, lines
longer than the limit, truncated gzip, Zstandard, missing files and
permission errors, the real cache with TTLs and eight threads, HTML escaping
with a hostile file name, and every invalid command-line value. The CI
workflow is set up to run them on Linux, macOS and Windows with Python 3.11,
3.12 and 3.13, followed by `cachesim selfcheck --traces 2000`. I ran them
locally on macOS with Python 3.11, 3.12 and 3.13; the repository has not been
pushed yet, so the Windows and Linux jobs have not run.

## Licence

MIT. See [LICENSE](LICENSE). The trace slices under `examples/` and
`tests/fixtures/` keep the terms of their sources, listed above.
