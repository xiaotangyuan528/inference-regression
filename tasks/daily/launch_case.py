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
    case = json.loads(Path(profile).read_text())
    transfer = json.loads(transfer)
    if "kv_ns_ids" in case or (case.get("weight_format") and case["connector"] == "ucm"):
        # Preserve the exact file passed to each launch; restart regenerates ucm.yaml.
        cfg = transfer["kv_connector_extra_config"]
        original = session / "ucm.yaml"
        if Path(cfg["UCM_CONFIG_FILE"]) != original:
            raise ValueError("Unexpected UCM config file")
        saved = session / f"{phase}-ucm.yaml"
        saved.write_bytes(original.read_bytes())
        cfg["UCM_CONFIG_FILE"] = str(saved)
    args = command(case, session, port, transfer, os.environ)
    (session / f"{phase}-argv.json").write_text(json.dumps(args, indent=2))
    os.execvp(args[0], args)
