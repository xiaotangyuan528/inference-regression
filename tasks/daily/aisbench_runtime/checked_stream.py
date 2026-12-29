"""Keep the upstream request, streaming and timing logic, require the SSE terminator."""
from ais_bench_prefix_cache.models import VLLMPrefixCacheAPI
from ais_bench.benchmark.registry import MODELS


@MODELS.register_module()
class CheckedVLLMStream(VLLMPrefixCacheAPI):
    async def iter_lines(self, stream):
        async for data in super().iter_lines(stream):
            complete = data.strip().removeprefix(b"data:").strip() == b"[DONE]"
            yield data
            if complete:
                return
        # The pinned client otherwise marks a normal socket EOF as a successful stream.
        raise ValueError("Incomplete completion stream (missing [DONE])")

    async def stream_infer(self, request_body, output):
        await super().stream_infer(request_body, output)
        if output.success:
            output.extra_details_data["sse_complete"] = True
