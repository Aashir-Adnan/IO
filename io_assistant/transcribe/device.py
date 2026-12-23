"""Where faster-whisper runs. CUDA only if CTranslate2 sees a device AND the
CUDA 12 libraries it needs actually load (they are an optional extra); else CPU.
No torch needed — it is not a dependency."""
from __future__ import annotations

import ctypes
import sys

__all__ = ["pick"]


def _cuda_usable() -> bool:
    try:
        import ctranslate2

        if ctranslate2.get_cuda_device_count() < 1:
            return False
        ctypes.CDLL("cublas64_12.dll" if sys.platform == "win32" else "libcublas.so.12")
        return True
    except Exception:  # noqa: BLE001 — any failure means "use the CPU"
        return False


def pick() -> tuple[str, str]:
    return ("cuda", "int8_float16") if _cuda_usable() else ("cpu", "int8")
