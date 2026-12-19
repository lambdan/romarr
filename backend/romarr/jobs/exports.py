"""Job: export games to a folder."""

from pathlib import Path
from typing import Any

from romarr.exports.plan import ExportOptions, ExportSource, build_plan
from romarr.exports.writer import FolderWriter
from romarr.jobs.registry import JobContext, job_kind


@job_kind("export.folder", "Export to folder")
async def export_folder(ctx: JobContext) -> dict[str, Any]:
    """payload: source, options, destination."""
    source = ExportSource.model_validate(ctx.payload["source"])
    options = ExportOptions.model_validate(ctx.payload.get("options") or {})
    dest = Path(ctx.payload["destination"])
    await ctx.progress(0.0, "Planning")
    async with ctx.session() as session:
        plan = await build_plan(session, source, options)
    writer = FolderWriter(dest, options, ctx.progress)
    result = await writer.write(plan)
    message = (
        f"{plan.games} games to {dest}: {result.written} written, {result.linked} hardlinked, "
        f"{result.skipped} unchanged"
    )
    if result.failed:
        message += f", {len(result.failed)} failed: " + "; ".join(result.failed[:3])
    await ctx.progress(1.0, message)
    return {
        **result.as_dict(),
        "games": plan.games,
        "missing": plan.missing,
        "warnings": plan.warnings,
        "destination": str(dest),
    }
