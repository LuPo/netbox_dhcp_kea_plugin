"""The plugin's views, split by area.

Importing the package imports every module, and so registers every view
with ``register_model_view``.
"""

from . import client_classes, ddns, ha, hooks, options, servers, stork, subnets  # noqa: F401
