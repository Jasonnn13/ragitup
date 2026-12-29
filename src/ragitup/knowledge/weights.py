"""Loads the model files of RapidOCR, which PyTorch does not load safely.

They have the format from before PyTorch 1.6. PyTorch only opens those in a way that also runs
code from the file. This reader accepts nothing but numbers.
"""

import pickle
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import torch

_ALLOWED = {("collections", "OrderedDict"), ("torch._utils", "_rebuild_tensor_v2")}


class _NumbersOnly(pickle.Unpickler):
    def find_class(self, module: str, name: str) -> Any:
        if (module, name) not in _ALLOWED:
            raise pickle.UnpicklingError(f"{module}.{name} is not allowed in a model file.")
        return super().find_class(module, name)


def _load(file: Any, **options: Any) -> Any:
    return _NumbersOnly(file, **options).load()


def load_weights(path: Path, map_location: str = "cpu", weights_only: bool = True) -> Any:
    """Load a file in the old format. Has the parameters that RapidOCR gives torch.load."""
    numbers_only = SimpleNamespace(__name__="pickle", Unpickler=_NumbersOnly, load=_load)
    return torch.load(  # noqa: S614
        path, map_location=map_location, pickle_module=numbers_only, weights_only=False
    )
