"""Download the public traces used in the README into a local folder.

    python scripts/fetch_traces.py --list
    python scripts/fetch_traces.py --dest traces OLTP P3 twitter52 cloudphysics

Sources (nothing here is redistributed in this repository except small
slices under examples/ and tests/fixtures/):

* ARC paper traces (OLTP, P3, P6, P8, P12, S1, DS1): the files the paper's
  authors released, mirrored at https://github.com/moka-rs/cache-trace
  (arc/README.md there: released on the condition that the ARC paper is cited).
* twitter52: ``data/twitter_cluster52.csv`` from
  https://github.com/1a1a11a/libCacheSim (Apache-2.0), the first one million
  requests of cluster 52 of Twitter's public cache traces
  (https://github.com/twitter/cache-trace, CC-BY 4.0).
* cloudphysics: ``data/cloudPhysicsIO.oracleGeneral.bin`` from the same
  libCacheSim folder, a 113,872-request CloudPhysics block I/O sample.

Safety: https only, fixed list of hosts, redirects to other hosts refused,
timeout, bounded retries that honour Retry-After, a size cap per file, and
every file is checked against a SHA-256 recorded here on 2026-12-24.

The ARC files are Zstandard-compressed and Python 3.11-3.13 cannot read that
format, so after downloading the script decompresses them with the
``zstandard`` module if it happens to be installed, or else the ``zstd``
command. If neither exists it keeps the ``.zst`` file and tells you.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess  # nosec B404 - used only to run the fixed command "zstd -d", no shell
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

USER_AGENT = "cachesim-fetch/0.1.0"
ALLOWED_HOSTS = frozenset({"raw.githubusercontent.com"})
TIMEOUT_SECONDS = 60
MAX_ATTEMPTS = 4
MAX_RETRY_AFTER = 60
HARD_SIZE_CAP = 200 * 1024 * 1024

_ARC = "https://raw.githubusercontent.com/moka-rs/cache-trace/main/arc/"
_LCS = "https://raw.githubusercontent.com/1a1a11a/libCacheSim/develop/data/"

# name -> (url, saved file name, bytes, sha256)
TRACES: dict[str, tuple[str, str, int, str]] = {
    "OLTP": (
        _ARC + "OLTP.lis.zst",
        "OLTP.lis.zst",
        2375325,
        "2a81096104b6de28aae54558b764bb32fe2ac3beb8a7dcdee1259af8798d3531",
    ),
    "P3": (
        _ARC + "P3.lis.zst",
        "P3.lis.zst",
        1455039,
        "4110048c690756400675b14f200989fae351b62147705dac9637bbcff6d29751",
    ),
    "P6": (
        _ARC + "P6.lis.zst",
        "P6.lis.zst",
        2623027,
        "b29d69e47631d77e125474918fe4292d614c2139b72fbf1991fa4a1feb6617e7",
    ),
    "P8": (
        _ARC + "P8.lis.zst",
        "P8.lis.zst",
        15011406,
        "416371fd141599f1309cca76c754830ea3fb12ca5129d6f948ca27ebc19bc199",
    ),
    "P12": (
        _ARC + "P12.lis.zst",
        "P12.lis.zst",
        3277887,
        "4de315e55e14518618427828312fb07ae275abf301ab8d15c41e3ea1cf6aaad0",
    ),
    "S1": (
        _ARC + "S1.lis.zst",
        "S1.lis.zst",
        7321203,
        "33f788b6ea8cdd756e36a420c35ff620223c0d53dadab502e3bed765f2835c74",
    ),
    "DS1": (
        _ARC + "DS1.lis.zst",
        "DS1.lis.zst",
        6670347,
        "e873df65875d75e99cd4541aae2fa947ac88c3ac20ec0a1ecb207e836406f529",
    ),
    "twitter52": (
        _LCS + "twitter_cluster52.csv",
        "twitter_cluster52.csv",
        37690270,
        "cf4d37d041569bb30c3bc32b7b54dd40b40438c53ee72e4919acf810063d189a",
    ),
    "cloudphysics": (
        _LCS + "cloudPhysicsIO.oracleGeneral.bin",
        "cloudPhysicsIO.oracleGeneral.bin",
        2732928,
        "65438dd7b2d3dec7ffe8a5c9348045da92de3311f339b7b59c9a0a44e6050dea",
    ),
}


class FetchError(Exception):
    pass


def check_url(url: str) -> str:
    """Refuse anything that is not https to a host on the allowlist."""
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise FetchError(f"refusing non-https URL: {url}")
    if parts.hostname not in ALLOWED_HOSTS or parts.port not in (None, 443):
        raise FetchError(f"refusing host not on the allowlist: {parts.netloc}")
    if parts.username or parts.password:
        raise FetchError("refusing URL with credentials in it")
    return url


class _SameRulesRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def retry_delay(attempt: int, retry_after: str | None) -> float:
    """Seconds to wait before the next attempt: Retry-After if sane, else 2, 4, 8..."""
    if retry_after and retry_after.strip().isdigit():
        return float(min(int(retry_after), MAX_RETRY_AFTER))
    return float(min(2**attempt, MAX_RETRY_AFTER))


def download(url: str, dest: str, expected_bytes: int, sha256: str, opener=None, sleep=time.sleep):
    """Fetch ``url`` to ``dest`` (atomically), enforcing the size cap and the checksum."""
    check_url(url)
    cap = min(HARD_SIZE_CAP, expected_bytes)
    opener = opener or urllib.request.build_opener(_SameRulesRedirect)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310
    tmp = dest + ".part"
    last_error = "no attempt made"
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            digest = hashlib.sha256()
            size = 0
            # The URL was checked above: https and an allowlisted host only.
            with opener.open(request, timeout=TIMEOUT_SECONDS) as resp, open(tmp, "wb") as out:  # nosec B310
                while True:
                    chunk = resp.read(1 << 16)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > cap:
                        raise FetchError(f"{url}: larger than the expected {expected_bytes} bytes")
                    digest.update(chunk)
                    out.write(chunk)
            if size != expected_bytes or digest.hexdigest() != sha256:
                raise FetchError(
                    f"{url}: content changed (got {size} bytes, "
                    f"sha256 {digest.hexdigest()[:16]}...)"
                )
            os.replace(tmp, dest)
            return
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504):
                raise FetchError(f"{url}: HTTP {exc.code}") from None
            last_error = f"HTTP {exc.code}"
            delay = retry_delay(attempt, exc.headers.get("Retry-After") if exc.headers else None)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            last_error = str(getattr(exc, "reason", exc))
            delay = retry_delay(attempt, None)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        if attempt < MAX_ATTEMPTS:
            sleep(delay)
    raise FetchError(f"{url}: gave up after {MAX_ATTEMPTS} attempts ({last_error})")


def decompress_zst(path: str) -> str | None:
    """Turn ``x.zst`` into ``x``. Return the new path, or None if no decompressor exists."""
    target = path[: -len(".zst")]
    try:
        import zstandard  # optional, not a dependency of the package
    except ImportError:
        zstandard = None
    if zstandard is not None:
        with open(path, "rb") as src, open(target + ".part", "wb") as dst:
            zstandard.ZstdDecompressor().copy_stream(src, dst)
        os.replace(target + ".part", target)
        return target
    zstd = shutil.which("zstd")
    if zstd:
        # Fixed argument list, no shell; both paths were built by this script.
        subprocess.run([zstd, "-d", "-q", "-f", path, "-o", target], check=True)  # nosec B603
        return target
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download the public traces used in the README.")
    parser.add_argument("names", nargs="*", help=f"traces to fetch: {', '.join(TRACES)}")
    parser.add_argument("--dest", default="traces", help="folder to save into (default: traces)")
    parser.add_argument("--list", action="store_true", help="show what is available and exit")
    args = parser.parse_args(argv)
    if args.list or not args.names:
        for name, (url, _, size, _) in TRACES.items():
            print(f"{name:13s} {size / 1e6:6.1f} MB  {url}")
        return 0
    unknown = [n for n in args.names if n not in TRACES]
    if unknown:
        print(f"fetch_traces: error: unknown trace(s): {', '.join(unknown)}", file=sys.stderr)
        return 2
    os.makedirs(args.dest, exist_ok=True)
    try:
        for name in args.names:
            url, filename, size, sha256 = TRACES[name]
            dest = os.path.join(args.dest, filename)
            final = dest[:-4] if dest.endswith(".zst") else dest
            if os.path.exists(final):
                print(f"{name}: already have {final}")
                continue
            print(f"{name}: downloading {size / 1e6:.1f} MB ...", flush=True)
            download(url, dest, size, sha256)
            if dest.endswith(".zst"):
                out = decompress_zst(dest)
                if out is None:
                    print(
                        f"{name}: saved {dest}. It is Zstandard-compressed; install zstd and "
                        f"run: zstd -d {dest}"
                    )
                    continue
                os.unlink(dest)
                dest = out
            print(f"{name}: saved {dest}")
    except FetchError as exc:
        print(f"fetch_traces: error: {exc}", file=sys.stderr)
        return 1
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"fetch_traces: error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("fetch_traces: interrupted", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
