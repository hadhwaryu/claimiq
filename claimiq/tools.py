"""Claim-scoped read operations shared by direct invocation and local MCP."""

import argparse
import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from claimiq.domain import Store


class ClaimArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    claim_id: str = Field(min_length=1, max_length=64)


TOOL_DESCRIPTIONS = {
    "get_claim": "Read the loss facts of the selected claim.",
    "get_policy": "Read the effective dates and coverage of the selected claim's linked policy.",
    "get_claim_documents": "List supporting evidence for the selected claim.",
    "calculate_estimate": "Read the deterministic coverage checks and provisional estimate for the selected claim.",
}

FUNCTION_TOOLS = [
    {
        "type": "function",
        "name": name,
        "description": description,
        "parameters": ClaimArguments.model_json_schema(),
        "strict": True,
    }
    for name, description in TOOL_DESCRIPTIONS.items()
]


def authorize(scope, name, arguments):
    if name not in TOOL_DESCRIPTIONS:
        return {"error": "operation_not_allowed"}
    try:
        validated = ClaimArguments.model_validate(arguments)
    except ValidationError:
        return {"error": "invalid_arguments"}
    if validated.claim_id != scope:
        return {"error": "claim_access_denied"}
    return None


def claim_facts(claim):
    return {key: claim.get(key) for key in ("id", "policy_id", "loss_type", "loss_date", "estimate_cents", "description")}


def linked_policy(store, claim):
    policy_id = claim.get("policy_id")
    policy = store.policy(policy_id) if policy_id else None
    if policy is None or policy["vehicle"]["id"] != claim["vehicle_id"]:
        return None
    return policy


def business_tool(store, scope, name, arguments):
    error = authorize(scope, name, arguments)
    if error:
        return error
    claim = store.claim(scope)
    if claim is None:
        return {"error": "claim_not_found"}
    if name == "get_claim":
        return {"claim": claim_facts(claim)}
    if name == "get_policy":
        policy = linked_policy(store, claim)
        if policy is None:
            return {"error": "no_authorized_linked_policy"}
        allowed = (
            "id", "effective", "expiration", "loss_types", "exclusions",
            "required_documents", "limit_cents", "deductible_cents", "version",
        )
        return {"policy": {key: policy[key] for key in allowed if key in policy}}
    if name == "get_claim_documents":
        return {"documents": [{key: doc[key] for key in ("id", "kind", "filename")} for doc in store.documents(scope)]}
    return {"rules": store.rules(scope)}


@asynccontextmanager
async def mcp_session(store, scope):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "claimiq.mcp_server", scope],
        cwd=Path(__file__).resolve().parent.parent,
        env={"CLAIMIQ_DATA": str(store.root.resolve())},
    )
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=5)) as session:
            await session.initialize()
            discovered = {tool.name for tool in (await session.list_tools()).tools}
            if discovered != set(TOOL_DESCRIPTIONS):
                raise RuntimeError("MCP tool inventory differs from the application allowlist")
            yield session


async def invoke_mcp(session, name, arguments):
    result = await session.call_tool(name, arguments)
    if result.isError:
        return {"error": "mcp_tool_error"}
    if result.structuredContent is not None:
        return result.structuredContent
    if len(result.content) == 1 and result.content[0].type == "text":
        payload = json.loads(result.content[0].text)
        if isinstance(payload, dict):
            return payload
    return {"error": "invalid_mcp_result"}


async def run_tool(store, scope, session, name, arguments):
    error = authorize(scope, name, arguments)
    result = error if error else await invoke_mcp(session, name, arguments)
    status = "ok" if "error" not in result else result["error"]
    # Audit only approved tool names and an application-computed status. Model arguments can contain raw document text.
    audit_name = name if name in TOOL_DESCRIPTIONS else "(unrecognized)"
    store.audit(scope, "business_tool", {"name": audit_name, "status": status})
    return result, {
        "name": audit_name,
        "status": status,
        "arguments": {"claim_id": scope} if not error else {},
    }


async def smoke(claim_id):
    store = Store(Path(os.environ.get("CLAIMIQ_DATA", "data")))
    async with mcp_session(store, claim_id) as session:
        print(json.dumps(await invoke_mcp(session, "get_claim", {"claim_id": claim_id}), indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("claim_id")
    asyncio.run(smoke(parser.parse_args().claim_id))
