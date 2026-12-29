"""Run a preset query on Athena, or on the local Parquet files with DuckDB for offline work.

Values never go into the SQL text. Athena takes them as execution parameters, and each one is
written as a SQL literal, so text has to be quoted here.
"""

import logging
import math
import os
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from botocore.exceptions import BotoCoreError, ClientError

log = logging.getLogger(__name__)

Value = str | int | float
Row = dict[str, object]

# What the tools can read. The answer key, features, and demo queue aren't on the list.
LOCAL_TABLES = ("transactions", "customers", "demographics")

# The scoring Lambda saves one JSON object per file. The last three hold lists and objects, which
# are read as JSON text so the table doesn't have to change when they do.
SCORE_COLUMNS = {
    "scoring_id": "string",
    "scored_at": "string",
    "transaction_id": "string",
    "customer_id": "string",
    "decision": "string",
    "score": "double",
    "model_decision": "string",
    "model_available": "boolean",
    "reasons": "string",
    "cutoffs": "string",
}


class LookupFailed(Exception):
    """A query that didn't finish. The message is safe to show, so it has no AWS details."""


@dataclass(frozen=True)
class Query:
    name: str
    sql: str
    params: tuple[Value, ...] = ()

    def __post_init__(self) -> None:
        if self.sql.count("?") != len(self.params):
            raise ValueError(f"{self.name} has the wrong number of values")


class Runner(Protocol):
    def run(self, query: Query) -> list[Row]: ...


def literal(value: Value) -> str:
    """Write a value as a SQL literal."""
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        raise TypeError(f"Can't use a {type(value).__name__} in a query")
    if isinstance(value, str):
        if not value.isprintable():
            raise ValueError("Text in a query can't have control characters")
        return "'" + value.replace("'", "''") + "'"
    if not math.isfinite(value):
        raise ValueError("Numbers in a query have to be finite")
    return str(value) if isinstance(value, int) else f"{value:.6f}"


class AthenaRunner:
    """Uses the workgroup's own settings for the results location and the scan limit."""

    def __init__(
        self,
        client,
        database: str = "fraudlens",
        workgroup: str = "fraudlens",
        timeout: float = 45,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.client = client
        self.database = database
        self.workgroup = workgroup
        self.timeout = timeout
        self.sleep = sleep
        self.clock = clock

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "AthenaRunner":
        import boto3

        env = os.environ if env is None else env
        client = boto3.client("athena", region_name=env.get("AWS_REGION") or "us-west-2")
        return cls(
            client,
            database=env.get("ATHENA_DATABASE") or "fraudlens",
            workgroup=env.get("ATHENA_WORKGROUP") or "fraudlens",
        )

    def run(self, query: Query) -> list[Row]:
        request = {
            "QueryString": query.sql,
            "QueryExecutionContext": {"Database": self.database},
            "WorkGroup": self.workgroup,
        }
        if query.params:
            request["ExecutionParameters"] = [literal(value) for value in query.params]
        try:
            query_id = self.client.start_query_execution(**request)["QueryExecutionId"]
            self._wait(query.name, query_id)
            return self._rows(query_id)
        except (BotoCoreError, ClientError) as error:
            # AWS errors can name the account or the role, so the details only go in the log.
            log.error("%s failed: %s", query.name, error)
            raise LookupFailed("The lookup failed, so there's no result to report.") from None

    def _wait(self, name: str, query_id: str) -> None:
        deadline = self.clock() + self.timeout
        # Most lookups take about a second, so a long pause would leave a finished one waiting.
        pause = 0.1
        while True:
            execution = self.client.get_query_execution(QueryExecutionId=query_id)["QueryExecution"]
            state = execution["Status"]["State"]
            if state == "SUCCEEDED":
                scanned = execution.get("Statistics", {}).get("DataScannedInBytes", 0)
                log.info("%s scanned %.1f MB", name, scanned / 1e6)
                return
            if state in ("FAILED", "CANCELLED"):
                # The reason can name the bucket or the account, so it only goes in the log.
                log.error("%s %s: %s", name, state, execution["Status"].get("StateChangeReason"))
                raise LookupFailed("The lookup didn't finish, so there's no result to report.")
            if self.clock() >= deadline:
                self.client.stop_query_execution(QueryExecutionId=query_id)
                raise LookupFailed("The lookup took too long and was stopped.")
            self.sleep(pause)
            pause = min(pause * 1.3, 1)

    def _rows(self, query_id: str) -> list[Row]:
        rows: list[Row] = []
        columns = None
        for page in self.client.get_paginator("get_query_results").paginate(
            QueryExecutionId=query_id
        ):
            results = page["ResultSet"]
            data = results["Rows"]
            if columns is None:
                columns = results["ResultSetMetadata"]["ColumnInfo"]
                data = data[1:]  # the first row is the column names
            for row in data:
                cells = zip(columns, row["Data"], strict=True)
                rows.append(
                    {
                        c["Name"]: _from_text(c["Type"], cell.get("VarCharValue"))
                        for c, cell in cells
                    }
                )
        return rows


def _from_text(kind: str, text: str | None) -> object:
    """Athena returns every value as text, with the type listed separately."""
    if text is None:
        return None
    if kind in ("tinyint", "smallint", "integer", "bigint"):
        return int(text)
    if kind in ("float", "real", "double", "decimal"):
        return float(text)
    if kind == "boolean":
        return text == "true"
    return text


class LocalRunner:
    """Runs the same SQL on data/prepared with DuckDB. Needs the dev extra."""

    def __init__(self, prepared_dir: Path, scores_dir: Path | None = None) -> None:
        import duckdb

        self.db = duckdb.connect()
        for table in LOCAL_TABLES:
            if not (prepared_dir / table).is_dir():
                raise FileNotFoundError(2, "No such folder", str(prepared_dir / table))
            files = literal(str(prepared_dir / table / "**" / "*.parquet"))
            month = ", hive_types = {'month': VARCHAR}" if table == "transactions" else ""
            self.db.execute(f"CREATE VIEW {table} AS SELECT * FROM read_parquet({files}{month})")
        types = {n: {"string": "VARCHAR"}.get(t, t.upper()) for n, t in SCORE_COLUMNS.items()}
        if scores_dir is not None and any(scores_dir.rglob("*.json")):
            files = literal(str(scores_dir / "**" / "*.json"))
            source = f"SELECT * FROM read_json({files}, columns = {types})"
        else:
            source = "SELECT " + ", ".join(f"NULL::{t} AS {n}" for n, t in types.items())
            source += " WHERE false"
        self.db.execute(f"CREATE VIEW scores AS {source}")

    def run(self, query: Query) -> list[Row]:
        # Fill in the literals the way Athena does, so the quoting gets tested too.
        parts = query.sql.split("?")
        values = [literal(value) for value in query.params]
        sql = parts[0] + "".join(v + p for v, p in zip(values, parts[1:], strict=True))
        cursor = self.db.cursor().execute(sql)
        names = [column[0] for column in cursor.description]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]
