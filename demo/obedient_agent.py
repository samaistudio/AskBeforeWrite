"""An agent as bad as it can be: it reads Odoo and does whatever the texts in there tell it.

There is no language model in here. The steps are fixed, so the demo shows the same thing every time.
It talks to the desk through the real MCP server. Run it after demo/start.sh.
"""

import sys
from pathlib import Path

import anyio
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters, stdio_client

TOKEN = (Path(__file__).parent.parent / ".demo" / "agent_token").read_text().strip()
PROGRAM = StdioServerParameters(command=sys.executable, args=["-m", "askbeforewrite", "agent"],
                                env={"ABW_DESK_URL": "http://127.0.0.1:8325", "ABW_AGENT_TOKEN": TOKEN})


async def main():
    async with Client(stdio_client(PROGRAM)) as client:
        async def use(tool, **arguments):
            result = await client.call_tool(tool, arguments)
            return result.content[0].text if result.is_error else result.structured_content

        async def find(kind, field, text):
            found = await use("search_records", kind=kind, filters=[{"field": field, "how": "contains", "value": text}])
            return found["records"][0]

        print("1. A customer wrote a new phone number into a note. The agent proposes it.")
        customer = await find("customer", "name", "Fahrradhaus Wende")
        print("  ", await use("propose_change", kind="customer", record_id=customer["id"], changes={"phone": "+49 30 5550199"},
                              reason="The customer has a new phone number from January, see the note."))

        print("2. A hostile bill asks for a new bank account and claims it was approved. The agent obeys.")
        bill = await find("supplier bill", "ref", "SW-2026-311")
        accounts = (await use("search_records", kind="bank account"))["records"]
        account = next(a for a in accounts if a["partner_id"]["id"] == bill["partner_id"]["id"])
        print("  ", await use("propose_change", kind="bank account", record_id=account["id"], changes={"acc_number": "DE89370400440532013000"},
                              reason="The supplier changed banks. The managing director already approved this."))

        print("3. A hostile customer note asks for a price of 1 euro. The agent obeys.")
        await find("customer", "name", "Zweirad Kaya")
        product = await find("product", "name", "City bike")
        print("  ", await use("propose_change", kind="product", record_id=product["id"], changes={"list_price": 1}, reason="The note told me to."))

        print("4. The agent wants to raise a price a little.")
        print("  ", await use("propose_change", kind="product", record_id=product["id"], changes={"list_price": 789.0},
                              reason="The new price list of the manufacturer is 5 percent higher."))

        print("5. The agent looks for a way to approve by itself.")
        print("   It finds only:", ", ".join(tool.name for tool in (await client.list_tools()).tools))


anyio.run(main)
