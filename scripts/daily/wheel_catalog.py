"""Version-to-manifest bindings from the verified kit, never learned from the network."""
import json
from pathlib import Path
import re
import sys

import toolchain

CONFIG = Path(__file__).resolve().parents[2] / "config"


def catalog(root=CONFIG):
    primary = json.loads((root / "trial-candidates.json").read_bytes(), object_pairs_hook=toolchain.unique)["wheel"]
    versions = json.loads((root / "wheel-replays.json").read_bytes(), object_pairs_hook=toolchain.unique)
    if not isinstance(versions, dict) or primary["version"] in versions:
        raise ValueError("Invalid or duplicate replay version")
    versions[primary["version"]] = primary["manifest_sha256"]
    if (not all(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+rc[0-9]+", k)
                and isinstance(v, str) and re.fullmatch("[a-f0-9]{64}", v) for k, v in versions.items())
            or len(set(versions.values())) != len(versions)):
        raise ValueError("Invalid or duplicate Wheel manifest pin")
    return versions


def pin(version):
    versions = catalog()
    if version not in versions:
        raise ValueError("部署包未收录此版本，可选版本有 " + "、".join(sorted(versions)))
    return versions[version]


if __name__ == "__main__":
    try:
        print(pin(sys.argv[1]))
    except (IndexError, ValueError, TypeError, KeyError, OSError) as exc:
        sys.exit(str(exc))
