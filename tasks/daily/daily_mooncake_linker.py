"""Observe SGLang's completed full-block Mooncake transfers without changing the IO path."""
import os
from pathlib import Path

from sglang.srt.mem_cache.storage.mooncake_store.mooncake_direct_linker import MooncakeDirectLinker


def _record(path, event):
    with path.open("a", encoding="ascii") as stream:
        stream.write(event + "\n")


class DailyMooncakeLinker(MooncakeDirectLinker):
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
        if self.load_mode == "prefetch":
            path = Path(os.environ["DAILY_IO_EVENTS"])
            # B051 also queues True on a rank that owns no offload pool. Only an
            # actual successful batch_set_v2 increments this worker's counter.
            completed = self.stats["offload"]
            if result is False:
                _record(path, "prefetch-save-error")
            elif result is True and completed > getattr(self, "_recorded_offloads", 0):
                _record(path, "prefetch-save")
                self._recorded_offloads = completed
        return result
