from __future__ import annotations

import sys
from typing import TYPE_CHECKING

if sys.version_info >= (3, 12):
    from typing import override
else:
    from typing_extensions import override

if sys.version_info >= (3, 11):
    from typing import Never
else:
    from typing_extensions import Never

if TYPE_CHECKING or sys.version_info >= (3, 11):
    from logging import LoggerAdapter
else:
    import logging
    from typing import Generic, TypeVar

    _L = TypeVar("_L")

    class LoggerAdapter(logging.LoggerAdapter, Generic[_L]):
        """``logging.LoggerAdapter`` that can be subscripted, as it can on Python 3.11 and later."""


__all__ = [
    "LoggerAdapter",
    "Never",
    "override",
]
