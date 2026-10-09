"""Filename encoding helpers.

Python represents undecodable filename bytes with surrogate escapes. SQLite
TEXT must be valid UTF-8, so such names are stored twice: a display-safe
version (invalid bytes replaced with U+FFFD) in ``name`` and the exact bytes
in ``name_raw``.
"""

from __future__ import annotations

import os

MAX_EXT_LEN = 16


def split_name(fs_name: str) -> tuple[str, bytes | None]:
    """Return ``(display_name, raw_bytes_or_None)`` for an OS filename."""
    try:
        fs_name.encode("utf-8")
    except UnicodeEncodeError:
        raw = os.fsencode(fs_name)
        return raw.decode("utf-8", "replace"), raw
    return fs_name, None


def join_name(name: str, name_raw: bytes | None) -> str:
    """Inverse of :func:`split_name`: the OS filename (surrogate-escaped str)."""
    if name_raw is not None:
        return os.fsdecode(bytes(name_raw))
    return name


def name_key(name: str, name_raw: bytes | None) -> bytes:
    """Exact on-disk identity of a name, used to match cache rows to disk."""
    if name_raw is not None:
        return bytes(name_raw)
    return name.encode("utf-8")


def extension(name: str) -> str:
    """Lower-case extension without the dot ('' if none).

    Dotfiles such as ``.bashrc`` have no extension.
    """
    dot = name.rfind(".")
    if dot <= 0 or dot == len(name) - 1:
        return ""
    ext = name[dot + 1 :].lower()
    if len(ext) > MAX_EXT_LEN or " " in ext:
        return ""
    return ext


class InvalidName(ValueError):
    pass


def validate_new_name(name: str) -> str:
    """Validate a user-supplied single path component for create/rename."""
    if not isinstance(name, str):
        raise InvalidName("Name must be a string")
    if name in ("", ".", ".."):
        raise InvalidName("Name is empty or reserved")
    if "/" in name or "\x00" in name:
        raise InvalidName("Name must not contain '/' or NUL characters")
    if name.strip() == "":
        raise InvalidName("Name must not be only whitespace")
    if len(os.fsencode(name)) > 255:
        raise InvalidName("Name is too long (maximum 255 bytes)")
    return name
