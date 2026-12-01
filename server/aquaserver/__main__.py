"""Start the server:  python -m aquaserver  [--config config.toml]"""

from __future__ import annotations

import argparse
import logging
import sys

import uvicorn

from .api import create_app
from .config import ConfigError, load_config
from .services import build_services

log = logging.getLogger("aquaserver")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m aquaserver",
                                     description="Laptop server for the nursery tank PoC.")
    parser.add_argument("--config", default="config.toml", help="settings file (default: config.toml)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, datefmt="%H:%M:%S",
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"Config problem: {exc}", file=sys.stderr)
        return 2

    services = build_services(cfg)
    if services.users.count() == 0:
        log.warning('No users yet. Add one with: python -m aquaserver.manage add-user '
                    '--email you@example.com --name "Your Name" --role operator')
    app = create_app(services)
    services.start()
    log.info("API on port %s. Interactive docs: http://localhost:%s/docs",
             cfg.server.port, cfg.server.port)
    try:
        uvicorn.run(app, host=cfg.server.host, port=cfg.server.port,
                    log_level="info", access_log=cfg.server.access_log)
    finally:
        services.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
