"""The MERGE packer must respect BOTH the row count and the 10 MB request cap.

Live failure this pins down: the 30-day /event/ feed produced 37,250 rows whose
JSON averages 47 KB (max 420 KB). With only a row-count chunker, MERGE_CHUNK_SIZE
1000 packed ~47 MB into one @rows_json parameter and BigQuery rejected the
request — the run died after the four smaller tables were already written.
"""
import json

import close_bq

INGESTED = "2026-11-29T00:00:00+00:00"


def _row(i, payload_bytes=10):
    return {"event_id": f"ev_{i:06d}", "data": "x" * payload_bytes, "ingested_at": INGESTED}


def _decode(payload):
    rows = json.loads(payload)
    assert isinstance(rows, list)
    return rows


def test_small_rows_fit_in_one_chunk():
    rows = [_row(i) for i in range(5)]
    chunks = list(close_bq.iter_merge_chunks(rows, chunk_size=1000, max_bytes=6_000_000))
    assert len(chunks) == 1
    assert _decode(chunks[0]) == rows


def test_row_count_bound_still_applies():
    rows = [_row(i) for i in range(10)]
    chunks = [_decode(p) for p in close_bq.iter_merge_chunks(rows, chunk_size=3,
                                                            max_bytes=6_000_000)]
    assert [len(c) for c in chunks] == [3, 3, 3, 1]
    assert [r for c in chunks for r in c] == rows


def test_byte_bound_splits_before_the_request_cap():
    rows = [_row(i, payload_bytes=2000) for i in range(50)]
    max_bytes = 4096
    chunks = list(close_bq.iter_merge_chunks(rows, chunk_size=1000, max_bytes=max_bytes))
    assert len(chunks) > 1
    assert all(len(p.encode("utf-8")) <= max_bytes for p in chunks)
    decoded = [r for p in chunks for r in _decode(p)]
    assert decoded == rows                       # nothing dropped, order kept


def test_one_oversized_row_is_emitted_alone():
    rows = [_row(0), _row(1, payload_bytes=9000), _row(2)]
    chunks = list(close_bq.iter_merge_chunks(rows, chunk_size=1000, max_bytes=4096))
    assert [_decode(p) for p in chunks] == [[rows[0]], [rows[1]], [rows[2]]]


def test_empty_input_yields_no_chunk():
    assert list(close_bq.iter_merge_chunks([], chunk_size=1000, max_bytes=4096)) == []


def test_upsert_packs_a_wide_json_table_under_a_small_budget(monkeypatch):
    """upsert_bq must hand BigQuery many small parameters, not one huge one."""
    seen = []

    class FakeJob:
        num_dml_affected_rows = 1
        job_id = "job"

        def result(self):
            return None

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def query(self, sql, job_config=None):
            for param in job_config.query_parameters:
                seen.append(param.value)
            return FakeJob()

    monkeypatch.setattr(close_bq.bigquery, "Client", FakeClient)
    monkeypatch.setattr(close_bq, "ensure_table", lambda *a, **k: [])
    monkeypatch.setenv("MERGE_CHUNK_SIZE", "1000")
    monkeypatch.setenv("MERGE_MAX_BYTES", "8192")

    rows = [_row(i, payload_bytes=1500) for i in range(20)]
    affected = close_bq.upsert_bq(rows, "p", "d", "daily_close_event",
                                  (("event_id", "STRING"), ("data", "STRING"),
                                   ("ingested_at", "TIMESTAMP")),
                                  ("event_id",))
    assert affected == len(seen) and len(seen) > 1
    assert all(len(p.encode("utf-8")) <= 8192 for p in seen)
    assert [r for p in seen for r in _decode(p)] == rows


# --------------------------------------------------------------------------- #
# Staging path (wide tables: one load job + one MERGE, not hundreds of MERGEs)
# --------------------------------------------------------------------------- #

SCHEMA = (("event_id", "STRING"), ("data", "STRING"), ("ingested_at", "TIMESTAMP"))


class _FakeJob:
    num_dml_affected_rows = 7
    job_id = "merge-job"

    def result(self):
        return None


class _FakeLoadJob:
    job_id = "load-job"

    def result(self):
        return None


class _FakeStagingClient:
    def __init__(self, *a, **k):
        self.loaded = {}
        self.queries = []
        self.dropped = []

    def load_table_from_file(self, handle, destination, job_config=None):
        self.loaded[destination] = handle.read().decode("utf-8")
        self.load_config = job_config
        return _FakeLoadJob()

    def query(self, sql, job_config=None):
        self.queries.append(sql)
        return _FakeJob()

    def delete_table(self, table_id, not_found_ok=False):
        self.dropped.append(table_id)


def test_stage_and_merge_round_trips_through_a_staging_table():
    client = _FakeStagingClient()
    rows = [_row(i, payload_bytes=120) for i in range(3)]
    affected = close_bq.stage_and_merge(client, rows,
                                        "p.d.daily_close_event", SCHEMA, ("event_id",))

    assert affected == 7
    (staging_id,) = client.loaded
    assert staging_id.startswith("p.d.daily_close_event__stage_")
    staged = client.loaded[staging_id]
    assert [json.loads(line) for line in staged.splitlines()] == rows
    assert client.load_config.source_format == "NEWLINE_DELIMITED_JSON"
    assert len(client.queries) == 1                      # ONE MERGE, not one per chunk
    sql = client.queries[0]
    assert f"USING `{staging_id}` AS S" in sql
    assert "ON T.event_id = S.event_id" in sql
    assert "INSERT (event_id, data, ingested_at)" in sql
    assert client.dropped == [staging_id]


def test_upsert_switches_to_staging_for_a_wide_table(monkeypatch):
    client = _FakeStagingClient()
    monkeypatch.setattr(close_bq.bigquery, "Client", lambda *a, **k: client)
    monkeypatch.setattr(close_bq, "ensure_table", lambda *a, **k: [])
    monkeypatch.setenv("MERGE_STAGE_AFTER_CHUNKS", "2")
    monkeypatch.setenv("MERGE_MAX_BYTES", "16384")

    rows = [_row(i, payload_bytes=3000) for i in range(40)]   # ~120 KB total
    close_bq.upsert_bq(rows, "p", "d", "daily_close_event", SCHEMA, ("event_id",))

    (staging_id,) = client.loaded
    assert staging_id.startswith("p.d.daily_close_event__stage_")
    assert len(client.queries) == 1
    assert client.dropped == [staging_id]


def test_upsert_still_chunks_a_narrow_table(monkeypatch):
    seen = []

    class _Client(_FakeStagingClient):
        def query(self, sql, job_config=None):
            for param in job_config.query_parameters:
                seen.append(param.value)
            return _FakeJob()

    client = _Client()
    monkeypatch.setattr(close_bq.bigquery, "Client", lambda *a, **k: client)
    monkeypatch.setattr(close_bq, "ensure_table", lambda *a, **k: [])
    monkeypatch.setenv("MERGE_STAGE_AFTER_CHUNKS", "50")
    monkeypatch.setenv("MERGE_MAX_BYTES", "8192")

    rows = [_row(i, payload_bytes=1500) for i in range(10)]
    close_bq.upsert_bq(rows, "p", "d", "daily_close_event", SCHEMA, ("event_id",))

    assert client.loaded == {}                            # no staging table
    assert len(seen) > 1                                  # chunked MERGE instead
