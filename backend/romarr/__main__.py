import argparse
import asyncio
import logging

import uvicorn

from romarr.config import get_config
from romarr.db import get_engine
from romarr.logging_setup import setup_logging
from romarr.main import create_app
from romarr.migrate import migrate
from romarr.worker import Worker

log = logging.getLogger("romarr")


async def _serve() -> None:
    config = get_config()
    server = uvicorn.Server(
        uvicorn.Config(create_app(), host=config.host, port=config.port, log_config=None)
    )
    stop = asyncio.Event()
    worker = asyncio.create_task(Worker().run(stop))
    try:
        await server.serve()
    finally:
        stop.set()
        await worker
        await get_engine().dispose()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="romarr")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run", help="Migrate the database, then start the web server and worker")
    commands.add_parser("migrate", help="Upgrade the database schema and exit")
    args = parser.parse_args(argv)

    setup_logging()
    migrate()
    if args.command == "run":
        log.info("Starting romArr on port %d", get_config().port)
        asyncio.run(_serve())


if __name__ == "__main__":
    main()
