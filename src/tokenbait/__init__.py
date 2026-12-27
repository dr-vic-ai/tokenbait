"""tokenbait: offline canary token planting and lexical leak detection.

The package is deliberately dependency free.  YAML context files and manifests
are read and written with :mod:`tokenbait.yamllite`, a small YAML subset
implementation; if PyYAML happens to be installed it is used instead (see
:func:`tokenbait.injector.load_context`).
"""

from __future__ import annotations

__version__ = "0.1.0"

__all__ = ["__version__"]
