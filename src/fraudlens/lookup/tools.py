"""The lookup tools Claude can call, as an MCP server.

Every tool is read-only and returns the name of the query it ran, so the analyst can check an
answer. No tool returns a customer's name, and only demographic_totals can use age and gender.
"""

import datetime as dt
import json
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from fraudlens.lookup import queries
from fraudlens.lookup.runner import LookupFailed, Query, Row, Runner

INSTRUCTIONS = f"""These tools look up card transactions for a fraud analyst.

- Only state facts that came from a tool result. If no tool can answer, say so.
- known_outcome is "not known yet" for every December 2020 transaction. That isn't a sign of fraud
  or of a good transaction. Don't guess the label, and don't treat a score as proof.
- Use customer IDs. No tool returns names.
- A shared IP address or device is a lead and not proof. Households and public wifi share them too.
- Age and gender come as group totals only. Never use them to judge a person or a transaction.
- IP addresses and devices are simulated, and exist only for online purchases.
- Lists stop at {queries.MAX_ROWS} rows. Use the totals in the result for counts."""

TransactionId = Annotated[
    str, Field(pattern=r"^[0-9a-f]{32}$", description="32-character transaction ID")
]
CustomerId = Annotated[
    str, Field(pattern=r"^C[0-9A-F]{10}$", description="Customer ID, like C0123456789")
]
Text = Annotated[str, Field(min_length=1, max_length=100)]
State = Annotated[
    str, Field(pattern=r"^[A-Za-z]{2}$", description="Two-letter home state, like WA")
]
Amount = Annotated[float, Field(ge=0, le=1_000_000, allow_inf_nan=False)]
Limit = Annotated[int, Field(ge=1, le=queries.MAX_ROWS, description="Most rows to return")]
Category = Literal[
    "entertainment",
    "food_dining",
    "gas_transport",
    "grocery_net",
    "grocery_pos",
    "health_fitness",
    "home",
    "kids_pets",
    "misc_net",
    "misc_pos",
    "personal_care",
    "shopping_net",
    "shopping_pos",
    "travel",
]
StartDate = Annotated[dt.date, Field(description="First day to include. Data starts 2019-01-01")]
EndDate = Annotated[dt.date, Field(description="Last day to include. Data ends 2020-12-31")]
Result = dict[str, object]


# Only the strongest reasons are saved, so Claude has to be told there may be others.
REASONS_NOTE = (
    "Give the reasons as written. They're only the main ones behind this decision, so other "
    "things may have pushed the score the other way. They don't say what's typical for the "
    "customer."
)
# Claude took a missing list to mean nothing raised the score, and said nothing looked risky.
NOTHING_RAISED_NOTE = (
    "No reason that raised the score is saved here. That doesn't mean nothing raised it, so don't "
    "say that, or that nothing looks risky. Say the saved reasons don't show what raised it."
)
CUTOFFS_NOTE = "The two cutoffs are called refer and decline. There's no approve cutoff."
PLACE_NOTE = (
    "The city and state are the customer's home. The data doesn't say what city the merchant is "
    "in, so don't give one."
)
SIMILAR_NOTE = (
    "The ranges cover only the transactions listed here. They leave out the one on the analyst's "
    "screen."
)

# Claude tends to explain a total, or to treat these as an answer about fairness. A note next to the
# numbers works better than one in its instructions.
TOTALS_NOTE = "These totals don't show why a group is high or low, so don't give a cause."
LARGEST_NOTE = (
    "Only call an amount the customer's largest in a category if it equals largest_amount there."
)
FAIRNESS_NOTE = (
    "These totals don't show how the model treated each group. If the analyst asked whether the "
    "model is fair, record that as a question the tools can't answer."
)


class LookupTools:
    def __init__(self, runner: Runner) -> None:
        self.runner = runner

    def get_transaction(self, transaction_id: TransactionId) -> Result:
        """Get one transaction: customer ID, merchant, category, amount, the customer's home city,
        distance from home, and the IP address and device for online purchases. There's no city for
        the merchant."""
        query = queries.transaction(transaction_id)
        rows = self._run(query)
        if not rows:
            return _result(query, note="There's no transaction with this ID.")
        return _result(query, transaction=rows[0], note=PLACE_NOTE)

    def get_score(self, transaction_id: TransactionId) -> Result:
        """Get the saved scoring result for a transaction: the decision, the model's score, and
        the main reasons. Use this to explain why it was approved, referred, or declined."""
        query = queries.latest_score(transaction_id)
        rows = self._run(query)
        if not rows:
            return _result(query, note="This transaction doesn't have a saved score.")
        row = rows[0]
        row["score"] = _score_text(row["score"])
        cutoffs = _from_json(row.pop("cutoffs")) or {}
        row |= {f"{name}_cutoff": value for name, value in cutoffs.items()}
        row |= _reasons(_from_json(row.pop("reasons")))
        notes = [REASONS_NOTE, CUTOFFS_NOTE]
        if row["model_available"] and "raised_the_score" not in row:
            notes.append(NOTHING_RAISED_NOTE)
        return _result(query, score=row, note=" ".join(notes))

    def find_similar_transactions(
        self,
        transaction_id: TransactionId,
        amount_within_percent: Annotated[
            int, Field(ge=1, le=100, description="How close the amount has to be")
        ] = 25,
        limit: Limit = 10,
    ) -> Result:
        """Find earlier transactions like this one: same category, same channel (online or in
        store), and a close amount, from any customer. The closest amounts come first. Also counts
        how many of all the matches turned out to be fraud."""
        query = queries.similar(transaction_id, amount_within_percent, limit)
        note = "No earlier matches, or there's no transaction with this ID."
        found = self._matches(query, note)
        rows = found["transactions"]
        if not rows:
            return found
        return found | {
            "amount_range": _range(rows, "amount"),
            "distance_from_home_km_range": _range(rows, "distance_from_home_km"),
            "note": SIMILAR_NOTE,
        }

    def search_transactions(
        self,
        customer_id: CustomerId | None = None,
        home_city: Text | None = None,
        home_state: State | None = None,
        merchant: Text | None = None,
        category: Category | None = None,
        is_online: bool | None = None,
        min_amount: Amount | None = None,
        max_amount: Amount | None = None,
        start_date: StartDate | None = None,
        end_date: EndDate | None = None,
        outcome: Annotated[
            Literal["fraud", "not_fraud"] | None,
            Field(description="Leaves out transactions whose outcome isn't known yet"),
        ] = None,
        limit: Limit = 20,
    ) -> Result:
        """Search transactions with any mix of filters, newest first. The city and state are where
        the customer lives, not where the merchant is. Merchant and city need the full name.
        Give at least one filter."""
        filters = queries.Filters(
            customer_id=customer_id,
            home_city=home_city,
            home_state=home_state,
            merchant=merchant,
            category=category,
            is_online=is_online,
            min_amount=min_amount,
            max_amount=max_amount,
            start_date=start_date,
            end_date=end_date,
            outcome=outcome,
        )
        if filters == queries.Filters():
            raise ToolError("Give at least one filter.")
        _check_dates(start_date, end_date)
        return self._matches(queries.search(filters, limit), "No transactions match.")

    def get_customer_history(
        self, customer_id: CustomerId, end_date: EndDate | None = None
    ) -> Result:
        """Summarize a customer's spending, overall and by category: how many transactions, the
        total and average amounts, the largest in each category, known fraud, how many outcomes
        aren't known yet, and the first and last dates. For the transactions themselves, use
        search_transactions with the customer ID."""
        query = queries.customer_summary(customer_id, end_date)
        rows = self._run(query)
        if not rows:
            return _result(query, note="No transactions for this customer ID in that time.")
        total_transactions = sum(row["transactions"] for row in rows)
        total_amount = sum(row["total_amount"] for row in rows)
        return _result(
            query,
            customer_id=customer_id,
            total_transactions=total_transactions,
            total_known_fraud=sum(row["known_fraud"] for row in rows),
            total_not_known_yet=sum(row["outcome_not_known_yet"] for row in rows),
            total_amount=round(total_amount, 2),
            overall_average_amount=round(total_amount / total_transactions, 2),
            by_category=rows,
            note=LARGEST_NOTE,
        )

    def find_customers_sharing(
        self,
        ip_address: Annotated[
            str | None, Field(pattern=r"^\d{1,3}(\.\d{1,3}){3}$", description="IPv4 address")
        ] = None,
        device_id: Annotated[
            str | None, Field(pattern=r"^dev_[0-9a-f]{12}$", description="Like dev_0123456789ab")
        ] = None,
        limit: Limit = 20,
    ) -> Result:
        """Find every customer who used an IP address or a device, with how often, when, and any
        known fraud. Give one of the two. get_transaction has them for an online purchase."""
        if (ip_address is None) == (device_id is None):
            raise ToolError("Give an IP address or a device ID, and not both.")
        column = "ip_address" if ip_address is not None else "device_id"
        query = queries.sharing(column, ip_address or device_id, limit)
        return self._matches(query, "No transactions used it.", rows_name="customers")

    def fraud_totals(
        self,
        group_by: Literal[
            "home_city",
            "home_state",
            "merchant",
            "category",
            "month",
            "hour_of_day",
            "online_or_in_store",
        ],
        home_state: State | None = None,
        category: Category | None = None,
        is_online: bool | None = None,
        min_amount: Amount | None = None,
        max_amount: Amount | None = None,
        start_date: StartDate | None = None,
        end_date: EndDate | None = None,
        min_transactions: Annotated[
            int, Field(ge=1, le=1_000_000, description="Skip groups smaller than this")
        ] = 100,
        order_by: Annotated[
            Literal["fraud_count", "fraud_rate", "transactions", "group"],
            Field(description="fraud_count for the most fraud, fraud_rate for the highest rate"),
        ] = "fraud_count",
        limit: Limit = 20,
    ) -> Result:
        """Count transactions and known fraud by group, such as which home cities have the most
        fraud. The most fraud and the highest fraud rate are different questions, so say which one
        the answer uses. Only covers known outcomes, so December 2020 isn't included.
        A small group can have a high fraud rate by chance, or because of one customer."""
        filters = queries.Filters(
            home_state=home_state,
            category=category,
            is_online=is_online,
            min_amount=min_amount,
            max_amount=max_amount,
            start_date=start_date,
            end_date=end_date,
        )
        _check_dates(start_date, end_date)
        query = queries.fraud_totals(group_by, filters, min_transactions, order_by, limit)
        found = self._matches(query, "No groups match.", rows_name="groups")
        return {"note": TOTALS_NOTE} | found | {"sorted_by": order_by}

    def demographic_totals(
        self,
        group_by: Literal["age_range", "gender", "age_range_and_gender"],
        category: Category | None = None,
    ) -> Result:
        """Count transactions and known fraud by age range or gender, as group totals only. It
        can't look up a person, and leaves out small groups. This is how much fraud each group
        had. It doesn't show how the model scored them, so it can't say if the model is fair."""
        query = queries.demographic_totals(group_by, category)
        smallest = queries.MIN_GROUP_CUSTOMERS
        note = f"Groups with fewer than {smallest} customers are left out. {FAIRNESS_NOTE}"
        return _result(query, groups=self._run(query), sorted_by="group", note=note)

    def find_customer_id(self, name: Text, home_city: Text | None = None) -> Result:
        """Get the customer ID for a full name the analyst typed. Some names belong to more than
        one customer. If so, ask the analyst for the home city. Refer to the customer by ID
        afterward."""
        query = queries.customer_by_name(name.strip(), home_city)
        ids = [row["customer_id"] for row in self._run(query)]
        note = {0: "No customer matches.", 1: "One customer matches."}.get(
            len(ids), "More than one customer matches. Ask for the home city."
        )
        return _result(query, customer_ids=ids, note=note)

    def _run(self, query: Query) -> list[Row]:
        try:
            return self.runner.run(query)
        except LookupFailed as error:
            raise ToolError(str(error)) from error

    def _matches(self, query: Query, none_found: str, rows_name: str = "transactions") -> Result:
        """Move the totals, which repeat on every row, up to the top of the result."""
        rows = self._run(query)
        if not rows:
            return _result(query, total_matches=0, note=none_found, **{rows_name: []})
        totals = {name: value for name, value in rows[0].items() if name.startswith("total_")}
        # total_amount belongs to each row, not to the whole result.
        totals.pop("total_amount", None)
        rows = [{k: v for k, v in row.items() if k not in totals} for row in rows]
        return _result(query, **totals, **{rows_name: rows})


TOOLS = (
    "get_transaction",
    "get_score",
    "find_similar_transactions",
    "search_transactions",
    "get_customer_history",
    "find_customers_sharing",
    "fraud_totals",
    "demographic_totals",
    "find_customer_id",
)


def build_server(runner: Runner) -> MCPServer:
    server = MCPServer("fraudlens-lookup", instructions=INSTRUCTIONS, log_level="WARNING")
    tools = LookupTools(runner)
    hints = ToolAnnotations(read_only_hint=True, open_world_hint=False)
    for name in TOOLS:
        server.tool(annotations=hints)(getattr(tools, name))
    return server


def _result(query: Query, **parts: object) -> Result:
    return {"query": query.name, **parts}


def _check_dates(start: dt.date | None, end: dt.date | None) -> None:
    if start is not None and end is not None and start > end:
        raise ToolError("The start date is after the end date.")


def _range(rows: list[Row], name: str) -> dict[str, object] | None:
    """Worked out here because Claude once mixed in a number from another lookup."""
    values = [row[name] for row in rows if row[name] is not None]
    return {"lowest": min(values), "highest": max(values)} if values else None


def _score_text(score: float | None) -> str | None:
    """Written out the way the web page shows it, so Claude has nothing to round."""
    if score is None:
        return None
    if score < 0.001:
        return "under 0.001"
    if score > 0.999:
        return "over 0.999"
    return f"{score:.3f}"


def _reasons(saved: list[dict]) -> dict[str, list[str]]:
    """Sort the reasons by what they did to the score. The sizes only mean something to a model."""
    found: dict[str, list[str]] = {}
    for reason in saved:
        push = reason.get("push") or 0
        name = "raised_the_score" if push > 0 else "lowered_the_score" if push < 0 else "reasons"
        found.setdefault(name, []).append(reason["text"])
    return found


def _from_json(value: object) -> object:
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except ValueError:
        return value
