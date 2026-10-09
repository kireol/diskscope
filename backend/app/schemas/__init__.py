"""Request bodies for the REST API (validated by Pydantic)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RootCreate(_Body):
    name: str = Field(min_length=1, max_length=100)
    path: str = Field(min_length=1, max_length=4096)
    enabled: bool = True
    allow_writes: bool = False


class RootUpdate(_Body):
    name: str | None = Field(None, min_length=1, max_length=100)
    path: str | None = Field(None, min_length=1, max_length=4096)
    enabled: bool | None = None
    allow_writes: bool | None = None


class ScanRequest(_Body):
    root_id: int | None = None
    force: bool = False
    # Rescan only this directory's subtree (requires root_id).
    entry_id: int | None = None


EntryIds = Field(min_length=1, max_length=10_000)


class DeleteRequest(_Body):
    entry_ids: list[int] = EntryIds
    recursive: bool = False
    confirm: bool = Field(description="Must be true; guards against accidental calls")


class RenameRequest(_Body):
    entry_id: int
    new_name: str = Field(min_length=1, max_length=1024)
    overwrite: bool = False


class TransferRequest(_Body):
    entry_ids: list[int] = EntryIds
    dest_id: int
    overwrite: bool = False
    new_name: str | None = Field(None, min_length=1, max_length=1024)


class MkdirRequest(_Body):
    parent_id: int
    name: str = Field(min_length=1, max_length=1024)


class LoginRequest(_Body):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=1024)


class UserCreate(_Body):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=1024)


class PasswordChange(_Body):
    password: str = Field(min_length=1, max_length=1024)
