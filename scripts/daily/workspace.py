"""Host workspace policy and ownership checks for dated and historical batches."""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import os
from pathlib import Path, PurePosixPath
import re
import stat
import socket
import tempfile

BEIJING = timezone(timedelta(hours=8))
DEFAULT_ROOT = "/home"
DEFAULT_NAME = "kvclient-daily"
DEFAULT_WORK = DEFAULT_ROOT + "/" + DEFAULT_NAME
BATCH = re.compile(r"batch\.[A-Za-z0-9_-]+")
STAMP = re.compile(r"(daily|manual|trial|check|build)-((?:[01]\d|2[0-3])[0-5]\d[0-5]\d)-([a-z0-9_]{8})")
DAY = re.compile(r"\d{4}-\d\d-\d\d")
CASE = re.compile(r"TC-[0-9]{2,6}")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}")
LEGACY = Path("reports/ucm-daily")
HOST_LOCKS = Path("/run/lock/kvclient-daily")
MARKER = Path("/var/lib/kvclient-beijing-clock/last-dispatch")


def absolute(raw):
    if not isinstance(raw, str) or not raw.isprintable() or ":" in raw or "\\" in raw or raw.startswith("//"):
        raise ValueError("工作目录必须是可挂载的绝对路径")
    part = PurePosixPath(raw)
    if not part.is_absolute() or ".." in part.parts or len(part.parts) < 2:
        raise ValueError("工作目录不能是相对路径、根目录或包含 ..")
    return str(part)


def configured(spec):
    if not isinstance(spec, dict) or set(spec) - {"root", "name"}:
        raise ValueError("workspace 只允许 root 和 name")
    name = spec.get("name", DEFAULT_NAME)
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ValueError("workspace.name 必须是单级安全目录名")
    return PurePosixPath(absolute(spec.get("root", DEFAULT_ROOT)), name)


def safe(path):
    """Check every ancestor. resolve() alone would silently accept an existing link."""
    path = Path(path)
    return ".." not in path.parts and not path.is_symlink() and not any(p.is_symlink() for p in path.parents)


def ensure(path):
    path = Path(path)
    if not path.is_absolute() or path == path.parent or not safe(path):
        raise ValueError("输出路径不能经过符号链接或越界")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not safe(path) or not path.is_dir() or not (path.stat().st_mode & 0o222) or not os.access(path, os.W_OK | os.X_OK):
        raise ValueError("输出目录不可写")
    return path


def lock(path):
    """The caller takes the lock and keeps this file open through cleanup."""
    ensure(path.parent)
    fd = os.open(path, os.O_CREAT | os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise ValueError("无效锁文件")
    return os.fdopen(fd, "a")


@contextmanager
def host_cards(cards, local=None):
    """Coordinate single-device probes and multi-card Docker jobs even on separate work disks."""
    import fcntl
    with ExitStack() as stack:
        roots = [ensure(HOST_LOCKS)]
        if HOST_LOCKS.stat().st_uid != os.geteuid():
            raise ValueError("物理卡锁目录属主不符")
        if local is not None and local != HOST_LOCKS:
            roots.append(ensure(local))
        for root in roots:
            for card in cards:
                if not re.fullmatch(r"(0|[1-9][0-9]*)", str(card)):
                    raise ValueError("物理卡号无效")
                handle = stack.enter_context(lock(root / f"{socket.gethostname()}-npu-{card}.host.lock"))
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    raise ValueError(f"卡 {card} 已被每日任务锁定") from exc
        yield


def resolved(env, spec=None):
    """Explicit workspace replaces the old default pair. A separate report disk stays separate."""
    previous = Path(absolute(env.get("UCM_DOCKER_WORK_ROOT") or DEFAULT_WORK))
    root = previous if spec is None else Path(configured(spec))
    archive = Path(absolute(env.get("UCM_DAILY_ARCHIVE") or str(previous / LEGACY)))
    if archive in (previous / LEGACY, previous):
        archive = root
    return Layout(root, archive)


@dataclass(frozen=True)
class Layout:
    work: Path
    archive: Path

    def describe(self):
        return dict(work=str(self.work), archive=str(self.archive), cache=str(self.work / "cache"),
                    packages=str(self.work / "packages"), locks=str(self.work / "locks"))

    def environment(self):
        return dict(UCM_DOCKER_WORK_ROOT=str(self.work), UCM_DAILY_ARCHIVE=str(self.archive),
                    UCM_DAILY_LOCK_DIR=str(self.work / "locks"))

    def package(self, prefix):
        if not isinstance(prefix, str) or not NAME.fullmatch(prefix):
            raise ValueError("部署包目录名无效")
        return Path(tempfile.mkdtemp(prefix=prefix + ".", dir=ensure(self.work / "packages")))

    def create(self, kind, timestamp):
        if kind not in ("daily", "manual", "trial", "check", "build"):
            raise ValueError("Unknown workspace trigger")
        moment = datetime.fromtimestamp(timestamp, BEIJING)
        day = ensure(self.archive / moment.strftime("%Y-%m-%d"))
        return Path(tempfile.mkdtemp(prefix=f"{kind}-{moment:%H%M%S}-", dir=day))


@contextmanager
def reserve(layout):
    """A stable batch lock, plus the previous launcher's file during a rolling upgrade."""
    import fcntl
    with ExitStack() as stack:
        files = [layout.work / "locks/nightly.lock"]
        if layout.work != layout.archive or (layout.archive / "nightly.lock").exists():
            files.append(layout.archive / "nightly.lock")
        old = layout.archive / LEGACY
        if old.is_dir() and safe(old):
            files.append(old / "nightly.lock")
        for path in sorted(set(files)):
            handle = stack.enter_context(lock(path))
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


@dataclass(frozen=True)
class Clock:
    started: float
    epoch: float
    source: str
    error: str = ""

    def describe(self):
        day = datetime.fromtimestamp(self.epoch, BEIJING)
        return dict(source=self.source, epoch=self.epoch, businessDate=day.strftime("%Y%m%d"))


def trigger(check, options, host):
    if check:
        return "check"
    if options.trial:
        return "trial"
    return "daily" if host.get("triggerUnit") else "manual"


def dispatch_sample(marker, started):
    """The default timer leaves an unsuffixed receipt. Other slots use last-dispatch-HHMM."""
    match = re.fullmatch(r"last-dispatch(?:-((?:[01][0-9]|2[0-3])[0-5][0-9]))?", marker.name)
    if not match or not safe(marker) or not marker.is_file():
        return None
    st = marker.stat()
    if st.st_uid or st.st_mode & 0o022 or not 0 <= started - st.st_mtime < 300 or st.st_size > 10:
        return None
    value = marker.read_text(encoding="ascii").strip()
    if re.fullmatch(r"[0-9]{8}", value):
        sample = datetime.strptime(value + (match[1] or "0300"), "%Y%m%d%H%M").replace(tzinfo=BEIJING).timestamp()
        if abs(sample - started) < 12 * 3600:
            return sample
    return None


def fresh_timer(host, started):
    """Compare the two host timestamps, even when the business clock is compensated."""
    trigger_us = host.get("triggerTimeUs")
    return (host.get("triggerUnit") == "kvclient-daily.timer" and type(trigger_us) is int
            and 0 < trigger_us < 10**19 and type(started) in (int, float)
            and 0 <= started - trigger_us / 1e6 < 300)


def scheduled_sample(host, started):
    """Bind the real timer to a single, recently written, root-owned dispatch receipt."""
    if not fresh_timer(host, started):
        return started
    try:
        paths = [MARKER, *MARKER.parent.glob(MARKER.name + "-????")]
    except OSError:
        return started
    samples = []
    for marker in paths:
        try:
            sample = dispatch_sample(marker, started)
        except (OSError, ValueError):
            continue
        if sample is not None:
            samples.append(sample)
    return samples[0] if len(samples) == 1 else started


def dated(folder):
    return STAMP.fullmatch(folder.name) if DAY.fullmatch(folder.parent.name) else None


def batch_id(folder):
    stamp = dated(folder)
    return "batch." + stamp[3] if stamp else folder.name


def archive_root(folder):
    return folder.parent.parent if dated(folder) else folder.parent


def roots(path):
    path = Path(path)
    # --archive is an explicit read boundary. Normalize legacy site defaults only in resolved().
    for root in (path, path / LEGACY):
        if safe(root) and root.is_dir():
            yield root


def folders(path):
    """Do not recurse through sessions, caches, the rest of a work disk, or symlinks."""
    for root in roots(path):
        for item in root.iterdir():
            if not (DAY.fullmatch(item.name) or BATCH.fullmatch(item.name)):
                continue
            if item.is_symlink() or not item.is_dir():
                continue
            if BATCH.fullmatch(item.name):
                yield item
                continue
            try:
                date.fromisoformat(item.name)
                children = list(item.iterdir())
            except (OSError, ValueError):
                continue
            for child in children:
                if STAMP.fullmatch(child.name) and not child.is_symlink() and child.is_dir():
                    yield child


def find(path, batch):
    if not isinstance(batch, str) or not BATCH.fullmatch(batch):
        raise ValueError("请指定 batch. 开头的批次名")
    matches = [p for p in folders(path) if batch_id(p) == batch]
    if len(matches) != 1:
        raise ValueError("没有对应的有效批次" if not matches else "批次 ID 重复，拒绝自动选择")
    return matches[0]


def index(folder, name):
    if not CASE.fullmatch(name):
        raise ValueError("Invalid case directory")
    return (folder / "indices" if dated(folder) else folder) / name


def case_folder(folder, name):
    if not CASE.fullmatch(name):
        raise ValueError("Invalid case directory")
    return folder / name if dated(folder) else folder / "cases" / name


def prepare_case(folder, name):
    case = case_folder(folder, name)
    ensure(index(folder, name).parent)
    ensure(case / "work")
    ensure(case / "config")
    return case


def owns(index_path, session):
    if not session.is_absolute() or not safe(index_path) or not safe(session):
        return False
    if index_path.parent.name == "indices":
        batch = index_path.parent.parent
        return bool(dated(batch) and CASE.fullmatch(index_path.name)
                    and session.parent == batch / index_path.name / "work")
    return session.parent == index_path.parent.parent
