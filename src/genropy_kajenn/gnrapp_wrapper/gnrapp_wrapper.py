# Copyright 2025 Softwell S.r.l.
# Licensed under the Apache License, Version 2.0

"""GnrAppWrapperMixin — the db of a genropy legacy instance inside a kajenn application.

The routes of a kajenn application that read or write a genropy legacy db need
someone to own its lifecycle: the connection is thread-local and must be closed
on the thread that opened it — the executor thread where the handler ran, not
the loop. kajenn provides exactly that hook (``route_cleanup``, run in the
executor thread by ``make_callable``); this mixin fills it.

The mixin instantiates a ``GnrApp`` and exposes it as ``self.gnr_app``. It
overrides only what it owns — ``route_cleanup`` (close the current thread's
connection) — and never the ``RoutedApplication`` machinery. Direction of
dependency is genropy-kajenn -> kajenn: this imports ``gnr.*``; kajenn never
imports genropy.

An application that exposes routes on the genropy db subclasses
``GnrAppWrapperApplication`` and declares them, or attaches a routing class it
already has in its own constructor::

    class Invoices(GnrAppWrapperApplication):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.route.add_branches({"name": "api", "instance": InvoiceApi(self)})

``GnrAppAuthApplication`` is the authentication application of kajenn
(``_auth``) on a genropy instance: it also accepts the ``Bearer`` tokens of the
table ``adm.api_token``.
"""

from __future__ import annotations

import logging
from typing import Any

from kajenn import AuthApplicationBase, HTTPUnauthorized
from kajenn.auth_app.auth_store import TOKEN_PREFIX
from kajenn.routed_application import RoutedApplication

log = logging.getLogger("genropy_kajenn.gnrapp_wrapper")

__all__ = ["GnrAppAuthApplication", "GnrAppWrapperApplication", "GnrAppWrapperMixin"]


class GnrAppWrapperMixin:
    """Owns a ``GnrApp`` and closes its db connection in the executor thread.

    Mixed before a ``RoutedApplication``: it builds the GnrApp in its own
    ``__init__`` (before delegating to the base),
    exposes it as ``gnr_app``, and fills ``route_cleanup`` to release the
    thread-local db connection after each handler — where it is thread-correct.
    """

    def __init__(self, *, instance: str | None = None, debug: bool = False, **kwargs: Any) -> None:
        """Build the GnrApp, then let the cooperative chain build the application (D16).

        Args:
            instance: genropy instance name (or path) resolved by GnrApp.
            debug: Passed through to GnrApp.
            **kwargs: Forwarded up the chain (code, mount, docs, ...).
        """
        from gnr.app.gnrapp import GnrApp

        if not instance:
            raise ValueError("GnrAppWrapperMixin requires an 'instance'")
        log.info("Creating GnrApp for instance '%s'", instance)
        self._gnr_app = GnrApp(instance, debug=debug)
        log.info("GnrApp '%s' ready", instance)
        super().__init__(**kwargs)  # type: ignore[misc]

    @property
    def gnr_app(self) -> Any:
        """The hosted GnrApp, read by the routes of the application."""
        return self._gnr_app

    def route_cleanup(self) -> None:
        """Close the current thread's db connection after the handler.

        The GnrApp opens its connection thread-local, so it must be closed on
        the executor thread that ran the handler. That is exactly when the core
        calls this: ``RoutedApplication`` wraps every SYNC dispatch in a
        ``try/finally`` that runs it on the pool thread the handler just used
        (``routed_application.py``), after the handler returned or raised. An
        async handler never reaches here — it owns its own awaits.
        """
        db = getattr(self._gnr_app, "db", None)
        if db is not None:
            db.closeConnection()

    def on_shutdown(self) -> None:
        """Release the GnrApp on server stop, then the base."""
        db = getattr(self._gnr_app, "db", None)
        if db is not None:
            db.closeConnection()
        super().on_shutdown()  # type: ignore[misc]


class GnrAppWrapperApplication(GnrAppWrapperMixin, RoutedApplication):
    """A ``RoutedApplication`` hosting a GnrApp, mountable on an AsgiServer.

    MRO: the mixin owns ``__init__``/``route_cleanup``/``on_shutdown``; the base
    owns the routing, the faces and ``_meta``. Subclass it with the routes that
    use ``self.gnr_app``, and mount the subclass with an ``instance``.
    """


class GnrAppAuthApplication(GnrAppWrapperMixin, AuthApplicationBase):
    """The ``_auth`` application of kajenn, with the tokens of ``adm.api_token``.

    Mount it with the code ``_auth`` and an ``instance``. It verifies a
    ``Bearer`` token that does not start with ``gak_`` against the table
    ``adm.api_token`` of the instance. ``AuthApplicationBase`` verifies every
    other credential: a ``gak_`` token and a ``Basic`` header on its own store.

    MRO: the mixin owns the GnrApp, ``route_cleanup`` and ``on_shutdown``; the
    base owns the store, the routes of ``/_auth`` and the login methods.
    """

    def verify_credential(self, credential: str) -> dict[str, Any]:
        """Verify an ``Authorization`` value; ``adm.api_token`` for its ``Bearer`` tokens.

        kajenn sends the whole ``Authorization`` value; the scheme is matched
        case-insensitively. A ``Bearer`` token without the ``gak_`` prefix goes
        to ``validate_token`` of ``adm.api_token``, then a commit records
        ``last_used_ts``. The answer is kajenn's contract
        ``{identity, group, tags, data, valid_until}``. ``data`` is the
        ``validate_token`` result without ``user``, ``auth_tags`` and
        ``user_record`` (``avatar.data`` travels with every bus call), the
        ``<pkg>_`` keys passed through unchanged. An unknown, inactive or
        expired token raises ``HTTPUnauthorized``. Any other credential goes
        to ``AuthApplicationBase.verify_credential``.

        FIXED: the answer's shape (kajenn's contract); ``group`` is the
        ``group_code`` of the ``validate_token`` result. PROVISIONAL: the
        identity of a group token (its description, else ``unknown`` plus its
        hint) until genropy makes the description mandatory and unique.
        """
        scheme, _, token = credential.partition(" ")
        if scheme.lower() != "bearer" or not token or token.startswith(TOKEN_PREFIX):
            return super().verify_credential(credential)
        db = self.gnr_app.db
        tokens = db.table("adm.api_token")
        info = tokens.validate_token(token)
        db.commit()
        if info is None:
            raise HTTPUnauthorized("invalid or expired token")
        record = tokens.record(pkey=info["token_id"]).output("dict")
        expires_ts = record["expires_ts"]
        identity = info.get("user") or info["description"] or f"unknown{record['token_hint'].strip()}"
        return {
            "identity": identity,
            "group": info["group_code"],
            "tags": [tag for tag in (info["auth_tags"] or "").split(",") if tag],
            "data": {key: value for key, value in info.items() if key not in ("user", "auth_tags", "user_record")},
            "valid_until": expires_ts.timestamp() if expires_ts else None,
        }
