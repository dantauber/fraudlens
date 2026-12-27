"""The preset queries. Claude picks a tool and fills in the filters, and never writes SQL.

Every piece of SQL here is fixed text. Anything from the caller goes in as a ? value, or picks an
entry from GROUPS or ORDERS. The SQL sticks to what Athena and DuckDB both understand, so the
tests can run it offline.
"""

import datetime as dt
from dataclasses import dataclass

from fraudlens.lookup.runner import Query, Value

MAX_ROWS = 50
# Groups with fewer customers than this are left out of the age and gender totals.
MIN_GROUP_CUSTOMERS = 20

LABEL = "CASE t.is_fraud WHEN 1 THEN 'fraud' WHEN 0 THEN 'not fraud' ELSE 'not known yet' END"

COLUMNS = f"""t.transaction_id,
    CAST(t.transacted_at AS varchar) AS transacted_at,
    t.customer_id,
    t.merchant,
    t.category,
    round(t.amount, 2) AS amount,
    t.is_online,
    round(CAST(t.distance_from_home_km AS double), 1) AS distance_from_home_km,
    t.home_city AS customer_home_city,
    t.home_state AS customer_home_state,
    t.ip_address,
    t.device_id,
    {LABEL} AS known_outcome"""

# Counts over every match, not just the rows that come back.
MATCH_TOTALS = """count(*) OVER () AS total_matches,
    count(CASE WHEN t.is_fraud = 1 THEN 1 END) OVER () AS total_known_fraud,
    count(CASE WHEN t.is_fraud = 0 THEN 1 END) OVER () AS total_known_not_fraud,
    count(CASE WHEN t.is_fraud IS NULL THEN 1 END) OVER () AS total_not_known_yet"""

# 100e0 keeps this a floating point division. With 100.0, Athena rounds it to one decimal place.
FRAUD_RATE = "round(100e0 * count(CASE WHEN t.is_fraud = 1 THEN 1 END) / count(*), 3)"

GROUPS = {
    "home_city": "t.home_city || ', ' || t.home_state",
    "home_state": "t.home_state",
    "merchant": "t.merchant",
    "category": "t.category",
    "month": "t.month",
    "hour_of_day": "lpad(CAST(hour(t.transacted_at) AS varchar), 2, '0')",
    "online_or_in_store": "CASE WHEN t.is_online THEN 'online' ELSE 'in store' END",
}
ORDERS = {
    "fraud_rate": "fraud_rate_percent DESC",
    "fraud_count": "known_fraud DESC",
    "transactions": "transactions DESC",
    "group": "group_name",
}
DEMOGRAPHIC_GROUPS = {
    "age_range": ("d.age_range",),
    "gender": ("d.gender",),
    "age_range_and_gender": ("d.age_range", "d.gender"),
}


@dataclass(frozen=True)
class Filters:
    customer_id: str | None = None
    home_city: str | None = None
    home_state: str | None = None
    merchant: str | None = None
    category: str | None = None
    is_online: bool | None = None
    min_amount: float | None = None
    max_amount: float | None = None
    start_date: dt.date | None = None
    end_date: dt.date | None = None  # included
    outcome: str | None = None  # "fraud" or "not_fraud"

    def where(self) -> tuple[list[str], list[Value]]:
        checks: list[tuple[str, Value | None]] = [
            ("t.customer_id = ?", self.customer_id),
            ("lower(t.home_city) = lower(?)", self.home_city),
            ("t.home_state = upper(?)", self.home_state),
            ("lower(t.merchant) = lower(?)", self.merchant),
            ("t.category = ?", self.category),
            ("t.amount >= ?", self.min_amount),
            ("t.amount <= ?", self.max_amount),
        ]
        sql = [text for text, value in checks if value is not None]
        params = [value for _, value in checks if value is not None]
        # The month checks let Athena skip the files it doesn't need.
        if self.start_date is not None:
            sql += ["t.month >= ?", "t.transacted_at >= CAST(? AS timestamp)"]
            params += [f"{self.start_date:%Y-%m}", f"{self.start_date} 00:00:00"]
        if self.end_date is not None:
            after = self.end_date + dt.timedelta(days=1)
            sql += ["t.month <= ?", "t.transacted_at < CAST(? AS timestamp)"]
            params += [f"{self.end_date:%Y-%m}", f"{after} 00:00:00"]
        if self.is_online is not None:
            sql.append("t.is_online" if self.is_online else "NOT t.is_online")
        if self.outcome is not None:
            sql.append("t.is_fraud = 1" if self.outcome == "fraud" else "t.is_fraud = 0")
        return sql, params


def transaction(transaction_id: str) -> Query:
    return Query(
        "transaction",
        f"SELECT {COLUMNS}\nFROM transactions t\nWHERE t.transaction_id = ?",
        (transaction_id,),
    )


def latest_score(transaction_id: str) -> Query:
    """The newest saved result. Scoring a transaction again adds a file instead of replacing it."""
    sql = """SELECT s.transaction_id,
    s.customer_id,
    s.scored_at,
    s.decision,
    s.score,
    s.model_decision,
    s.model_available,
    s.reasons,
    s.cutoffs,
    count(*) OVER () AS times_scored
FROM scores s
WHERE s.transaction_id = ?
ORDER BY s.scored_at DESC
LIMIT 1"""
    return Query("latest_score", sql, (transaction_id,))


def similar(transaction_id: str, percent: int, limit: int) -> Query:
    """Earlier transactions with the same category and channel and a close amount."""
    sql = f"""WITH this_one AS (
    SELECT transacted_at, category, is_online, amount
    FROM transactions
    WHERE transaction_id = ?
)
SELECT {COLUMNS},
    {MATCH_TOTALS}
FROM transactions t
JOIN this_one o ON t.category = o.category AND t.is_online = o.is_online
WHERE t.transacted_at < o.transacted_at
    AND abs(t.amount - o.amount) <= o.amount * ? / 100e0
ORDER BY abs(t.amount - o.amount), t.transacted_at DESC, t.transaction_id
LIMIT {_rows(limit)}"""
    return Query("similar_transactions", sql, (transaction_id, percent))


def search(filters: Filters, limit: int) -> Query:
    where, params = filters.where()
    sql = f"""SELECT {COLUMNS},
    {MATCH_TOTALS}
FROM transactions t
{_where(where)}
ORDER BY t.transacted_at DESC, t.transaction_id
LIMIT {_rows(limit)}"""
    return Query("transaction_search", sql, tuple(params))


def customer_summary(customer_id: str, end_date: dt.date | None) -> Query:
    where, params = Filters(customer_id=customer_id, end_date=end_date).where()
    sql = f"""SELECT t.category,
    count(*) AS transactions,
    round(sum(t.amount), 2) AS total_amount,
    round(avg(t.amount), 2) AS average_amount,
    round(max(t.amount), 2) AS largest_amount,
    count(CASE WHEN t.is_fraud = 1 THEN 1 END) AS known_fraud,
    count(CASE WHEN t.is_fraud IS NULL THEN 1 END) AS outcome_not_known_yet,
    CAST(min(t.transacted_at) AS varchar) AS first_transaction,
    CAST(max(t.transacted_at) AS varchar) AS last_transaction
FROM transactions t
{_where(where)}
GROUP BY t.category
ORDER BY transactions DESC, t.category"""
    return Query("customer_summary", sql, tuple(params))


def sharing(column: str, value: str, limit: int) -> Query:
    """Customers who used an IP address or a device."""
    if column not in ("ip_address", "device_id"):
        raise ValueError(f"Can't look up customers by {column}")
    sql = f"""SELECT t.customer_id,
    count(*) AS transactions,
    count(CASE WHEN t.is_fraud = 1 THEN 1 END) AS known_fraud,
    count(CASE WHEN t.is_fraud IS NULL THEN 1 END) AS outcome_not_known_yet,
    round(sum(t.amount), 2) AS total_amount,
    CAST(min(t.transacted_at) AS varchar) AS first_used,
    CAST(max(t.transacted_at) AS varchar) AS last_used,
    count(*) OVER () AS total_matches
FROM transactions t
WHERE t.{column} = ?
GROUP BY t.customer_id
ORDER BY transactions DESC, t.customer_id
LIMIT {_rows(limit)}"""
    return Query(f"customers_by_{column}", sql, (value,))


def fraud_totals(
    group_by: str, filters: Filters, min_transactions: int, order_by: str, limit: int
) -> Query:
    where, params = filters.where()
    group = GROUPS[group_by]
    sql = f"""SELECT {group} AS group_name,
    count(*) AS transactions,
    count(DISTINCT t.customer_id) AS customers,
    count(CASE WHEN t.is_fraud = 1 THEN 1 END) AS known_fraud,
    {FRAUD_RATE} AS fraud_rate_percent,
    round(avg(t.amount), 2) AS average_amount,
    count(*) OVER () AS total_matches
FROM transactions t
{_where([*where, "t.is_fraud IS NOT NULL"])}
GROUP BY {group}
HAVING count(*) >= ?
ORDER BY {ORDERS[order_by]}, group_name
LIMIT {_rows(limit)}"""
    return Query("fraud_totals", sql, (*params, min_transactions))


def demographic_totals(group_by: str, category: str | None) -> Query:
    """The only query that reads the demographics table.

    It takes no customer, city, or date, since narrow filters could single someone out. Small
    groups are dropped in the SQL, so they never leave Athena.
    """
    columns = DEMOGRAPHIC_GROUPS[group_by]
    where, params = Filters(category=category).where()
    sql = f"""SELECT {", ".join(columns)},
    count(DISTINCT t.customer_id) AS customers,
    count(*) AS transactions,
    count(CASE WHEN t.is_fraud = 1 THEN 1 END) AS known_fraud,
    {FRAUD_RATE} AS fraud_rate_percent,
    round(avg(t.amount), 2) AS average_amount
FROM transactions t
JOIN demographics d ON d.customer_id = t.customer_id
{_where([*where, "t.is_fraud IS NOT NULL"])}
GROUP BY {", ".join(columns)}
HAVING count(DISTINCT t.customer_id) >= {MIN_GROUP_CUSTOMERS}
ORDER BY {", ".join(columns)}"""
    return Query("demographic_totals", sql, tuple(params))


def customer_by_name(name: str, home_city: str | None) -> Query:
    """The only query that reads names. It returns IDs, never the name itself."""
    city = " AND lower(c.home_city) = lower(?)" if home_city is not None else ""
    params = (name,) if home_city is None else (name, home_city)
    sql = f"""SELECT c.customer_id
FROM customers c
WHERE lower(c.name) = lower(?){city}
ORDER BY c.customer_id
LIMIT {MAX_ROWS}"""
    return Query("customer_by_name", sql, params)


def _where(checks: list[str]) -> str:
    return "WHERE " + "\n    AND ".join(checks) if checks else ""


def _rows(limit: int) -> int:
    """LIMIT goes in the SQL as a number, so make sure it is one."""
    return max(1, min(int(limit), MAX_ROWS))
