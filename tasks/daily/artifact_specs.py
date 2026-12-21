"""Trusted candidate contracts. Neither a case nor a downloaded manifest chooses an installer."""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Artifact:
    kind: str
    slot: str
    installer: str
    filename: str
    interface: str = ""
    image_label: str = ""

    @property
    def base(self):
        return f"UCM_DAILY_{self.kind.upper()}_BASE"

    @property
    def pin(self):
        return f"UCM_DAILY_{self.kind.upper()}_MANIFEST_SHA256"

    @property
    def manifest(self):
        return self.kind + "-result.json"

    def bind(self, profile):
        # Historical task profiles use "wheel" as the candidate slot.
        profile["tasks"]["install"]["handler"] = self.installer
        profile["artifacts"]["checksum"] = self.kind + ".sha256"
        if self.slot != "wheel":
            profile["artifacts"][self.slot] = profile["artifacts"].pop("wheel")
            for task in profile["tasks"].values():
                for field in ("inputs", "outputs"):
                    task[field] = [self.slot if key == "wheel" else key for key in task[field]]

    def isolate(self, env):
        """Keep only this artifact's approved inputs in the environment of the child."""
        for other in ARTIFACTS.values():
            if self is not other:
                env.pop(other.base, None)
                env.pop(other.pin, None)
                if other.interface and other.interface != self.interface:
                    env.pop(other.interface, None)
        if not env.get(self.base):
            raise ValueError(f"Set {self.base} to a fixed candidate Release")
        if self.interface:
            for name in ("UCM_DAILY_SDK_SHA", self.interface):
                if not re.fullmatch("[0-9a-f]{40}", env.get(name, "")):
                    raise ValueError(f"Missing source pin: {name}")


WHEEL = Artifact("wheel", "wheel", "install.sh", "uc_manager_kvclient_fake-{version}-cp312-cp312-linux_aarch64.whl")
PLUGIN = Artifact("mooncake", "plugin", "install-plugin.sh", "kvclient-mooncake-{version}-linux-aarch64.tar.gz",
                  "UCM_DAILY_MC_SHA", "kvclient.mooncake.commit")
ARTIFACTS = {item.kind: item for item in (WHEEL, PLUGIN)}


def get(kind):
    if kind not in ARTIFACTS:
        raise ValueError(f"Unknown candidate type {kind}")
    return ARTIFACTS[kind]
