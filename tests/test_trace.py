"""Trace readers: formats, compression, and every kind of bad input."""

import gzip
import os
import struct
import sys

import pytest

from cachesim.errors import InputError, UsageError
from cachesim.trace import MAX_LINE_BYTES, detect_format, open_trace, take
from tests.conftest import CLOUDPHYSICS, OLTP, TWITTER


def keys_of(path, fmt="auto", **kwargs):
    return list(open_trace(path, fmt, **kwargs).keys())


# -- real samples -------------------------------------------------------------


def test_real_arc_sample():
    reader = open_trace(OLTP)
    assert reader.format == "arc"
    rows = list(reader)
    assert len(rows) == 20000
    assert rows[0] == (1, 512)
    assert reader.stats.malformed == 0
    assert reader.has_sizes


def test_real_twitter_csv_sample_uses_the_comment_header_for_column_names():
    reader = open_trace(TWITTER, key_col="object", size_col="size")
    rows = list(reader)
    assert len(rows) == 5000
    assert rows[0] == (13053225291711363978, 737)
    assert rows[1] == (61177148907475485, 248)
    assert reader.stats.malformed == 0
    assert keys_of(TWITTER, key_col=2) == [k for k, _ in rows]


def test_real_oracle_general_sample():
    reader = open_trace(CLOUDPHYSICS)
    assert reader.format == "oracle"
    rows = list(reader)
    assert len(rows) == 5000
    assert all(isinstance(k, int) and s > 0 for k, s in rows)
    assert reader.stats.records == 5000


# -- plain --------------------------------------------------------------------


def test_plain_skips_blanks_and_comments_and_handles_crlf_and_bom(write):
    path = write("t.txt", b"\xef\xbb\xbfalpha\r\n\r\n# comment\r\n  beta  \r\n42\r\nalpha")
    assert keys_of(path) == ["alpha", "beta", 42, "alpha"]


def test_plain_unicode_emoji_and_invalid_bytes(write):
    path = write("t.txt", "naïve\n日本語\n🚀 rocket\n".encode() + b"bad\xff\xfebytes\n")
    keys = keys_of(path)
    assert keys[:3] == ["naïve", "日本語", "🚀 rocket"]
    assert keys[3] == "bad\ufffd\ufffdbytes"  # replaced, not a crash


def test_only_canonical_numbers_become_ints(write):
    path = write("t.txt", "7\n007\n-3\n1.5\n12345678901234567890123\n0\n")
    assert keys_of(path) == [7, "007", "-3", "1.5", "12345678901234567890123", 0]


def test_empty_file_yields_nothing(write):
    reader = open_trace(write("empty.txt", b""))
    assert list(reader) == []
    assert reader.stats.requests == 0


def test_overlong_line_is_skipped_in_bounded_memory(write):
    path = write("t.txt", b"ok1\n" + b"x" * (3 * MAX_LINE_BYTES + 17) + b"\nok2\n")
    reader = open_trace(path)
    assert list(reader.keys()) == ["ok1", "ok2"]
    assert reader.stats.malformed == 1
    assert "longer than" in reader.stats.examples[0]
    with pytest.raises(InputError, match="line 2"):
        list(open_trace(path, strict=True))


def test_gzip_is_detected_by_content_not_by_name(write):
    path = write("looks-plain.txt", gzip.compress(b"a\nb\na\n"))
    assert keys_of(path) == ["a", "b", "a"]


def test_truncated_and_corrupt_gzip_are_one_line_errors(write):
    data = gzip.compress(b"key\n" * 5000)
    with pytest.raises(InputError, match="read failed"):
        keys_of(write("cut.gz", data[: len(data) // 2]))
    broken = bytearray(data)
    broken[20:40] = b"\x00" * 20
    with pytest.raises(InputError, match="read failed"):
        keys_of(write("bad.gz", bytes(broken)))


def test_zstd_is_refused_with_a_helpful_message(write):
    path = write("trace.lis.zst", b"\x28\xb5\x2f\xfd" + b"\x00" * 50)
    with pytest.raises(InputError, match=r"Zstandard.*zstd -d trace\.lis\.zst"):
        keys_of(path)


def test_missing_file_and_folder(tmp_path):
    with pytest.raises(InputError, match="no such file"):
        keys_of(str(tmp_path / "nope.txt"))
    with pytest.raises(InputError, match="is a folder"):
        keys_of(str(tmp_path))
    with pytest.raises(InputError, match="empty"):
        keys_of("")


@pytest.mark.skipif(sys.platform == "win32", reason="chmod cannot make a file unreadable there")
def test_permission_denied(write):
    path = write("secret.txt", b"a\n")
    os.chmod(path, 0)
    if os.access(path, os.R_OK):
        pytest.skip("running as a user that ignores file modes (root)")
    try:
        with pytest.raises(InputError, match="permission denied"):
            keys_of(path)
    finally:
        os.chmod(path, 0o600)


def test_file_is_closed_even_when_the_caller_stops_early(write):
    path = write("t.txt", "".join(f"{i}\n" for i in range(1000)))
    reader = open_trace(path)
    assert take(reader, 3) == [(0, None), (1, None), (2, None)]
    os.remove(path)  # on Windows this fails if the file is still open


def test_limit_and_reiteration(write):
    path = write("t.txt", "".join(f"{i}\n" for i in range(100)))
    reader = open_trace(path, limit=10)
    assert list(reader.keys()) == list(range(10))
    assert list(reader.keys()) == list(range(10))  # second pass re-opens the file
    assert reader.stats.requests == 10
    assert [len(k) for k, _ in open_trace(path).batches(batch_size=40)] == [40, 40, 20]
    with pytest.raises(UsageError, match="limit"):
        open_trace(path, limit=0)
    with pytest.raises(UsageError, match="batch size"):
        list(open_trace(path).batches(0))


# -- csv ----------------------------------------------------------------------


def test_csv_with_header_row_and_names(write):
    path = write("t.csv", "ts,key,bytes\r\n1,a,10\r\n2,b,20\r\n3,a,10\r\n")
    assert list(open_trace(path, key_col="key", size_col="bytes")) == [
        ("a", 10),
        ("b", 20),
        ("a", 10),
    ]
    assert list(open_trace(path, key_col="KEY").keys()) == ["a", "b", "a"]  # case-insensitive


def test_csv_numbered_columns_skip_a_header_when_sizes_are_requested(write):
    path = write("t.csv", "ts,key,bytes\n1,a,10\n2,b,20\n")
    assert list(open_trace(path, key_col=2, size_col=3)) == [("a", 10), ("b", 20)]


def test_csv_default_is_first_column_and_no_sizes(write):
    reader = open_trace(write("t.csv", "k1,x\nk2,y\n"))
    assert list(reader) == [("k1", None), ("k2", None)]
    assert not reader.has_sizes


def test_csv_tab_delimiter_quotes_and_unicode(write):
    path = write("t.tsv", 'id\tsize\n"key, with comma"\t5\n"🚀"\t7\n')
    rows = list(open_trace(path, key_col="id", size_col="size", delimiter="\\t"))
    assert rows == [("key, with comma", 5), ("🚀", 7)]


def test_csv_malformed_rows_are_counted_not_fatal(write):
    path = write("t.csv", "key,size\na,10\nb,notanumber\n,5\nshort\nc,-4\nd,40\n")
    reader = open_trace(path, key_col="key", size_col="size")
    assert list(reader) == [("a", 10), ("d", 40)]
    assert reader.stats.malformed == 4
    with pytest.raises(InputError, match="bad size"):
        list(open_trace(path, key_col="key", size_col="size", strict=True))


def test_csv_unknown_column_name_lists_the_header(write):
    path = write("t.csv", "ts,key\n1,a\n")
    with pytest.raises(InputError, match=r"no column named 'object'.*ts, key"):
        list(open_trace(path, key_col="object"))
    with pytest.raises(InputError, match="empty file"):
        list(open_trace(write("e.csv", ""), key_col="object"))


@pytest.mark.parametrize("bad", ["0", "-2", " "])
def test_csv_bad_column_spec(write, bad):
    with pytest.raises(UsageError, match="column"):
        open_trace(write("t.csv", "a,b\n"), key_col=bad)


def test_bad_delimiter_and_format(write):
    path = write("t.csv", "a,b\n")
    with pytest.raises(UsageError, match="single character"):
        open_trace(path, delimiter="::")
    with pytest.raises(UsageError, match="unknown trace format"):
        open_trace(path, "parquet")


# -- arc (.lis) ---------------------------------------------------------------


def test_arc_lines_expand_to_consecutive_blocks(write):
    path = write("t.lis", "110765 3 0 0\r\n5 1 0 3\r\n")
    assert list(open_trace(path)) == [(110765, 512), (110766, 512), (110767, 512), (5, 512)]


def test_arc_malformed_lines(write):
    path = write("t.lis", "1 1 0 0\nhello world\n7\n9 0 0 2\n4 99999999 0 3\n-1 1 0 4\n2 1 0 5\n")
    reader = open_trace(path)
    assert list(reader.keys()) == [1, 2]
    assert reader.stats.malformed == 5
    assert reader.stats.examples[0].startswith("line 2")


# -- oracleGeneral ------------------------------------------------------------


def test_oracle_records_and_trailing_garbage(write):
    record = struct.Struct("<IQIq")
    data = record.pack(1, 2**63 + 5, 4096, 7) + record.pack(2, 9, 0, -1)
    reader = open_trace(write("t.oracleGeneral.bin", data + b"\x01\x02\x03"))
    assert list(reader) == [(2**63 + 5, 4096), (9, 0)]
    assert reader.stats.malformed == 1
    assert "3 extra bytes" in reader.stats.examples[0]
    with pytest.raises(InputError, match="extra bytes"):
        list(open_trace(write("s.bin", data + b"\x01"), strict=True))


def test_oracle_gzipped_and_small_batches(write):
    record = struct.Struct("<IQIq")
    data = b"".join(record.pack(i, i % 7, 100 + i, -1) for i in range(1000))
    reader = open_trace(write("t.oracleGeneral.bin.gz", gzip.compress(data)))
    assert reader.format == "oracle"
    batches = list(reader.batches(batch_size=64))
    assert sum(len(k) for k, _ in batches) == 1000
    assert batches[0][0][:8] == [0, 1, 2, 3, 4, 5, 6, 0]


# -- format detection ---------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "fmt"),
    [
        ("OLTP.lis", "arc"),
        ("P3.LIS.gz", "arc"),
        ("C:\\traces\\twitter_cluster52.csv", "csv"),
        ("/data/w01.oracleGeneral.bin", "oracle"),
        ("keys.txt.gz", "plain"),
        ("no_extension", "plain"),
        ("data.tsv", "csv"),
    ],
)
def test_detect_format(name, fmt):
    assert detect_format(name) == fmt
