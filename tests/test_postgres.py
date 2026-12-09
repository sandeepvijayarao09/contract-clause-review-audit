"""The same store/audit/API tests against PostgreSQL. Set TEST_DATABASE_URL to run, e.g.
TEST_DATABASE_URL=postgresql+psycopg://review:review@localhost:5447/review  (docker compose up db)
"""

import os

import pytest

from clausereview.db import Base, Store

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")


@pytest.fixture
def pg_store():
    st = Store(URL)
    Base.metadata.drop_all(st.engine)
    Base.metadata.create_all(st.engine)
    yield st
    Base.metadata.drop_all(st.engine)


def test_postgres_audit_chain_and_tamper_detection(pg_store):
    from tests.test_core import test_audit_chain_detects_tampering

    test_audit_chain_detects_tampering(pg_store)


def test_postgres_concurrent_decisions_keep_one_chain(pg_store):
    from concurrent.futures import ThreadPoolExecutor

    from tests.test_core import _load

    _load(pg_store)
    fid = pg_store.contract("c1")["findings"][0]["id"]
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(lambda i: pg_store.decide(fid, "accepted" if i % 2 else "rejected", f"r{i}"), range(40)))
    ok, n, _ = pg_store.verify_chain()
    assert ok and n == 3 + 40
