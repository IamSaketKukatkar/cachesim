"""Streaming trace readers.

A trace is a sequence of requests. Each request has a key and, if the format
carries one, an object size in bytes. Four formats are understood:

``plain``   one key per line. Blank lines and ``#`` comments are skipped.
``csv``     delimited text; you choose the key column and (optionally) the
            size column, by 1-based number or by header name.
``arc``     the ``.lis`` format of the ARC paper's traces: four numbers per
            line, ``start_block  block_count  ignored  request_number``. A
            line expands to ``block_count`` requests for consecutive
            512-byte blocks.
``oracle``  libCacheSim's ``oracleGeneral`` binary format: 24-byte
            little-endian records ``<IQIq`` = (timestamp, object id, object
            size, next access time).

Every reader is a generator of batches, so memory stays bounded no matter how
long the file is. Lines are read with a length cap. gzip files are detected
by their magic bytes and decompressed with the standard library. Zstandard
(``.zst``) is *not* supported, because Python 3.11-3.13 have no zstd module:
the reader says so and tells you to run ``zstd -d`` first.
"""

from __future__ import annotations

import csv
import gzip
import io
import os
import struct
import zlib
from collections.abc import Hashable, Iterator
from dataclasses import dataclass, field
from itertools import islice

from cachesim.errors import InputError, UsageError

FORMATS = ("plain", "csv", "arc", "oracle")
BLOCK_BYTES = 512
#: longest line that is accepted; longer lines are counted as malformed
MAX_LINE_BYTES = 64 * 1024
#: a .lis line may not expand to more than this many block requests
MAX_BLOCK_RUN = 1 << 20
_ORACLE_RECORD = struct.Struct("<IQIq")
_GZIP_MAGIC = b"\x1f\x8b"
_ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
_UTF8_BOM = b"\xef\xbb\xbf"

Batch = tuple[list, list | None]


@dataclass
class TraceStats:
    """What a reader saw. Filled in while the trace is being read."""

    requests: int = 0
    records: int = 0  # lines (text formats) or records (binary) that were read
    malformed: int = 0
    examples: list[str] = field(default_factory=list)  # first few problems, for the user

    def note(self, where: str, why: str) -> None:
        self.malformed += 1
        if len(self.examples) < 5:
            self.examples.append(f"{where}: {why}")


def detect_format(path: str) -> str:
    """Guess the format from the file name (``.gz`` is ignored)."""
    name = os.path.basename(path).lower()
    if name.endswith(".gz"):
        name = name[:-3]
    if name.endswith(".lis"):
        return "arc"
    if name.endswith((".csv", ".tsv")):
        return "csv"
    if "oraclegeneral" in name or name.endswith(".bin"):
        return "oracle"
    return "plain"


class _OwnedGzip(gzip.GzipFile):
    """A GzipFile that also closes the file it reads from (the stdlib one does not)."""

    def __init__(self, raw: io.BufferedReader) -> None:
        super().__init__(fileobj=raw, mode="rb")
        self._raw = raw

    def close(self) -> None:
        try:
            super().close()
        finally:
            self._raw.close()


def _open_binary(path: str) -> io.BufferedIOBase:
    """Open a trace file for reading bytes, transparently un-gzipping it."""
    if path == "":
        raise InputError("trace path is empty")
    if os.path.isdir(path):  # Windows raises PermissionError for this, so check first
        raise InputError(f"{path}: is a folder, not a trace file")
    try:
        raw = open(path, "rb")  # noqa: SIM115 - returned to the caller, closed there
    except FileNotFoundError:
        raise InputError(f"{path}: no such file") from None
    except PermissionError:
        raise InputError(f"{path}: permission denied") from None
    except OSError as exc:
        raise InputError(f"{path}: cannot open ({exc.strerror or exc})") from None
    buffered = io.BufferedReader(raw)
    magic = buffered.peek(4)[:4]
    if magic.startswith(_ZSTD_MAGIC):
        buffered.close()
        raise InputError(
            f"{path}: Zstandard-compressed; not supported (stdlib only). "
            f"Decompress it first: zstd -d {os.path.basename(path)}"
        )
    if magic.startswith(_GZIP_MAGIC):
        return io.BufferedReader(_OwnedGzip(buffered))
    return buffered


def _parse_key(token: bytes) -> Hashable:
    """Canonical decimal numbers become ints (small, and hash the same on every run)."""
    if token.isdigit() and len(token) <= 20 and (token[:1] != b"0" or len(token) == 1):
        return int(token)
    return token.decode("utf-8", "replace")


def _column(spec: str | int | None, what: str) -> str | int | None:
    """Validate a column given as a 1-based number or a header name."""
    if spec is None:
        return None
    if isinstance(spec, int) or spec.strip().lstrip("+-").isdigit():
        number = int(spec)
        if number < 1:
            raise UsageError(f"{what} column numbers start at 1, got {spec}")
        return number - 1
    if not spec.strip():
        raise UsageError(f"{what} column name is empty")
    return spec.strip()


class TraceReader:
    """Reads one trace file. Iterate over it, or over ``batches()``.

    A reader can be iterated more than once; every pass re-opens the file and
    resets ``stats``. ``limit`` stops after that many requests.
    """

    def __init__(
        self,
        path: str,
        fmt: str = "auto",
        *,
        key_col: str | int | None = None,
        size_col: str | int | None = None,
        delimiter: str = ",",
        limit: int | None = None,
        strict: bool = False,
    ) -> None:
        path = os.fspath(path)
        if fmt == "auto":
            fmt = detect_format(path)
        if fmt not in FORMATS:
            raise UsageError(
                f"unknown trace format {fmt!r}; choose from: auto, {', '.join(FORMATS)}"
            )
        if limit is not None and limit < 1:
            raise UsageError(f"limit must be >= 1, got {limit}")
        if delimiter == "\\t":
            delimiter = "\t"
        if len(delimiter) != 1:
            raise UsageError("delimiter must be a single character")
        self.path = path
        self.format = fmt
        self.limit = limit
        self.strict = strict
        self._delimiter = delimiter
        self._key_col = _column(key_col, "key") if fmt == "csv" else None
        self._size_col = _column(size_col, "size") if fmt == "csv" else None
        if fmt == "csv" and self._key_col is None:
            self._key_col = 0
        self.has_sizes = fmt in ("arc", "oracle") or self._size_col is not None
        self.stats = TraceStats()

    # -- public iteration -------------------------------------------------

    def batches(self, batch_size: int = 65536) -> Iterator[Batch]:
        """Yield ``(keys, sizes)`` lists; ``sizes`` is None when the trace has none."""
        if batch_size < 1:
            raise UsageError("batch size must be >= 1")
        self.stats = TraceStats()
        source = {
            "plain": self._plain,
            "csv": self._csv,
            "arc": self._arc,
            "oracle": self._oracle,
        }[self.format]
        remaining = self.limit
        stream = source(batch_size)
        try:
            for keys, sizes in stream:
                if remaining is not None and len(keys) >= remaining:
                    keys = keys[:remaining]
                    sizes = sizes[:remaining] if sizes is not None else None
                    self.stats.requests += len(keys)
                    yield keys, sizes
                    return
                if remaining is not None:
                    remaining -= len(keys)
                self.stats.requests += len(keys)
                if keys:
                    yield keys, sizes
        except (OSError, EOFError, zlib.error) as exc:
            raise InputError(f"{self.path}: read failed ({exc})") from None
        finally:
            stream.close()  # closes the file even if the caller stops early

    def keys(self) -> Iterator[Hashable]:
        """Yield just the keys, one by one."""
        for keys, _ in self.batches():
            yield from keys

    def __iter__(self) -> Iterator[tuple[Hashable, int | None]]:
        for keys, sizes in self.batches():
            if sizes is None:
                for key in keys:
                    yield key, None
            else:
                yield from zip(keys, sizes, strict=True)

    # -- helpers ----------------------------------------------------------

    def _bad(self, where: str, why: str) -> None:
        if self.strict:
            raise InputError(f"{self.path}: {where}: {why}")
        self.stats.note(where, why)

    def _lines(self, fh: io.BufferedIOBase) -> Iterator[tuple[int, bytes]]:
        """Yield (line number, line without its line ending), with a length cap."""
        number = 0
        limit = MAX_LINE_BYTES + 1
        first = True
        while True:
            line = fh.readline(limit)
            if not line:
                return
            number += 1
            self.stats.records = number
            if first:
                first = False
                if line.startswith(_UTF8_BOM):
                    line = line[3:]
            if len(line) >= limit and not line.endswith(b"\n"):
                while True:  # throw the rest of the long line away in bounded pieces
                    rest = fh.readline(limit)
                    if not rest or rest.endswith(b"\n"):
                        break
                self._bad(f"line {number}", f"longer than {MAX_LINE_BYTES} bytes")
                continue
            yield number, line.rstrip(b"\r\n")

    # -- formats ----------------------------------------------------------

    def _plain(self, batch_size: int) -> Iterator[Batch]:
        with _open_binary(self.path) as fh:
            keys: list = []
            for _, line in self._lines(fh):
                token = line.strip()
                if not token or token[:1] == b"#":
                    continue
                keys.append(_parse_key(token))
                if len(keys) >= batch_size:
                    yield keys, None
                    keys = []
            yield keys, None

    def _arc(self, batch_size: int) -> Iterator[Batch]:
        with _open_binary(self.path) as fh:
            keys: list = []
            for number, line in self._lines(fh):
                parts = line.split()
                if not parts or parts[0][:1] == b"#":
                    continue
                try:
                    start = int(parts[0])
                    count = int(parts[1])
                except (ValueError, IndexError):
                    self._bad(f"line {number}", "expected 'start_block block_count ...'")
                    continue
                if start < 0 or not 1 <= count <= MAX_BLOCK_RUN:
                    self._bad(
                        f"line {number}", f"block count {count} or start {start} out of range"
                    )
                    continue
                if count == 1:
                    keys.append(start)
                else:
                    keys.extend(range(start, start + count))
                if len(keys) >= batch_size:
                    yield keys, [BLOCK_BYTES] * len(keys)
                    keys = []
            yield keys, [BLOCK_BYTES] * len(keys)

    def _decoded_lines(self, fh: io.BufferedIOBase, header: list[str]) -> Iterator[str]:
        """Text lines for the csv module. A leading ``#`` line is kept as a possible header."""
        for _, line in self._lines(fh):
            text = line.decode("utf-8", "replace")
            if text.lstrip().startswith("#"):
                if not header:
                    header.append(text.lstrip().lstrip("#"))
                continue
            if text.strip():
                if not header:
                    header.append("")
                yield text

    def _resolve(self, col: str | int | None, names: list[str], what: str) -> int | None:
        if col is None or isinstance(col, int):
            return col
        lowered = [n.strip().lower() for n in names]
        if col.lower() not in lowered:
            raise InputError(
                f"{self.path}: no column named {col!r} for the {what}; "
                f"header has: {', '.join(n.strip() for n in names) or '(no header found)'}"
            )
        return lowered.index(col.lower())

    def _csv(self, batch_size: int) -> Iterator[Batch]:
        delim = self._delimiter
        with _open_binary(self.path) as fh:
            comment_header: list[str] = []
            rows = csv.reader(
                self._decoded_lines(fh, comment_header), delimiter=delim, skipinitialspace=True
            )
            by_name = isinstance(self._key_col, str) or isinstance(self._size_col, str)
            key_i: int | None = None
            size_i: int | None = None
            keys: list = []
            sizes: list | None = [] if self._size_col is not None else None
            first = True
            try:
                for row in rows:
                    if first:
                        first = False
                        names = None
                        consumed = False
                        if comment_header and comment_header[0].strip():
                            names = next(csv.reader([comment_header[0]], delimiter=delim))
                        elif by_name:
                            names, consumed = row, True
                        key_i = self._resolve(self._key_col, names or [], "key")
                        size_i = self._resolve(self._size_col, names or [], "size")
                        if consumed:
                            continue
                        # Numbered columns: a first row whose size is not a number is a header.
                        if (
                            size_i is not None
                            and size_i < len(row)
                            and not row[size_i].strip().lstrip("+-").isdigit()
                        ):
                            continue
                    try:
                        token = row[key_i].strip()
                        if not token:
                            raise IndexError
                        if sizes is not None:
                            size = int(row[size_i])
                            if size < 0:
                                raise ValueError
                    except (IndexError, ValueError):
                        self._bad(f"row {rows.line_num}", "missing key or bad size")
                        continue
                    keys.append(_parse_key(token.encode("utf-8", "replace")))
                    if sizes is not None:
                        sizes.append(size)
                    if len(keys) >= batch_size:
                        yield keys, sizes
                        keys = []
                        sizes = [] if sizes is not None else None
            except csv.Error as exc:
                self._bad(f"row {rows.line_num}", f"csv error: {exc}")
            if first and by_name and not comment_header:
                raise InputError(f"{self.path}: empty file, so no header to find columns in")
            yield keys, sizes

    def _oracle(self, batch_size: int) -> Iterator[Batch]:
        record = _ORACLE_RECORD.size
        with _open_binary(self.path) as fh:
            leftover = b""
            while True:
                chunk = fh.read(record * batch_size)
                if not chunk:
                    break
                data = leftover + chunk
                usable = len(data) - len(data) % record
                leftover = data[usable:]
                rows = list(_ORACLE_RECORD.iter_unpack(data[:usable]))
                self.stats.records += len(rows)
                yield [r[1] for r in rows], [r[2] for r in rows]
            if leftover:
                self._bad(
                    f"record {self.stats.records + 1}",
                    f"file ends with {len(leftover)} extra bytes (records are {record} bytes)",
                )


def open_trace(path: str, fmt: str = "auto", **kwargs) -> TraceReader:
    """Create a :class:`TraceReader` (the file itself is opened when you iterate)."""
    return TraceReader(path, fmt, **kwargs)


def take(reader: TraceReader, n: int) -> list:
    """First ``n`` requests as ``(key, size)`` pairs. Handy in tests and notebooks."""
    return list(islice(iter(reader), n))
