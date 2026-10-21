"""plextube: YouTube channels into a Plex TV-show library."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("plextube")
except PackageNotFoundError:  # running from a checkout without an install
    __version__ = "0.0.0"
