"""Runs at the start of every Python on this machine (user variable PYTHONPATH).

Does nothing until huggingface_hub is imported; then hf_guard.py wraps its upload calls.
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))


class _Loader(object):
    def __init__(self, loader):
        self._loader = loader

    def __getattr__(self, name):
        return getattr(self._loader, name)

    def create_module(self, spec):
        return self._loader.create_module(spec)

    def exec_module(self, module):
        self._loader.exec_module(module)
        guard = sys.modules.get("_hf_guard")
        if guard is None:
            import importlib.util
            path = os.path.join(os.path.dirname(_HERE), "hf_guard.py")
            spec = importlib.util.spec_from_file_location("_hf_guard", path)
            guard = importlib.util.module_from_spec(spec)
            # An error here fails the import of huggingface_hub: no guard, no upload.
            spec.loader.exec_module(guard)
            sys.modules["_hf_guard"] = guard
        guard.patch(module)


class _Finder(object):
    NAMES = ("huggingface_hub._commit_api", "huggingface_hub.hf_api")

    def find_spec(self, name, path=None, target=None):
        if name not in self.NAMES:
            return None
        for finder in sys.meta_path:
            if finder is self or not hasattr(finder, "find_spec"):
                continue
            spec = finder.find_spec(name, path, target)
            if spec is not None:
                if spec.loader is not None:
                    spec.loader = _Loader(spec.loader)
                return spec
        return None


if sys.version_info >= (3, 7):
    sys.meta_path.insert(0, _Finder())

# This file hides an environment's own sitecustomize: run that one too.
for _p in sys.path:
    _f = os.path.join(_p or ".", "sitecustomize.py")
    if _p and os.path.abspath(_p) != _HERE and os.path.isfile(_f):
        with open(_f, "rb") as _h:
            exec(compile(_h.read(), _f, "exec"), {"__name__": "sitecustomize", "__file__": _f})
        break
