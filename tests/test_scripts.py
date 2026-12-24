"""The download script's safety checks. Nothing here touches the network."""

import hashlib
import importlib.util
import io
import os
import urllib.error

import pytest

SCRIPTS = os.path.join(os.path.dirname(__file__), "..", "scripts")


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(SCRIPTS, f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fetch = load("fetch_traces")
GOOD = "https://raw.githubusercontent.com/moka-rs/cache-trace/main/arc/OLTP.lis.zst"


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class FakeOpener:
    """Plays back a list of responses or exceptions, one per call."""

    def __init__(self, *steps):
        self.steps = list(steps)
        self.calls = 0

    def open(self, request, timeout):
        assert timeout == fetch.TIMEOUT_SECONDS
        assert request.get_header("User-agent") == "cachesim-fetch/0.1.0"
        self.calls += 1
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return FakeResponse(step)


def http_error(code, retry_after=None):
    headers = {"Retry-After": retry_after} if retry_after else {}
    return urllib.error.HTTPError(GOOD, code, "err", headers, None)


@pytest.mark.parametrize(
    "url",
    [
        "http://raw.githubusercontent.com/x",
        "https://evil.example/x",
        "https://raw.githubusercontent.com.evil.example/x",
        "https://user:pw@raw.githubusercontent.com/x",
        "https://raw.githubusercontent.com:8443/x",
        "file:///etc/passwd",
        "ftp://raw.githubusercontent.com/x",
    ],
)
def test_only_https_to_allowlisted_hosts(url):
    with pytest.raises(fetch.FetchError):
        fetch.check_url(url)


def test_every_listed_trace_passes_the_url_check_and_has_a_checksum():
    for url, filename, size, sha in fetch.TRACES.values():
        assert fetch.check_url(url) == url
        assert 0 < size < fetch.HARD_SIZE_CAP and len(sha) == 64
        assert os.path.basename(filename) == filename  # no path tricks in saved names


def test_download_verifies_checksum_and_writes_atomically(tmp_path):
    body = b"trace bytes" * 100
    dest = str(tmp_path / "t.bin")
    sha = hashlib.sha256(body).hexdigest()
    fetch.download(GOOD, dest, len(body), sha, opener=FakeOpener(body))
    with open(dest, "rb") as fh:
        assert fh.read() == body
    with pytest.raises(fetch.FetchError, match="content changed"):
        fetch.download(GOOD, dest + "2", len(body), "0" * 64, opener=FakeOpener(body))
    assert sorted(p.name for p in tmp_path.iterdir()) == ["t.bin"]  # no .part left behind


def test_download_enforces_the_size_cap(tmp_path):
    body = b"x" * 5000
    with pytest.raises(fetch.FetchError, match="larger than"):
        fetch.download(GOOD, str(tmp_path / "t"), 100, "0" * 64, opener=FakeOpener(body))
    assert list(tmp_path.iterdir()) == []


def test_download_retries_429_and_honours_retry_after(tmp_path):
    body = b"ok"
    sha = hashlib.sha256(body).hexdigest()
    waits = []
    opener = FakeOpener(http_error(429, "7"), http_error(503), TimeoutError("slow"), body)
    fetch.download(GOOD, str(tmp_path / "t"), 2, sha, opener=opener, sleep=waits.append)
    assert opener.calls == 4
    assert waits == [7.0, 4.0, 8.0]  # Retry-After, then exponential backoff


def test_download_gives_up_after_bounded_attempts_and_fails_fast_on_404(tmp_path):
    waits = []
    opener = FakeOpener(*[urllib.error.URLError("down")] * 4)
    with pytest.raises(fetch.FetchError, match="gave up after 4 attempts"):
        fetch.download(GOOD, str(tmp_path / "t"), 2, "0" * 64, opener=opener, sleep=waits.append)
    assert len(waits) == 3
    opener = FakeOpener(http_error(404))
    with pytest.raises(fetch.FetchError, match="HTTP 404"):
        fetch.download(GOOD, str(tmp_path / "t"), 2, "0" * 64, opener=opener, sleep=waits.append)
    assert opener.calls == 1


def test_retry_delay_is_capped():
    assert fetch.retry_delay(1, "999999") == fetch.MAX_RETRY_AFTER
    assert fetch.retry_delay(20, None) == fetch.MAX_RETRY_AFTER
    assert fetch.retry_delay(1, "soon") == 2.0


def test_redirects_to_other_hosts_are_refused():
    handler = fetch._SameRulesRedirect()
    with pytest.raises(fetch.FetchError):
        handler.redirect_request(None, None, 302, "Found", {}, "https://evil.example/x")


def test_list_and_unknown_names(capsys):
    assert fetch.main(["--list"]) == 0
    assert "OLTP" in capsys.readouterr().out
    assert fetch.main(["NOPE"]) == 2
    assert "unknown trace" in capsys.readouterr().err
