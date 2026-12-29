"""One immutable selection per source group. Only the coordinator changes the report or runs a case."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from queue import Queue
from threading import Event

from batch_record import describe
import candidate_inputs
import public_downloads
import input_policy
import workspace


@dataclass
class Preparation:
    config: dict
    options: object
    env: dict
    check: bool
    folder: Path
    stage: object
    pins: dict
    mirror: str
    clock: workspace.Clock
    timed: bool
    deadline: float

    def prepare(self, policies, polling=None):
        kinds = set(policies)
        provider = input_policy.provider(policies)
        if provider == "nightly" and self.clock.error:
            raise ValueError(self.clock.error)
        pins = {k: self.pins[k] for k in kinds if k in self.pins}
        choice = candidate_inputs.select(self.options, kinds, self.env, self.folder, self.config, self.check,
                                         pins, started=self.clock.epoch, timed=self.timed,
                                         policies=policies, polling=polling)
        if not isinstance(choice.get("source"), str) or not isinstance(choice.get("candidates"), dict):
            raise ValueError("缺少已核对的制品来源")
        source = choice["source"]
        candidates, repositories = {}, {}
        for kind in kinds:
            repo = choice.get("repositories", {}).get(kind)
            item = choice["candidates"].get(kind)
            if not isinstance(repo, dict):
                repo = dict(status="incomplete", phase="selection", error="候选缺少对应的仓库就绪记录")
            else:
                repo = dict(repo)
            if repo.get("status") == "ready":
                if not isinstance(item, dict) or item.get("source_sha") != source:
                    repo.update(status="incomplete", phase="selection", error="候选来源与批次锁定的源码不一致")
                else:
                    candidates[kind] = item
            repositories[kind] = repo
        choice.update(candidates=candidates, repositories=repositories, artifactPolicies=policies,
                      sources={kind: source for kind in kinds})
        public_downloads.filter_selection(choice, pins)
        if self.options.version and self.options.manifest:
            public_downloads.filter_selection(choice, {kind: self.options.manifest for kind in kinds},
                                              origin="--manifest-sha256")
        if not self.check:
            cache = None
            if workspace.dated(self.folder):
                cache = Path(self.env["UCM_DOCKER_WORK_ROOT"]) / "cache"
            candidate_inputs.stage(choice, kinds, Path(self.stage.name), self.config.get("mooncake_sha", ""),
                                   pins, self.options, self.mirror, cache=cache)
        return choice

    def ready(self, result, available):
        """Fetch in parallel. Only the ready policy may bypass a source waiting for publication."""
        artifacts = result["artifacts"]
        groups = {}
        for name in available:
            kind = artifacts[name]
            policy = result["artifactPolicies"][kind]
            groups.setdefault(policy["source"], {})[kind] = policy
        result.update(sources={}, repositories={}, candidates={})
        if not groups:
            return
        if len(groups) == 1:
            policies = next(iter(groups.values()))
            try:
                choice = self.prepare(policies, self.polling(groups))
            except Exception as exc:
                merge(result, unavailable(policies, exc))
                # The only source failed before the case runner could aggregate its verdict.
                result["caseStatus"] = "incomplete"
                raise
            merge(result, choice)
            yield available
            return
        # Each worker owns only its own immutable selection and staging subdirectory.
        # This never overlaps two Docker jobs and never sleeps with a physical device lock held.
        changes = Queue()
        cancel = Event()
        waiting, finished = set(), set()
        assigned = self.config.get("execution_order") == "assigned"
        pending = dict(available)
        providers = {k: p for p, policies in groups.items() for k in policies}
        with ThreadPoolExecutor(max_workers=len(groups)) as pool:
            try:
                for source, policies in groups.items():
                    polling = self.polling({source}, changes, cancel)
                    job = pool.submit(self.prepare, policies, polling)
                    job.add_done_callback(lambda f, p=source: changes.put((p, f)))
                while pending:
                    source, task = changes.get()
                    if task is None:
                        waiting.add(source)
                    else:
                        finished.add(source)
                        try:
                            choice = task.result()
                        except Exception as exc:
                            choice = unavailable(groups[source], exc)
                        merge(result, choice)
                    ready = {}
                    for name in pending:
                        origin = providers[artifacts[name]]
                        if origin in finished:
                            ready[name] = pending[name]
                        elif assigned or origin not in waiting:
                            break
                    if ready:
                        for name in ready:
                            del pending[name]
                        yield ready
            finally:
                cancel.set()

    def polling(self, sources, changes=None, cancel=None):
        if "nightly" not in sources or not self.timed or self.check or self.options.trial:
            return None
        opts = dict(deadline=self.deadline)
        if changes is not None:
            opts.update(on_wait=lambda: changes.put(("nightly", None)), cancel=cancel)
        return opts


def unavailable(policies, error):
    detail = dict(status="incomplete", phase="selection", error=describe(error))
    if getattr(error, "snapshot", None):
        detail["nightly"] = error.snapshot
    return dict(repositories={kind: detail.copy() for kind in policies})


def merge(report, choice):
    for key in ("sources", "candidates", "repositories"):
        report[key].update(choice.get(key, {}))
    if choice.get("downloadTlsVerified") is False:
        report["downloadTlsVerified"] = False
    # Never let a mixed batch masquerade as a common-source release candidate.
    if report.get("artifactProvider") != "mixed" and "source" in choice:
        report["source"] = choice["source"]
