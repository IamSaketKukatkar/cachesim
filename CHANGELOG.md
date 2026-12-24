# Changelog

## 0.1.0 - 2026-12-24

First release.

- Eleven eviction policies behind one interface, each written from its paper:
  FIFO, LRU, CLOCK, LFU (O(1)), 2Q, ARC, LIRS, SIEVE, S3-FIFO, W-TinyLFU
  (with a Count-Min sketch and doorkeeper), and Belady's MIN as the offline
  bound.
- `Cache` and `ThreadSafeCache`: a real in-process cache on top of any online
  policy, with optional TTL, counters and an eviction callback.
- Streaming trace readers: plain keys, CSV with chosen columns, the ARC
  paper's `.lis` format, and libCacheSim's `oracleGeneral` binary format.
  gzip is handled; Zstandard is refused with a clear message.
- Simulator with miss ratio, byte miss ratio and requests per second for
  every policy at several cache sizes.
- Mattson's stack algorithm: the whole LRU miss-ratio curve from one pass,
  with `mrc --verify` to compare against direct simulation.
- Output as a terminal table, JSON, CSV, or a self-contained HTML report with
  inline SVG charts and a strict Content-Security-Policy.
- `selfcheck`: differential testing of every policy against a slow reference
  implementation on generated random and adversarial traces.
- Scripts to download the public traces, reproduce the ARC paper's tables,
  and benchmark simulation speed.
