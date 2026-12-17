"""Observe successful callbacks on the actual vLLM connector in each worker."""
import os
from pathlib import Path


def record(event):
    with Path(os.environ["DAILY_IO_EVENTS"]).open("a", encoding="ascii") as stream:
        stream.write(event + "\n")


if os.environ["DAILY_CONNECTOR_BACKEND"] == "mooncake":
    from vllm_ascend.distributed.kv_transfer.kv_pool.ascend_store.ascend_store_connector import AscendStoreConnector

    class DailyConnector(AscendStoreConnector):
        def save_kv_layer(self, layer_name, kv_layer, attn_metadata, **kwargs):
            result = super().save_kv_layer(layer_name, kv_layer, attn_metadata, **kwargs)
            if self.use_layerwise:
                record("layer-save")
            return result

        def wait_for_layer_load(self, layer_name):
            result = super().wait_for_layer_load(layer_name)
            if self.use_layerwise:
                record("layer-load")
            return result
else:
    from ucm.integration.vllm.ucm_connector import UCMConnector

    class DailyConnector(UCMConnector):
        def observe(self, event):
            whole_block = {"UCMDirectConnector", "UCMHybridLinearAttentionConnector", "UCMFAWAConnector"}
            if (type(self.connector).__name__ in whole_block
                    and getattr(self.connector, "use_layerwise", None) is False):
                record(event)

        def wait_for_save(self):
            result = super().wait_for_save()
            self.observe("block-save")
            return result

        def start_load_kv(self, forward_context, **kwargs):
            result = super().start_load_kv(forward_context, **kwargs)
            self.observe("block-load")
            return result
