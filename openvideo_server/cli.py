"""Command-line entry point."""

import logging
from pathlib import Path

import click
import uvicorn

from openvideo_server.config import load_config
from openvideo_server.main import create_app


@click.command()
@click.option(
    "--config",
    "config_path",
    required=True,
    type=click.Path(path_type=Path, exists=True, dir_okay=False, readable=True),
    help="Path to the YAML configuration file",
)
def main(config_path: Path) -> None:
    """Load configuration and start the OpenVideo ASGI server."""
    logging.basicConfig(
        level=logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("openvideo_server").setLevel(logging.INFO)
    config = load_config(config_path)
    uvicorn.run(
        create_app(
            config,
            config_path=config_path,
            enable_local_discovery=config.network.local_discovery,
        ),
        host=config.server.bind_address,
        port=config.server.port,
    )
