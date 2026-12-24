# Walkthrough

How cachesim works, file by file, in plain English. At the end: likely
interview questions with honest answers.

## The big picture

```
trace file --> trace.py --> simulate.py --> policies/*.py --> report.py
               batches of    one batch at    "was this key      table, JSON,
               (keys,sizes)  a time, to      in the cache?"     CSV, HTML
                             every cache
                                 |
                                 +--> mrc.py (Mattson: all LRU sizes in one pass)

cache.py      a real get/put cache built on the same policies
reference.py  slow list-based copies of every policy
selfcheck.py  replays generated traces through fast and slow, compares
synth.py      generated request patterns (test input only)
cli.py        the `cachesim` command
```

A **policy** answers one question per request: hit or miss? On a miss it
admits the key and, if the cache is full, picks a victim. Everything else in
the project either feeds requests to policies or checks that they are right.

## 1. `policies/base.py`: the one interface

`Policy` has five things: `access(key) -> bool` (True = hit; on a miss the key
is admitted), `remove(key)`, `keys()`, `len()`, and `key in policy`. It also
has an `on_evict` callback, which the real cache uses to drop the value when
the policy drops the key.

Policies store **keys only**. That is what lets one class serve both the
simulator (which has no values) and `Cache` (which keeps values in its own
dict).

The constructor rejects a capacity that is not a whole number >= 1 (and
rejects `True`, which Python would otherwise accept as 1).

## 2. `policies/classic.py`: FIFO, LRU, CLOCK, LFU

All four use `collections.OrderedDict`, which is a hash map plus a doubly
linked list, so "is it there", "move to the end" and "pop the oldest" are all
O(1).

* **FIFO**: a hit does nothing. A miss on a full cache pops the oldest insert.
* **LRU**: a hit calls `move_to_end`. A miss pops the front. That is the whole
  algorithm.
* **CLOCK**: each key has a reference bit, set on a hit. To evict, pop the
  front: if its bit is set, clear it and put the key back at the end (its
  "second chance"); if not, that is the victim. A ring of frames with a moving
  hand is the textbook picture; the queue form is the same algorithm (the
  SIEVE paper says so in a footnote), and the slow reference in
  `reference.py` *is* written as a ring, so the two forms are tested against
  each other.
* **LFU** (Shah, Mitra, Matani): `_freq[key]` is the hit count and
  `_buckets[count]` is an ordered dict of the keys with that count. `_min`
  remembers the smallest count that has keys. A hit moves a key from bucket f
  to bucket f+1. An eviction pops the oldest key from bucket `_min`. A new key
  always has count 1, so `_min` becomes 1. No heap, no scan.

## 3. `policies/twoq.py`: 2Q

Three lists: `A1in` (FIFO of new keys), `A1out` (ghost list: keys only, no
data) and `Am` (LRU of proven keys).

* `access`: in `Am` -> move to the young end. In `A1in` -> do nothing (a quick
  repeat does not prove long-term popularity). In `A1out` -> the key came back
  after being evicted, so admit it to `Am`. Otherwise -> `A1in`.
* `_reclaim` is the paper's `reclaimfor`: if `A1in` is over its share (25%),
  evict its oldest key and remember it in `A1out` (which holds 50% of the
  cache size in keys); otherwise evict the LRU key of `Am`.

## 4. `policies/arc.py`: ARC

Four lists: `T1` (seen once recently), `T2` (seen at least twice), and their
ghost lists `B1`, `B2`. One number, `p`, is the target size of `T1`.

`access` follows the four cases of Figure 4 in the paper:

1. Hit in `T1` or `T2`: move the key to the young end of `T2`.
2. Miss, but the key is in ghost list `B1`: "we evicted from T1 too early", so
   raise `p` (by 1, or by |B2|/|B1| if that is bigger), free a slot with
   `_replace`, and put the key in `T2`.
3. Miss, key in `B2`: the mirror image; lower `p`.
4. Miss, key in no list: trim the ghost lists so the total history stays
   within 2 x capacity, free a slot if full, put the key in `T1`.

`_replace` moves one key from `T1` to `B1` if `T1` is larger than `p`,
otherwise from `T2` to `B2`. That is the only place `p` has an effect.

`p` is a float, as in the paper. I tried integer division instead: it changes
the OLTP numbers in the second decimal and makes them match the paper worse,
so float it is.

## 5. `policies/lirs.py`: LIRS

LIRS ranks a key by its *inter-reference recency*: how many other distinct
keys were requested between its last two requests. Keys with a small gap are
**LIR** (about 99% of the cache, never evicted directly). The rest are **HIR**;
the resident ones sit in a small FIFO `Q` (1%) and are the eviction victims.

The trick is the stack `S` (an ordered dict, oldest at the front). It holds
all LIR keys plus any HIR key (resident or ghost) that is more recent than
the oldest LIR key. So "is this HIR key in `S`?" is the same question as "is
its gap smaller than the oldest LIR key's recency?". If yes, the two swap:
the HIR key becomes LIR and the bottom LIR key is demoted to the end of `Q`.

* `_prune` removes HIR entries from the bottom of `S` until a LIR key is at
  the bottom again.
* `_demote_bottom` does the swap's second half.
* `_evict` pops the front of `Q`; if the key is still in `S` it stays there as
  a ghost.

One difference from the paper: ghosts in `S` are capped at 2 x capacity by
default (`ghost_factor`), because the paper's unbounded stack is a memory
leak in a long-running cache. With `ghost_factor=None` the code reproduces
the paper's own OLTP number at 1,000 pages (34.80%); with the cap it gives
34.82%.

## 6. `policies/sieve.py`: SIEVE

A doubly linked list (each node is a small Python list
`[prev, next, key, visited]`), a dict from key to node, and a `hand`.

* Hit: set `visited`. Nothing moves, which is why SIEVE needs no lock on hits
  in a real server.
* Miss on a full cache: start at the hand (or the tail). While the node is
  visited, clear the bit and step towards the head. Evict the first unvisited
  node. Leave the hand at its newer neighbour.
* New keys go in at the head.

The difference from CLOCK: survivors stay where they are instead of moving
to the head, so old survivors and brand-new keys do not mix.

## 7. `policies/s3fifo.py`: S3-FIFO

Three FIFO queues: small `S` (10%), main `M` (90%), ghost `G`. Each key has a
counter 0..3 that a hit increments.

* New key: goes to `S`, unless it is in `G`, in which case it goes to `M`.
* `_evict_s`: take the oldest key of `S`. Counter > 1 -> move it to `M`.
  Otherwise evict it and remember it in `G`.
* `_evict_m`: take the oldest key of `M`. Counter > 0 -> put it back with
  counter - 1. Otherwise evict it.

Most keys in real traces are requested once ("one-hit wonders"). `S` throws
them out after a short stay without letting them push anything out of `M`.

## 8. `policies/sketch.py` and `policies/tinylfu.py`: W-TinyLFU

`FrequencySketch` is a Count-Min sketch: 4 rows of small counters. A key
picks one counter per row with 4 different hash functions; `increment` adds 1
to each, `estimate` returns the smallest. Other keys can only make a counter
too big, never too small, so the minimum is the best guess.

* **Doorkeeper**: a Bloom filter in front. A key's first request only sets
  doorkeeper bits. This keeps one-hit wonders out of the counters.
* **Reset**: after `10 x capacity` increments every counter is halved (one
  `bytes.translate` call with a 256-entry table) and the doorkeeper is
  cleared. Old popularity fades.
* **`stable_hash`**: integers are used as they are, everything else goes
  through CRC-32/Adler-32. Python's own `hash()` for strings changes on every
  run, which would make results unrepeatable; a test runs the policy under
  three different `PYTHONHASHSEED` values and expects one answer.

`WTinyLFU` has a 1% LRU *window* and a 99% *main* area split into probation
(20%) and protected (80%). A new key enters the window. When the window
overflows, its oldest key (the candidate) is compared with the oldest
probation key (the victim) using the sketch: the one with the higher
estimated frequency stays.

## 9. `policies/belady.py`: the offline optimum

`compute_next_use(keys)` makes one pass and returns, for request i, the index
of the next request for the same key (or a unique number past the end if
there is none). It needs 8 bytes per request.

`Belady.access` keeps a max-heap of `(next use, key)`. To evict, it pops the
entry with the largest next use. Entries are not removed when a key is
requested again; a popped entry is ignored if it no longer matches the key's
current next use, and the heap is rebuilt when it grows past 4 x capacity.

## 10. `mrc.py`: Mattson's stack algorithm

LRU has the *inclusion property*: a cache of size c+1 always holds everything
a cache of size c holds. So a request is a hit in every LRU cache whose size
is at least the request's **stack distance**: the number of distinct keys
requested since the last request for the same key, counting itself.

`StackDistanceCounter.feed`:

* `_last[key]` is the "time" of the key's last request.
* A Fenwick tree (binary indexed tree) has a 1 at every time that is some
  key's last request. "How many distinct keys since time t" is then a prefix
  sum: O(log n).
* For each request: look up the previous time, compute the distance, add 1 to
  `histogram[distance]`, clear the old time in the tree, set the new one.
* When the time counter reaches the end of the tree, `_compact` renumbers the
  live times as 1..u, so memory follows the number of distinct keys, not the
  trace length.

`misses_at(sizes)` sums the histogram: misses at size c = requests minus the
requests with distance <= c.

## 11. `trace.py`: reading traces

`TraceReader.batches()` yields `(keys, sizes)` lists of up to 65,536
requests. Four formats: `plain`, `csv`, `arc` (`.lis`), `oracle`
(libCacheSim's 24-byte binary records, unpacked with `struct.iter_unpack`).

* `_open_binary` checks for a folder first (Windows raises "permission
  denied" for that), turns missing-file and permission errors into one-line
  `InputError`s, peeks at the first bytes, and wraps gzip files. A Zstandard
  file gets an error that tells you the `zstd -d` command.
* `_lines` reads with `readline(limit)`, so a line of any length cannot use
  more than 64 KB; an over-long line is thrown away in pieces and counted as
  malformed.
* `_parse_key` turns canonical decimal numbers into ints (so `7` is an int
  but `007` stays a string).
* Malformed lines are counted and the first five are remembered for the
  report; `strict=True` raises instead.

## 12. `simulate.py`: the simulator

`simulate(reader, policies, capacities or fractions)`:

1. If needed, a first pass over the trace: count distinct keys (for sizes
   given as fractions), build `next_use` (for `opt`), or run Mattson (for
   `--lru-curve`).
2. Create one policy object per (policy, cache size).
3. For each batch from the reader, call `_replay(policy, keys, sizes)` for
   every cell and time it with `perf_counter`. `_replay` is the hot loop:
   `for key in keys: if not access(key): misses += 1`.

Timing whole batches (not single requests) keeps the clock's own cost out of
the measured speed.

## 13. `cache.py`: the real cache

`Cache` keeps `_data` (key -> value) and `_expires` (key -> deadline) next to
a policy. `put` calls `policy.access(key)`; if that evicts some other key,
the policy calls `_policy_evicted`, which removes the value. `get` checks the
deadline first; an expired entry is removed (`policy.remove`) and counts as a
miss. `ThreadSafeCache` wraps every public method in one `RLock`.

## 14. `reference.py` and `selfcheck.py`: checking the work

`reference.py` has a second implementation of every policy using plain lists
(`key in list`, `list.remove`, `list.pop(0)`), written directly from the
pseudo-code. It also has `optimal_misses_exhaustive`, which tries *every*
possible eviction choice with memoised recursion.

`selfcheck.run_selfcheck` generates traces in seven patterns (uniform, Zipf,
loop, scan with a hot set, phase change, repeated pairs, ghost bounce) at
cache sizes 1 to 120, and for each one:

* replays every policy through fast and slow and compares hit/miss per
  request, plus the final cache contents;
* checks capacity is never exceeded and the requested key is resident;
* checks no policy has fewer misses than `opt`;
* every 4th trace: Mattson equals direct LRU at every size, and LRU
  inclusion;
* every 5th trace: `opt` equals the exhaustive optimum on a tiny trace.

Three tests break a policy on purpose and expect the checker to notice.

## 15. `report.py` and `cli.py`

`report.py` renders the result as an aligned text table, JSON, CSV or HTML.
The HTML has no scripts and no external files. Its charts are inline SVG
styled only by CSS classes, so the Content-Security-Policy can be
`default-src 'none'` plus the SHA-256 hash of the one `<style>` block. Every
string that comes from the input goes through `html.escape`.

`cli.py` has five commands (`run`, `mrc`, `selfcheck`, `policies`, `synth`).
Every number flag is validated; expected failures print one line to stderr
and return exit code 2. Files are written to a temp file and renamed, so a
crash never leaves half a report; `-` means stdout.

## Five likely interview questions

**1. Why is LRU's `get` O(1), and what does it cost in a real server?**

A hash map finds the node, and a doubly linked list lets you unlink it and
put it at the head in constant time. The cost is that every *hit* writes to
shared state (the list), so in a multi-threaded server every hit needs a
lock. That is the motivation for CLOCK, SIEVE and S3-FIFO: a hit only sets a
bit or bumps a small counter. In this project `ThreadSafeCache` uses one lock
for everything, so it does not show that benefit; I measure miss ratio and
single-thread speed only.

**2. How do you know your ARC is correct?**

Three ways. It matches a list-based reference written separately from the
paper's Figure 4 on every generated trace, request by request. Belady's MIN,
which is itself checked against exhaustive search, is never beaten. And on
the paper's own traces it gives the paper's own numbers: on OLTP, 4 of the 5
ARC hit ratios match to two decimals and the fifth is 38.95 against 38.93.
I do not know the cause of that 0.02 gap.

**3. What is a ghost list and why do ARC, 2Q, LIRS and S3-FIFO all have one?**

A list of keys that were recently evicted, without their data. A request for
a ghost tells you that an eviction was a mistake, and it costs only a key's
worth of memory. ARC uses ghost hits to tune itself, 2Q and S3-FIFO use them
to decide a key deserves the main queue. SIEVE has none, and its paper says
that is why it does badly on block traces with scans, which my numbers on the
ARC traces agree with.

**4. Why does Mattson's algorithm only work for LRU?**

It needs the inclusion property: the content of a size-c cache must be a
subset of a size-(c+1) cache at all times. Then one number per request (the
stack distance) decides hit or miss for every size. LRU and OPT are stack
algorithms. FIFO and CLOCK are not (FIFO can even get worse with more
memory: Belady's anomaly), and ARC/S3-FIFO are not, so for those I simulate
each size separately.

**5. What would you change to make this production quality for a real
service?**

Three things. Size-aware eviction: capacity here is a count of objects, while
a real cache has a byte budget. Concurrency: per-shard locks, or lock-free
hits for the FIFO-family policies. And speed: this is pure Python at roughly
0.4 to 5 million requests per second per policy; libCacheSim, in C, reports
about 20 million. The Python version is for understanding and for checking
correctness, not for replaying billion-request traces.
