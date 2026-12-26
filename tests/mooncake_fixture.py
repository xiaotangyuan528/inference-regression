"""Completed Mooncake layer transfers for the vLLM range collector."""
import json


def ranges(first):
    rows = [dict(event="range", layer_id=i, key_count=2, requested_bytes=[16, 32],
                 direction="save" if first else "load", results=[16, 32]) for i in (0, 1)]
    if first:
        rows.append(dict(event="commit", layer_id=1, key_count=2, results=[0, 0]))
    return "".join("[Worker] [KVPOOL_RANGE_DEBUG] " + json.dumps(r) + "\n" for r in rows)
