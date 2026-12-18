"""Build one engine invocation inside the daily Docker runtime."""
import json
import os
import sys
from pathlib import Path

import connector_adapters as connectors
from connector_adapters import configure_mooncake
from engine_adapters import ENGINES, engine_args


def command(case, session, port, transfer, env):
    engine = ENGINES.get(case["engine"])
    if engine is None:
        raise ValueError("Unsupported engine")
    connectors.prepare(case, session, env)
    address = ["--host", "127.0.0.1", "--port", port]
    return engine.command(case, session, address, transfer, env)


if __name__ == "__main__":
    profile, folder, port, transfer, phase = sys.argv[1:]
    session = Path(folder)
    args = command(json.loads(Path(profile).read_text()), session, port, json.loads(transfer), os.environ)
    (session / f"{phase}-argv.json").write_text(json.dumps(args, indent=2))
    os.execvp(args[0], args)
