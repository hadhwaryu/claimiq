"""A per-claim local MCP process. Its scope comes from the application launcher."""

import argparse
import os
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from claimiq.domain import Store
from claimiq.tools import TOOL_DESCRIPTIONS, business_tool


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scope")
    scope = parser.parse_args().scope
    store = Store(Path(os.environ["CLAIMIQ_DATA"]))
    server = FastMCP("ClaimIQ local insurance services")

    @server.tool(description=TOOL_DESCRIPTIONS["get_claim"])
    def get_claim(claim_id: str) -> dict:
        return business_tool(store, scope, "get_claim", {"claim_id": claim_id})

    @server.tool(description=TOOL_DESCRIPTIONS["get_policy"])
    def get_policy(claim_id: str) -> dict:
        return business_tool(store, scope, "get_policy", {"claim_id": claim_id})

    @server.tool(description=TOOL_DESCRIPTIONS["get_claim_documents"])
    def get_claim_documents(claim_id: str) -> dict:
        return business_tool(store, scope, "get_claim_documents", {"claim_id": claim_id})

    @server.tool(description=TOOL_DESCRIPTIONS["calculate_estimate"])
    def calculate_estimate(claim_id: str) -> dict:
        return business_tool(store, scope, "calculate_estimate", {"claim_id": claim_id})

    server.run(transport="stdio")


if __name__ == "__main__":
    main()
