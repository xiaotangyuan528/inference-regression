"""Static config inputs for the official Prefix Cache renderer."""
import os

from ais_bench.benchmark.partitioners import NaivePartitioner
from ais_bench.benchmark.runners.local import LocalRunner
from ais_bench.benchmark.tasks import OpenICLApiInferTask
from ais_bench_prefix_cache.config import build_dataset_config, build_model_config, build_summarizer_config
from checked_stream import CheckedVLLMStream

scenario = os.environ["AISBENCH_PREFIX_CACHE_SCENARIO"]
datasets = [build_dataset_config(scenario)]
models = [dict(build_model_config(scenario), type=CheckedVLLMStream)]
infer = dict(partitioner=dict(type=NaivePartitioner),
             runner=dict(type=LocalRunner, max_num_workers=1, task=dict(type=OpenICLApiInferTask)))
summarizer = build_summarizer_config(scenario)
work_dir = os.environ["AISBENCH_PREFIX_CACHE_WORK_DIR"]
