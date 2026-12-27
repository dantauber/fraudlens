"""The Athena side, with a stand-in client, and the CloudFormation template."""

import asyncio
import re
from pathlib import Path

import pytest
from mcp import Client

from fraudlens.lookup import queries
from fraudlens.lookup.runner import SCORE_COLUMNS, AthenaRunner, LookupFailed, Query, literal
from fraudlens.lookup.tools import build_server

TEMPLATE = Path(__file__).parents[1] / "infra" / "athena.yaml"
ID = "0" * 32
CUSTOMER = "C0123456789"


class FakeAthena:
    def __init__(self, states=("QUEUED", "SUCCEEDED"), pages=()):
        self.states = list(states)
        self.pages = pages
        self.started = []
        self.stopped = []

    def start_query_execution(self, **request):
        self.started.append(request)
        return {"QueryExecutionId": "q1"}

    def get_query_execution(self, QueryExecutionId):
        state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        status = {"State": state, "StateChangeReason": "secret-bucket in account 123"}
        return {"QueryExecution": {"Status": status, "Statistics": {"DataScannedInBytes": 5}}}

    def stop_query_execution(self, QueryExecutionId):
        self.stopped.append(QueryExecutionId)

    def get_paginator(self, name):
        assert name == "get_query_results"
        return self

    def paginate(self, QueryExecutionId):
        return self.pages


def page(columns, *rows):
    data = [{"Data": [{} if v is None else {"VarCharValue": v} for v in row]} for row in rows]
    info = [{"Name": n, "Type": t} for n, t in columns.items()]
    return {"ResultSet": {"Rows": data, "ResultSetMetadata": {"ColumnInfo": info}}}


def runner(client, **options):
    return AthenaRunner(client, sleep=lambda seconds: None, **options)


def test_results_get_their_types_back():
    columns = {"n": "bigint", "x": "double", "yes": "boolean", "s": "varchar"}
    client = FakeAthena(
        pages=[
            page(columns, tuple(columns), ("3", "0.5", "true", "a")),
            page(columns, (None, "1.0E-4", "false", None)),
        ]
    )
    rows = runner(client).run(Query("test", "SELECT ? , ?", ("O'Hara", 5)))
    assert rows == [
        {"n": 3, "x": 0.5, "yes": True, "s": "a"},
        {"n": None, "x": 0.0001, "yes": False, "s": None},
    ]
    request = client.started[0]
    assert request["ExecutionParameters"] == ["'O''Hara'", "5"]
    assert request["WorkGroup"] == "fraudlens"
    assert "ResultConfiguration" not in request  # the workgroup decides


def test_a_failed_query_keeps_aws_details_out_of_the_answer():
    async def go():
        server = build_server(runner(FakeAthena(states=["FAILED"])))
        async with Client(server) as client:
            return await client.call_tool("get_transaction", {"transaction_id": ID})

    result = asyncio.run(go())
    assert result.is_error
    assert "didn't finish" in result.content[0].text
    assert "secret" not in result.content[0].text


def test_a_slow_query_is_stopped():
    client = FakeAthena(states=["RUNNING"])
    ticks = iter(range(0, 1000, 20))
    with pytest.raises(LookupFailed, match="too long"):
        runner(client, clock=lambda: next(ticks)).run(Query("test", "SELECT 1"))
    assert client.stopped == ["q1"]


@pytest.mark.parametrize("value", [True, None, float("nan"), "line\nbreak"])
def test_unsafe_values_are_refused(value):
    with pytest.raises((TypeError, ValueError)):
        literal(value)


def every_query():
    filters = queries.Filters(customer_id=CUSTOMER, category="travel", min_amount=1.5)
    yield queries.transaction(ID)
    yield queries.latest_score(ID)
    yield queries.similar(ID, 25, 10)
    yield queries.search(filters, 10)
    yield queries.customer_summary(CUSTOMER, None)
    yield queries.sharing("device_id", "dev_0123456789ab", 10)
    yield queries.fraud_totals("home_city", filters, 1, "fraud_rate", 10)
    yield queries.demographic_totals("age_range_and_gender", "travel")
    yield queries.customer_by_name("Some Name", "Some City")


def test_queries_only_touch_what_they_should():
    for query in every_query():
        assert re.match(r"SELECT|WITH", query.sql), query.name
        assert ";" not in query.sql
        used = set(re.findall(r"(?:FROM|JOIN) (\w+)", query.sql)) - {"this_one"}
        expected = {
            "latest_score": {"scores"},
            "demographic_totals": {"transactions", "demographics"},
            "customer_by_name": {"customers"},
        }.get(query.name, {"transactions"})
        assert used == expected, query.name
        for value in query.params:
            assert not isinstance(value, str) or value not in query.sql


def test_the_limit_is_capped():
    assert queries.search(queries.Filters(), 10_000).sql.endswith(f"LIMIT {queries.MAX_ROWS}")


def tables():
    """Table name to its folder and columns, read from the template."""
    found = {}
    for block in re.split(r"\n  (?=\w+:\n    Type: )", TEMPLATE.read_text()):
        if "AWS::Glue::Table" in block:
            name = re.search(r"\n        Name: (\w+)", block)[1]
            folder = re.search(r"Location: !Sub s3://\$\{BucketName\}/(\S+)/\n", block)[1]
            columns = re.search(r"\n          Columns:\n(.*)", block, re.S)[1]
            pairs = re.findall(r"\{Name: (\w+), Type: (\w+)\}", columns)
            found[name] = (folder, dict(pairs))
    return found


def test_the_answer_key_has_no_table():
    found = tables()
    assert {name: folder for name, (folder, _) in found.items()} == {
        "transactions": "prepared/transactions",
        "customers": "prepared/customers",
        "demographics": "prepared/demographics",
        "scores": "scores",
    }
    assert found["scores"][1] == SCORE_COLUMNS


def test_tables_match_the_parquet_files(raw_dir, tmp_path):
    import pyarrow as pa
    import pyarrow.parquet as pq

    from fraudlens.prep.config import PrepConfig
    from fraudlens.prep.pipeline import run

    run(PrepConfig(raw_dir=raw_dir, out_dir=tmp_path / "out"), dict.fromkeys(SIZES, 1))

    def glue_type(kind: pa.DataType) -> str:
        if pa.types.is_dictionary(kind):
            kind = kind.value_type
        if pa.types.is_string(kind) or pa.types.is_large_string(kind):
            return "string"
        if pa.types.is_timestamp(kind):
            return "timestamp"
        return {"double": "double", "float": "float", "bool": "boolean", "int32": "int"}[str(kind)]

    for name, (folder, columns) in tables().items():
        for path in (tmp_path / "out" / name).rglob("*.parquet"):
            schema = pq.read_schema(path)
            assert columns == {field.name: glue_type(field.type) for field in schema}, folder


SIZES = ("fraud", "normal", "unusual")
