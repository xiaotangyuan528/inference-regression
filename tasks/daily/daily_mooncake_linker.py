"""Observe SGLang's completed full-block Mooncake transfers without changing the IO path."""
import os
from pathlib import Path

from sglang.srt.mem_cache.storage.mooncake_store.mooncake_direct_linker import MooncakeDirectLinker


def _record(path, event):
    with path.open("a", encoding="ascii") as stream:
        stream.write(event + "\n")


class DailyMooncakeLinker(MooncakeDirectLinker):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.load_mode != "prefetch":
            return
        # A rank with no owned pools can receive a success acknowledgement and
        # even increment stats["offload"] without calling the Store. Observe the
        # per-key results of this worker's actual write, without changing them.
        submit = self.storage.batch_set_v2
        path = Path(os.environ["DAILY_IO_EVENTS"])

        def observed(transfers, *args, **kwargs):
            try:
                results = submit(transfers, *args, **kwargs)
            except Exception:
                _record(path, "prefetch-save-error")
                raise
            if transfers:
                ok = isinstance(results, dict) and all(
                    t.keys and t.name in results and isinstance(results[t.name], (tuple, list))
                    and len(results[t.name]) == len(t.keys)
                    and all(done is True for done in results[t.name])
                    for t in transfers
                )
                _record(path, "prefetch-save" if ok else "prefetch-save-error")
            return results

        self.storage.batch_set_v2 = observed

    def prefetch(self, transfers):
        future = super().prefetch(transfers)
        if future is not None and transfers and self.load_mode == "prefetch":
            path = Path(os.environ["DAILY_IO_EVENTS"])

            def finished(result):
                # A scheduled transfer, a short read or a cancelled load is not a cache hit.
                ok = not result.cancelled() and result.exception() is None and result.result() is True
                _record(path, "prefetch-load" if ok else "prefetch-load-error")

            future.add_done_callback(finished)
        return future

    def pop_completed_offload(self):
        result = super().pop_completed_offload()
        if result is False and self.load_mode == "prefetch":
            _record(Path(os.environ["DAILY_IO_EVENTS"]), "prefetch-save-error")
        return result
