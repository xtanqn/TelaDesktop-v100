"""GPU / driver / architecture detection for tela's hard requirements."""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .util import cuda_key

_NVSMI_CANDIDATES = [
    r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
    r"C:\Windows\System32\nvidia-smi.exe",
]

# Driver major.minor -> highest CUDA runtime that driver supports.
_DRIVER_CUDA_FLOOR = [
    (590.0, "13.1"),
    (580.0, "13.0"),
    (575.0, "12.9"),
    (570.0, "12.8"),
    (560.0, "12.6"),
    (555.0, "12.5"),
    (550.0, "12.4"),
    (545.0, "12.3"),
    (535.0, "12.2"),
    (530.0, "12.1"),
    (525.0, "12.0"),
    (520.0, "11.8"),
]

_MIN_CUDA = "12.8"
_SUPPORTED_CC = {7.0: "sm_70", 8.6: "sm_86", 8.9: "sm_89", 12.0: "sm_120", 12.1: "sm_121"}


@dataclass
class GpuInfo:
    present: bool = False
    name: str = ""
    driver: str = ""
    memory_mb: int = 0
    compute_cap: float | None = None
    source: str = ""
    device_count: int = 1
    notes: list[str] = field(default_factory=list)
    index: int | None = None
    uuid: str = ""
    pci_bus_id: str = ""
    devices: list["GpuInfo"] = field(default_factory=list)

    @property
    def sm_arch(self) -> str | None:
        if self.compute_cap is None:
            return None
        return _SUPPORTED_CC.get(round(self.compute_cap, 1))

    @property
    def selection_key(self) -> str:
        """Stable identifier used by settings; falls back to the driver index."""
        return self.uuid or self.pci_bus_id or (str(self.index) if self.index is not None else "")

    def public(self) -> dict:
        return {
            "present": self.present,
            "name": self.name,
            "driver": self.driver,
            "memoryMb": self.memory_mb,
            "computeCap": self.compute_cap,
            "smArch": self.sm_arch,
            "deviceCount": self.device_count,
            "source": self.source,
            "notes": list(self.notes),
            "index": self.index,
            "uuid": self.uuid,
            "pciBusId": self.pci_bus_id,
            "selectionKey": self.selection_key,
        }


@dataclass
class Readiness:
    supported: bool
    level: str  # ok | warn | block
    title: str
    detail: str
    reasons: list[str] = field(default_factory=list)


def _run(argv: list[str], timeout: int = 15) -> str:
    kwargs: dict = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x08000000
    try:
        proc = subprocess.run(argv, **kwargs)
        if proc.returncode == 0:
            return (proc.stdout or "").strip()
    except Exception:
        pass
    return ""


def find_nvidia_smi() -> str | None:
    found = shutil.which("nvidia-smi")
    if found:
        return found
    for candidate in _NVSMI_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    return None


def _float(value: str) -> float | None:
    try:
        return float(value.strip())
    except (TypeError, ValueError):
        return None


def _parse_cc(value: str) -> float | None:
    cc = _float(value)
    if cc is not None and cc > 100:  # e.g. "120" instead of "12.0"
        cc = cc / 10.0
    return cc


def _gpu_from_row(parts: list[str], *, extended: bool, fallback_index: int) -> GpuInfo:
    def get(pos: int) -> str:
        return parts[pos].strip() if pos < len(parts) else ""

    if extended:
        index_raw, uuid, pci, name, driver, memory_raw, cc_raw = (
            get(0), get(1), get(2), get(3), get(4), get(5), get(6)
        )
    else:
        index_raw, uuid, pci = "", "", ""
        name, driver, memory_raw, cc_raw = get(0), get(1), get(2), get(3)
    memory = 0
    match = re.search(r"(\d+)", memory_raw)
    if match:
        memory = int(match.group(1))
    try:
        index = int(index_raw or fallback_index)
    except ValueError:
        index = fallback_index
    return GpuInfo(
        present=True,
        name=name,
        driver=driver,
        memory_mb=memory,
        compute_cap=_parse_cc(cc_raw),
        source="nvidia-smi",
        device_count=1,
        index=index,
        uuid=uuid,
        pci_bus_id=pci,
    )


def _gpu_from_nvsmi() -> GpuInfo:
    exe = find_nvidia_smi()
    if not exe:
        return GpuInfo(notes=["未找到 nvidia-smi（未安装 NVIDIA 驱动？）"])

    # Preferred layout: index,uuid,pci.bus_id,name,driver_version,memory.total,compute_cap
    query = "index,uuid,pci.bus_id,name,driver_version,memory.total,compute_cap"
    out = _run([exe, f"--query-gpu={query}", "--format=csv,noheader"])
    if out:
        devices = [
            _gpu_from_row(parts, extended=True, fallback_index=index)
            for index, parts in enumerate(
                [[p.strip() for p in line.split(",")] for line in out.splitlines()]
            )
            if len(parts) >= 6 and parts[3]
        ]
    else:
        # Compatibility fallback for old drivers that reject uuid/pci fields.
        query = "name,driver_version,memory.total,compute_cap"
        out = _run([exe, f"--query-gpu={query}", "--format=csv,noheader"])
        if not out:
            out = _run([exe, "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"])
        devices = [
            _gpu_from_row(parts, extended=False, fallback_index=index)
            for index, parts in enumerate(
                [[p.strip() for p in line.split(",")] for line in out.splitlines()]
            )
            if len(parts) >= 3 and parts[0]
        ]
    if not devices:
        return GpuInfo(notes=["nvidia-smi 未返回显卡信息"])

    active = prefer_gpu(devices)
    aggregate = GpuInfo(
        present=True,
        name=active.name,
        driver=active.driver,
        memory_mb=active.memory_mb,
        compute_cap=active.compute_cap,
        source="nvidia-smi",
        device_count=len(devices),
        index=active.index,
        uuid=active.uuid,
        pci_bus_id=active.pci_bus_id,
        devices=devices,
    )
    if len(devices) > 1:
        aggregate.notes.append(f"检测到 {len(devices)} 张 NVIDIA 显卡，当前使用 {active.name}")
        if active.sm_arch == "sm_70" and any(
            item.sm_arch != "sm_70" for item in devices
        ):
            aggregate.notes.append("已自动优先选择 V100 / sm_70 显卡")
    return aggregate


def _gpu_from_registry() -> GpuInfo:
    try:
        import winreg
    except Exception:
        return GpuInfo(notes=["当前平台无 winreg"])

    name = ""
    driver = ""
    try:
        key = winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}",
        )
        with key:
            idx = 0
            while True:
                try:
                    sub = winreg.EnumKey(key, idx)
                except OSError:
                    break
                idx += 1
                if not sub.isdigit():
                    continue
                try:
                    with winreg.OpenKey(key, sub) as sk:
                        try:
                            desc = str(winreg.QueryValueEx(sk, "DriverDesc")[0])
                        except OSError:
                            desc = ""
                        try:
                            ver = str(winreg.QueryValueEx(sk, "DriverVersion")[0])
                        except OSError:
                            ver = ""
                    if desc and "nvidia" in desc.lower():
                        name, driver = desc, ver
                        break
                except OSError:
                    continue
    except OSError:
        return GpuInfo(notes=["注册表读取失败"])

    if not name:
        return GpuInfo(notes=["注册表未发现 NVIDIA 显卡"])
    return GpuInfo(present=True, name=name, driver=driver, source="registry")


def gpu_rank(gpu: GpuInfo) -> tuple[int, int, int]:
    """Better cards sort first: V100, supported architecture, then VRAM."""
    arch = gpu.sm_arch or ""
    if gpu.compute_cap is not None and round(gpu.compute_cap, 1) == 7.0:
        arch_rank = 3
    elif arch:
        arch_rank = 2
    else:
        arch_rank = 0
    return (arch_rank, gpu.memory_mb, gpu.index if gpu.index is not None else 0)


def prefer_gpu(devices: list[GpuInfo]) -> GpuInfo:
    """Pick the best NVIDIA GPU, with V100 / sm_70 taking priority."""
    return sorted(devices, key=gpu_rank, reverse=True)[0]


def find_gpu_by_selection(
    devices: list[GpuInfo],
    *,
    selection: str,
    uuid: str = "",
    pci_bus_id: str = "",
    index: int | None = None,
) -> GpuInfo | None:
    """Resolve a persisted GPU choice to the freshest nvidia-smi row."""
    wanted_uuid = str(uuid or "").strip().lower()
    wanted_pci = str(pci_bus_id or "").strip().lower()
    wanted_key = str(selection or "").strip().lower()
    for device in devices:
        if wanted_uuid and str(device.uuid).strip().lower() == wanted_uuid:
            return device
    for device in devices:
        if wanted_pci and str(device.pci_bus_id).strip().lower() == wanted_pci:
            return device
    if wanted_key and wanted_key not in {"auto", "manual"}:
        for device in devices:
            if device.selection_key.strip().lower() == wanted_key:
                return device
    if index is not None:
        for device in devices:
            if device.index == index:
                return device
    return None


def _apply_selection(aggregate: GpuInfo, selection: dict[str, Any]) -> GpuInfo | None:
    """Return a view of ``aggregate`` whose top-level fields describe the chosen card."""
    devices = aggregate.devices or [aggregate]
    mode = str(selection.get("gpuSelection") or "auto").strip().lower()
    if mode != "manual":
        return None
    raw_index = selection.get("gpuIndex")
    try:
        index = int(raw_index) if raw_index not in (None, "") else None
    except (TypeError, ValueError):
        index = None
    chosen = find_gpu_by_selection(
        devices,
        selection=str(selection.get("gpuSelectionKey") or ""),
        uuid=str(selection.get("gpuUuid") or ""),
        pci_bus_id=str(selection.get("gpuPciBusId") or ""),
        index=index,
    )
    if chosen is None:
        return None
    top = GpuInfo(
        present=True,
        name=chosen.name,
        driver=chosen.driver,
        memory_mb=chosen.memory_mb,
        compute_cap=chosen.compute_cap,
        source=aggregate.source,
        device_count=aggregate.device_count,
        index=chosen.index,
        uuid=chosen.uuid,
        pci_bus_id=chosen.pci_bus_id,
        devices=devices,
    )
    top.notes.extend(aggregate.notes)
    top.notes.append(f"用户指定使用 {chosen.name}")
    return top


def detect_gpu(selection: dict[str, Any] | None = None) -> GpuInfo:
    info = _gpu_from_nvsmi()
    if info.present:
        selected = _apply_selection(info, selection or {})
        return selected or info
    fallback = _gpu_from_registry()
    if fallback.present:
        fallback.notes.extend(info.notes)
        return fallback
    info.notes.extend(fallback.notes)
    return info


def max_cuda_for_driver(driver: str) -> str:
    m = re.match(r"(\d+)\.(\d+)", driver or "")
    if not m:
        return ""
    major = float(f"{m.group(1)}.{m.group(2)}")
    for floor, cuda in _DRIVER_CUDA_FLOOR:
        if major >= floor:
            return cuda
    return "11.8"


def host_ram_mb() -> dict:
    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    try:
        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
        return {
            "totalMb": int(stat.ullTotalPhys // (1024**2)),
            "availableMb": int(stat.ullAvailPhys // (1024**2)),
            "loadPercent": int(stat.dwMemoryLoad),
        }
    except Exception:
        return {"totalMb": 0, "availableMb": 0, "loadPercent": 0}


def disk_info(path: Path) -> dict:
    try:
        usage = shutil.disk_usage(path)
        return {
            "totalBytes": usage.total,
            "freeBytes": usage.free,
            "usedBytes": usage.used,
        }
    except OSError:
        return {"totalBytes": 0, "freeBytes": 0, "usedBytes": 0}


def evaluate(gpu: GpuInfo, ceiling: str | None = None) -> Readiness:
    reasons: list[str] = []
    if not gpu.present:
        return Readiness(
            supported=False,
            level="block",
            title="未检测到 NVIDIA 显卡",
            detail="tela 支持 NVIDIA RTX 30 / 40 / 50 系列；Tesla V100 需专版内核，无法在 CPU 或其他显卡上运行。",
            reasons=["未找到 nvidia-smi 或 NVIDIA 驱动"],
        )

    ceiling = ceiling or max_cuda_for_driver(gpu.driver)
    if gpu.sm_arch is None:
        cc = f"{gpu.compute_cap:.1f}" if gpu.compute_cap is not None else "未知"
        reasons.append(f"计算能力 {cc} 不在支持范围（sm_70 / sm_86 / sm_89 / sm_120 / sm_121）")
    if ceiling and cuda_key(ceiling) < cuda_key(_MIN_CUDA):
        reasons.append(f"驱动 {gpu.driver} 最高支持 CUDA {ceiling}，需要 {_MIN_CUDA}+")

    if reasons:
        return Readiness(
            supported=False,
            level="block",
            title="当前硬件不在 tela 支持范围",
            detail="；".join(reasons) + "。请升级驱动或更换受支持的 RTX 显卡。",
            reasons=reasons,
        )

    detail = f"{gpu.name} · {gpu.memory_mb / 1024:.0f} GB 显存 · 驱动 {gpu.driver}"
    if ceiling:
        detail += f" · 驱动支持 CUDA {ceiling}"
    if gpu.sm_arch == "sm_70":
        detail += "；由B站：上星上上星，制作"
        detail += "\n直达UP：https://space.bilibili.com/3493286683609107 软件免费，如你付费购买请联系退款"
        return Readiness(
            supported=True,
            level="warn",
            title="V100 专版模式",
            detail=detail,
            reasons=[],
        )
    if gpu.memory_mb and gpu.memory_mb < 8 * 1024:
        return Readiness(
            supported=True,
            level="warn",
            title="可以运行，但显存偏小",
            detail=detail + "；建议使用 INT4 权重与 6/8 GB 显存档位。",
            reasons=[],
        )
    return Readiness(
        supported=True,
        level="ok",
        title="硬件就绪",
        detail=detail,
        reasons=[],
    )


def collect(selection: dict[str, Any] | None = None) -> dict:
    gpu = detect_gpu(selection)
    ceiling = max_cuda_for_driver(gpu.driver)
    readiness = evaluate(gpu, ceiling)
    devices = gpu.devices or ([gpu] if gpu.present else [])
    return {
        "gpu": gpu.public(),
        "devices": [device.public() for device in devices],
        "driverCudaCeiling": ceiling,
        "host": host_ram_mb(),
        "readiness": {
            "supported": readiness.supported,
            "level": readiness.level,
            "title": readiness.title,
            "detail": readiness.detail,
            "reasons": readiness.reasons,
        },
        "platform": {
            "os": f"{sys.platform} {os.environ.get('OS', '')}".strip(),
            "python": sys.version.split()[0],
        },
    }
