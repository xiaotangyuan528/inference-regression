"""One reviewed version lock for Linux ARM64 kits, Docker layers and dependency probes."""
import json
from pathlib import Path
import re
import sys

LOCK = Path(__file__).with_name("toolchain.json")


def unique(items):
    result = dict(items)
    if len(items) != len(result):
        raise ValueError("Duplicate toolchain field")
    return result


def read(path=LOCK):
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    if not isinstance(data, dict) or set(data) != {"node", "dsh", "wrapt"}:
        raise ValueError("Expected Node, DSH and wrapt pins")
    result = {}
    for name, entry in data.items():
        fields = {"version", "sha256"}
        if name == "wrapt":
            fields.add("download_path")
        if (not isinstance(entry, dict) or set(entry) != fields
                or not all(isinstance(v, str) for v in entry.values())
                or not re.fullmatch("[a-f0-9]{64}", entry["sha256"])):
            raise ValueError("Invalid toolchain pin for " + name)
        version = entry["version"]
        pattern = (r"v" if name == "node" else "") + r"[0-9]+\.[0-9]+\.[0-9]+"
        if name == "dsh":
            pattern += r"(?:-rc\.[0-9]+)?"
        if not re.fullmatch(pattern, version):
            raise ValueError("Invalid toolchain version for " + name)
        result[name] = version
        result[name + "_sha"] = entry["sha256"]
        if name == "wrapt":
            if not re.fullmatch(r"[a-f0-9]{2}/[a-f0-9]{2}/[a-f0-9]+", entry["download_path"]):
                raise ValueError("Invalid wrapt download path")
            result["wrapt_base"] = "https://files.pythonhosted.org/packages/" + entry["download_path"]
            result["wrapt_file"] = f"wrapt-{version}-cp312-cp312-manylinux_2_17_aarch64.manylinux2014_aarch64.whl"
        else:
            result[name + "_file"] = f"{name}-{version}-linux-arm64.tar.gz"
    return result


def packages(pins):
    return {pins[name + "_file"]: pins[name + "_sha"] for name in ("node", "dsh", "wrapt")}


def versions():
    pins = read()
    return " ".join(pins[name] for name in ("node", "dsh", "wrapt"))


if __name__ == "__main__":
    try:
        values = read()
        print(" ".join(values[k] for k in sys.argv[1:] or ("node", "dsh", "wrapt")))
    except (ValueError, OSError, KeyError) as error:
        sys.exit(f"Invalid {LOCK}: {error}")
