import os

import pytest

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
#: first 20,000 requests of the OLTP trace released with the ARC paper (real data)
OLTP = os.path.join(FIXTURES, "oltp_first_20k.lis.gz")
#: first 5,000 requests of Twitter cache cluster 52, libCacheSim csv form (real data)
TWITTER = os.path.join(FIXTURES, "twitter_cluster52_first_5k.csv.gz")
#: first 5,000 records of libCacheSim's CloudPhysics block I/O sample (real data)
CLOUDPHYSICS = os.path.join(FIXTURES, "cloudphysics_first_5k.oracleGeneral.bin")


@pytest.fixture
def write(tmp_path):
    """Write bytes or text to a temp file and return its path as a string."""

    def _write(name: str, content: bytes | str) -> str:
        path = tmp_path / name
        if isinstance(content, str):
            content = content.encode("utf-8")
        path.write_bytes(content)
        return str(path)

    return _write
