"""Backport vllm-project/vllm-ascend#19519 to a *new image layer* for 0.30.0 only.

Upstream 06aac4532fc338f4db85c4cc71a0d84074de5f15. Do not alter model weights or
the engine's global dtype. Refuse unreviewed source variants of the affected file.
"""
from hashlib import sha256
from importlib import metadata, util
from pathlib import Path
import sys

BEFORE = "bfc773de999f9351d16fe900a0aac727ce08080945c3f7e456f837db598ddb5f"
AFTER = "b5559f469ee5388f2d1782fc332f791cebdceb7e9565948873ea438a10b6ce61"
MODULE = "ops/triton/activation/swiglu_quant.py"


def transform(raw):
    digest = sha256(raw).hexdigest()
    if digest == AFTER:
        return raw
    if digest != BEFORE:
        raise ValueError("Unrecognized vllm-ascend 0.30.0 SwiGLU source " + digest)
    patched = raw.replace(b"tl.sigmoid(x1)", b"tl.sigmoid(x1.to(tl.float32))")
    if sha256(patched).hexdigest() != AFTER:
        raise ValueError("Unexpected SwiGLU backport digest")
    compile(patched, MODULE, "exec")
    return patched


def apply(version, directory):
    if version.split("+", 1)[0] != "0.30.0":
        print("SwiGLU backport not applicable to vllm-ascend", version)
        return
    target = Path(directory) / MODULE
    if target.is_symlink() or not target.is_file() or target.stat().st_size > 65536:
        raise ValueError("Unexpected SwiGLU kernel location")
    raw = target.read_bytes()
    revised = transform(raw)
    if raw != revised:
        target.write_bytes(revised)
    if sha256(target.read_bytes()).hexdigest() != AFTER:
        raise ValueError("Failed to verify the image layer")
    print("ASCEND_SWIGLU=fp32-sigmoid", AFTER, target, flush=True)


def main():
    if sys.argv[1:] != ["--inside-image"]:
        raise SystemExit("Use the Docker build step for this image-only backport")
    spec = util.find_spec("vllm_ascend")
    if spec is None:
        raise SystemExit("Expected vllm_ascend in the target image")
    directory, = spec.submodule_search_locations
    version = metadata.version("vllm-ascend")
    if version.split("+", 1)[0] != "0.30.0":
        raise SystemExit("This A5 image recipe requires vllm-ascend 0.30.0")
    apply(version, directory)


if __name__ == "__main__":
    main()
