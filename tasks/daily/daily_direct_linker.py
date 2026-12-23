"""Observe rc5 direct Store completions without replacing the KV transport."""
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

        def offload(transfers, **kwargs):
            tasks = dump(transfers, **kwargs)
            return ObservedTasks(tasks, "direct-save")

        def load_layer(prepared, logical_layer, **kwargs):
            tasks = load(prepared, logical_layer, **kwargs)
            return ObservedTasks(tasks, f"direct-load:{self._tp_rank}:{self.num_layers}:{logical_layer}")

        def complete(tasks):
            event = getattr(tasks, "event", None) if tasks else None
            result = wait(tasks)
            if event and result is not False:
                with open(path, "a", encoding="ascii") as stream:
                    print(event, file=stream)
            return result

        adapter.submit_offload = offload
        adapter.submit_prepared_load_layer = load_layer
        adapter.wait = complete
        return adapter
