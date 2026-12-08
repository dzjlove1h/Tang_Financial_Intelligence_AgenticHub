"""Local adapters for authorized files. Wire formats share a source-scoped content ID space."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel, Field, HttpUrl

from .providers import ManualInput


class AccountMismatch(ValueError):
    """The supplied page cannot be attributed to the selected source."""


@dataclass(frozen=True)
class ImportSource:
    id: UUID
    platform: str
    handle: str | None
    external_account_id: str | None


class ResolvedPage:
    """A resolved account's ordered IDs and detail records, including identical repeats."""

    def __init__(self, documents: Iterable[ManualInput]):
        self._ids: list[str] = []
        self._details: dict[str, ManualInput] = {}
        for document in documents:
            key = document.external_content_id
            if not key:
                raise AccountMismatch("A page entry needs a stable content ID")
            if key in self._details and self._details[key] != document:
                raise ValueError("A content ID has conflicting details within this page")
            self._ids.append(key)
            self._details[key] = document

    def list_ids(self) -> list[str]:
        return self._ids.copy()

    def get_detail(self, content_id: str) -> ManualInput:
        return self._details[content_id]


class ImportAdapter(Protocol):
    operation_id: UUID

    def resolve_account(self, source: ImportSource) -> ResolvedPage: ...


class ExportUser(BaseModel):
    id: str = Field(pattern=r"^[0-9]{1,30}$")
    username: str = Field(pattern=r"^[A-Za-z0-9_]{1,15}$")


class Includes(BaseModel):
    users: list[ExportUser] = Field(min_length=1, max_length=1000)


class ExportPost(BaseModel):
    id: str = Field(pattern=r"^[0-9]{1,30}$")
    author_id: str
    text: str = Field(min_length=1, max_length=100000)
    created_at: datetime | None = None


class TimelinePage(BaseModel):
    data: list[ExportPost] = Field(max_length=100)
    includes: Includes


class AuthorizedExport(BaseModel):
    operation_id: UUID
    retention_basis: str = Field(min_length=1, max_length=500)
    page: TimelinePage

    def resolve_account(self, source: ImportSource) -> ResolvedPage:
        if source.platform != "x" or not (source.handle or source.external_account_id):
            raise AccountMismatch("Select an X source with a username or platform account ID")
        names = {user.id: user.username for user in self.page.includes.users}
        if any(names[user.id] != user.username for user in self.page.includes.users):
            raise AccountMismatch("Conflicting usernames for one author ID")
        documents = []
        for post in self.page.data:
            name = names.get(post.author_id)
            matches = (
                post.author_id == source.external_account_id
                if source.external_account_id
                else name and name.casefold() == source.handle.lstrip("@").casefold()
            )
            if not name or not matches:
                raise AccountMismatch("Post author does not match the selected account")
            documents.append(
                ManualInput(
                    platform="x",
                    source_ref=str(source.id),
                    external_content_id=post.id,
                    body_text=post.text,
                    source_url=HttpUrl(f"https://x.com/{name}/status/{post.id}"),
                    published_at=post.created_at,
                    retention_basis=self.retention_basis,
                )
            )
        return ResolvedPage(documents)


class PageDocument(ManualInput):
    external_content_id: str = Field(min_length=1, max_length=500)


class NormalizedExport(BaseModel):
    operation_id: UUID
    documents: list[PageDocument] = Field(max_length=100)

    def resolve_account(self, source: ImportSource) -> ResolvedPage:
        if any(
            doc.platform != source.platform or doc.source_ref != str(source.id)
            for doc in self.documents
        ):
            raise AccountMismatch("Document source or platform does not match")
        return ResolvedPage(self.documents)
