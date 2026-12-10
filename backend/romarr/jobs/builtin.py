"""Built-in job kinds."""

import asyncio
from typing import Any

from romarr.jobs.registry import JobContext, job_kind
from romarr.tools import detect_tools


@job_kind("system.check_tools", "Check external tools", user_startable=True)
async def check_tools(ctx: JobContext) -> dict[str, Any]:
    await ctx.progress(0.0, "Looking for chdman and 7-Zip")
    tools = await detect_tools()
    missing = [t["name"] for t in tools if not t["available"]]
    await ctx.progress(1.0, f"Missing: {', '.join(missing)}" if missing else "All tools found")
    return {"tools": tools}


@job_kind("debug.sleep", "Test job", user_startable=True)
async def sleep_job(ctx: JobContext) -> dict[str, Any]:
    """Waits a few seconds while reporting progress. Useful to try the queue and cancelling."""
    seconds = float(ctx.payload.get("seconds", 10))
    steps = max(1, int(ctx.payload.get("steps", 10)))
    for step in range(steps):
        await ctx.progress(step / steps, f"Step {step + 1} of {steps}")
        await asyncio.sleep(seconds / steps)
    await ctx.progress(1.0, "Done")
    return {"seconds": seconds}
