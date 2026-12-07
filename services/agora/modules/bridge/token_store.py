"""Where Mastodon per-user tokens live. The DB store uses its own short session so the bridge stays DB-agnostic."""
from __future__ import annotations

from typing import Protocol

from sqlalchemy import select


class TokenStore(Protocol):
    def get(self, account_id: str) -> str | None: ...
    def set(self, account_id: str, token: str) -> None: ...
    def delete(self, account_id: str) -> None: ...


class InMemoryTokenStore:
    def __init__(self) -> None:
        self._t: dict[str, str] = {}

    def get(self, account_id: str) -> str | None:
        return self._t.get(account_id)

    def set(self, account_id: str, token: str) -> None:
        self._t[account_id] = token

    def delete(self, account_id: str) -> None:
        self._t.pop(account_id, None)


class DbTokenStore:
    def get(self, account_id: str) -> str | None:
        from agora.core.crypto import open_secret
        from agora.core.db import session_factory

        from .models import MastodonToken

        with session_factory()() as s:
            stored = s.execute(select(MastodonToken.token).where(MastodonToken.account_id == account_id)).scalar_one_or_none()
            return open_secret(stored)  # encrypted at rest; legacy plaintext rows are still readable

    def set(self, account_id: str, token: str) -> None:
        from agora.core.crypto import seal_secret
        from agora.core.db import session_factory

        from .models import MastodonToken

        sealed = seal_secret(token)
        with session_factory()() as s:
            row = s.execute(select(MastodonToken).where(MastodonToken.account_id == account_id)).scalar_one_or_none()
            if row is None:
                s.add(MastodonToken(account_id=account_id, token=sealed))
            else:
                row.token = sealed
            s.commit()

    def delete(self, account_id: str) -> None:
        from agora.core.db import session_factory

        from .models import MastodonToken

        with session_factory()() as s:
            row = s.execute(select(MastodonToken).where(MastodonToken.account_id == account_id)).scalar_one_or_none()
            if row is not None:
                s.delete(row)
                s.commit()
