"""Errors raised by dockergraph for unusable input."""

from __future__ import annotations


class DockergraphError(Exception):
    """Base class for errors reported as ``dockergraph: <message>``."""


class InputError(DockergraphError):
    """A path could not be read, decoded or used."""
