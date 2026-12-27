"""Lets ARCON's code load on the home server, which has no Windows.

The abilities that need Windows still understand a request there; far.py lets the PC carry it out. Import this first.
"""

import sys
import types

ON_PC = sys.platform == "win32"


class NotHere(OSError):
    """Something only Windows can do was used on the server."""


class _Missing:
    """Stands for a part of Windows: it can be named and prepared, but not used."""

    def __init__(self, name: str):
        self.__dict__["_name"] = name

    def __getattr__(self, name: str):
        if name.startswith("__"):
            raise AttributeError(name)
        return _Missing(f"{self._name}.{name}")

    def __setattr__(self, name: str, value):
        pass  # "function.restype = ..."

    def __call__(self, *args, **kwargs):
        raise NotHere(f"{self._name} needs the PC")


if not ON_PC:
    import ctypes

    ctypes.WinDLL = lambda name, *args, **kwargs: _Missing(name)
    ctypes.windll = _Missing("windll")
    ctypes.get_last_error = lambda: 0

    class _COMError(Exception):
        pass

    for name in ("winreg", "uiautomation", "comtypes", "comtypes.client"):
        module = types.ModuleType(name)
        module.__getattr__ = _Missing(name).__getattr__  # for "winreg.OpenKey"
        module.__path__ = []
        sys.modules[name] = module
    sys.modules["comtypes"].COMError = _COMError
    sys.modules["comtypes"].CoInitialize = lambda: None
