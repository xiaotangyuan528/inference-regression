"""Observe direct Store completions without replacing the KV transport."""
import os

from ucm.integration.sglang.ucm_direct_linker import UcmDirectLinker


class ObservedTasks(list):
    def __init__(self, tasks, event):
        super().__init__(tasks)
        self.event = event


class DailyDirectLinker(UcmDirectLinker):
    def _create_adapter(self, params, extra_config):
        adapter = super()._create_adapter(params, extra_config)
        dump = adapter.submit_offload
        load = adapter.submit_prepared_load_layer
        wait = adapter.wait
        path = os.environ["DAILY_IO_EVENTS"]

        def record(event):
            with open(path, "a", encoding="ascii") as stream:
                stream.write(event + "\n")

        def observe(call, *args, **kwargs):
            try:
                return call(*args, **kwargs)
            except Exception:
                record("direct-io-error")
                raise

        def offload(transfers, *args, **kwargs):
            tasks = observe(dump, transfers, *args, **kwargs)
            return ObservedTasks(tasks, "direct-save")

        def load_layer(prepared, logical_layer, *args, **kwargs):
            tasks = observe(load, prepared, logical_layer, *args, **kwargs)
            event = f"direct-load:{self._tp_rank}:{self.num_layers}:{logical_layer}"
            # UCM's TP rank is local to an attention replica. Different replicas
            # must never be combined into evidence for a single layer sequence.
            if hasattr(self, "_attn_dp_rank") and hasattr(self, "_tp_size"):
                event += f":dp{self._attn_dp_rank}:tp{self._tp_size}"
            return ObservedTasks(tasks, event)

        def complete(tasks):
            event = getattr(tasks, "event", None) if tasks else None
            result = observe(wait, tasks)
            if result is False:
                record("direct-io-error")
            elif event:
                record(event)
            return result

        adapter.submit_offload = offload
        adapter.submit_prepared_load_layer = load_layer
        adapter.wait = complete
        return adapter
