"""Header checks shared by the offline model probe and the daily runtime."""
import hashlib
import json
import math
import re


def unique_keys(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            raise ValueError("权重元数据含重复字段 " + key[:100])
        data[key] = value
    return data


def check_numbered_shards(files):
    """Check numbered sequences independently of auxiliary files such as rot.safetensors."""
    groups = {}
    for path in files:
        match = re.fullmatch(r"(.*)-(\d+)-of-(\d+)\.safetensors", path)
        if match:
            total, indices = groups.setdefault(match[1], (int(match[3]), set()))
            if total != int(match[3]) or int(match[2]) in indices:
                raise ValueError("索引中的编号权重分片重复或总数不一致")
            indices.add(int(match[2]))
    for total, indices in groups.values():
        if len(indices) != total or min(indices) != 1 or max(indices) != total:
            raise ValueError("索引中的编号权重分片不连续")


def read_header(path):
    """Reject truncated downloads without reading the whole tensor payload."""
    size = path.stat().st_size
    if not path.is_file() or size < 10:
        raise ValueError(f"权重文件无效 {path.name}")
    with path.open("rb") as stream:
        count = int.from_bytes(stream.read(8), "little")
        if not 0 < count <= min(size - 8, 100_000_000):
            raise ValueError(f"权重文件头长度异常 {path.name}")
        raw = stream.read(count)
        header = json.loads(raw, object_pairs_hook=unique_keys)
    if not isinstance(header, dict):
        raise ValueError(f"权重文件头无效 {path.name}")
    ranges = []
    for key, tensor in header.items():
        if key == "__metadata__":
            continue
        offsets = tensor.get("data_offsets") if isinstance(tensor, dict) else None
        if not (isinstance(offsets, list) and len(offsets) == 2
                and all(type(x) is int for x in offsets) and 0 <= offsets[0] <= offsets[1]):
            raise ValueError(f"权重偏移无效 {path.name}")
        ranges.append(tuple(offsets))
    end = 0
    for begin, finish in sorted(ranges):
        if begin != end:
            raise ValueError(f"权重文件中存在空洞或重叠 {path.name}")
        end = finish
    if not end or size != 8 + count + end:
        raise ValueError(f"权重分片实际大小与头部不一致 {path.name}")
    return size, header, hashlib.sha256(raw).digest()


def checked_size(path):
    return read_header(path)[0]


BITS = {
    "I4": 4, "U4": 4, "F4": 4, "F6_E2M3": 6, "F6_E3M2": 6,
    "I8": 8, "U8": 8, "BOOL": 8, "F8_E4M3": 8, "F8_E5M2": 8, "F8_E8M0": 8,
    "I16": 16, "U16": 16, "F16": 16, "BF16": 16, "I32": 32, "U32": 32, "F32": 32,
    "I64": 64, "U64": 64, "F64": 64, "C64": 64,
}


def file_identity(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def compare_ranges(source, copy, size):
    """Compare only the replicated bytes. A short read must never compare equal."""
    digest = hashlib.sha256()
    while size:
        count = min(size, 1024 * 1024)
        block = source.read(count)
        if len(block) != count or block != copy.read(count):
            raise ValueError("冗余张量数据与索引指定的副本不同或读取不完整")
        digest.update(block)
        size -= count
    return digest.hexdigest()


def verify_replicas(root, mapping, extras):
    """Every extra occurrence must match the indexed shard, never another extra."""
    needed = {}
    for key, copy in extras:
        for name in (mapping[key], copy):
            needed.setdefault(name, set()).add(key)
    # Keep only the duplicated tensor locations, not every header in memory.
    locations = {}
    for name, keys in needed.items():
        size, header, _ = read_header(root / name)
        data = size - max(v["data_offsets"][1] for k, v in header.items() if k != "__metadata__")
        for key in keys:
            tensor = header[key]
            begin, end = tensor["data_offsets"]
            locations[name, key] = (data + begin, end - begin, tensor["dtype"], tensor["shape"])
    receipts = []
    for key, copy in sorted(extras):
        source = mapping[key]
        a, b = locations[source, key], locations[copy, key]
        if a[1:] != b[1:]:
            raise ValueError(f"{key} 冗余张量类型、形状或字节数与索引指定副本不同")
        with (root / source).open("rb") as src, (root / copy).open("rb") as other:
            src.seek(a[0])
            other.seek(b[0])
            sha = compare_ranges(src, other, a[1])
        receipts.append(dict(tensor=key, source=source, copy=copy, bytes=a[1], sha256=sha))
    return receipts


def verify_index(root, mapping, tensors, desc, *, allow_replicas=False):
    """Require every index target. Only opted-in formats may carry verified copies."""
    files = {}
    for key, filename in mapping.items():
        if (not key or key == "__metadata__" or not isinstance(filename, str)
                or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*\.safetensors", filename)):
            raise ValueError("无效的 ModelSlim 分片路径或张量名")
        files.setdefault(filename, set()).add(key)
    check_numbered_shards(files)
    digest = hashlib.sha256()
    total = logical = 0
    identities = {}
    extras = []
    for filename in sorted(files):
        path = root / filename
        if path.resolve().parent != root or not path.is_file():
            raise ValueError("缺少模型目录内的权重分片 " + filename)
        identities[path] = file_identity(path)
        size, header, sha = read_header(path)
        if not files[filename].issubset(header):
            raise ValueError(f"{filename} 张量与索引不一致")
        for key, tensor in header.items():
            if key == "__metadata__":
                continue
            if key not in mapping:
                raise ValueError(f"{filename} 存在未声明的张量 {key}")
            begin, end = tensor["data_offsets"]
            if filename == mapping[key]:
                logical += end - begin
            elif allow_replicas:
                extras.append((key, filename))
            else:
                raise ValueError(f"{filename} 张量与索引不一致")
            dtype, shape = tensor.get("dtype"), tensor.get("shape")
            if (not isinstance(dtype, str) or dtype not in BITS or not isinstance(shape, list)
                    or any(type(n) is not int or n <= 0 for n in shape)
                    or (end - begin) * 8 != math.prod(shape) * BITS[dtype]):
                raise ValueError(f"{key} 张量类型、形状与字节数不一致")
            # The header describes storage, not the logical precision of each packed value.
            if key.endswith(".weight") and desc.get(key) in ("W4A8_DYNAMIC", "W8A8_DYNAMIC"):
                if dtype not in ("I4", "U4", "I8", "U8", "I32", "U32"):
                    raise ValueError(f"{key} 不是整数打包权重")
            if key in tensors:
                if tensors[key] != (dtype, shape):
                    raise ValueError(f"{key} 类型、形状或字节数与量化描述不一致")
        total += size
        digest.update(filename.encode("ascii") + b"\0" + sha)
    replicas = verify_replicas(root, mapping, extras)
    if any(file_identity(path) != original for path, original in identities.items()):
        raise ValueError("权重分片在校验期间发生变化")
    return total, digest.hexdigest(), logical, replicas
