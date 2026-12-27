"""Run every lookup tool once against real tables, to show that the setup works."""

import json

from mcp import Client
from mcp.server.mcpserver import MCPServer


async def run_checks(server: MCPServer) -> int:
    failed = 0
    async with Client(server) as client:

        async def call(tool: str, **inputs: object) -> dict:
            nonlocal failed
            result = await client.call_tool(tool, inputs)
            if result.is_error:
                failed += 1
                print(f"FAILED  {tool}: {result.content[0].text}")
                return {}
            data = result.structured_content
            print(f"ok      {tool}: {_short(data)}")
            return data

        months = await call("fraud_totals", group_by="month", order_by="group", limit=50)
        for group in months.get("groups", []):
            print(f"          {group['group_name']}  {group['transactions']:>8,} transactions")

        # Start from a recent online purchase, since those have an IP address and a device.
        found = await call("search_transactions", is_online=True, start_date="2020-12-01", limit=1)
        if not found.get("transactions"):
            print("Stopped: there were no December transactions to test the other tools with.")
            return 1
        one = found["transactions"][0]
        await call("get_transaction", transaction_id=one["transaction_id"])
        await call("get_score", transaction_id=one["transaction_id"])
        await call("find_similar_transactions", transaction_id=one["transaction_id"], limit=3)
        await call("get_customer_history", customer_id=one["customer_id"])
        await call("find_customers_sharing", device_id=one["device_id"])
        await call("find_customers_sharing", ip_address=one["ip_address"])
        await call("demographic_totals", group_by="age_range")
        await call("find_customer_id", name="Nobody By This Name")
    print("Every tool worked." if not failed else f"{failed} failed.")
    return 1 if failed else 0


def _short(data: dict) -> str:
    text = json.dumps({k: len(v) if isinstance(v, list) else v for k, v in data.items()})
    return text if len(text) <= 160 else text[:157] + "..."
