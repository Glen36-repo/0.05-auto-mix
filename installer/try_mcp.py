"""Ask the installed app's Claude tools a question, the way Claude would."""

import asyncio
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def go(exe: str, port: str) -> None:
    async with stdio_client(StdioServerParameters(command=exe, args=["mcp", "--port", port])) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        names = [t.name for t in (await s.list_tools()).tools]
        answer = str(await s.call_tool("get_mix", {}))
        assert "get_mix" in names and "STEW" in answer, answer[:500]
        print("Claude's tools answer:", ", ".join(names))


asyncio.run(asyncio.wait_for(go(*sys.argv[1:3]), 40))
