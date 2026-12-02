# Claude Code Instructions - genropy-kajenn

**Parent Document**: This project follows all policies from the central [kajenn-meta CLAUDE.md](https://github.com/kajenn-org/kajenn-meta/blob/main/CLAUDE.md)

Read the parent document first for: language policy (English only), git commit authorship
rules (no Claude co-author), development status lifecycle, standardization requirements,
coding style, mypy policy (advisory, never blocking), and all general policies.

## Project-Specific Context

### Current Status
- **Development Status**: Beta (`Development Status :: 4 - Beta`)
- **Version**: 0.5.2
- **Python**: >= 3.11
- **Build**: hatchling, src/ layout, `py.typed`
- **Has Implementation Code**: Yes

### Project Purpose

**genropy-kajenn** is the daemon-less bridge that serves genropy legacy (synchronous)
sites on top of [kajenn](https://github.com/kajenn-org/kajenn) and the SPA pool of
[kajenn-orchestra](https://github.com/kajenn-org/kajenn-orchestra). It is born from
genropy-asgi `29008fa`, without history, the way kajenn was born from genro-asgi.

- **Naming**: package `genropy-kajenn` (PyPI, hyphen) · import `genropy_kajenn` (underscore).
- Depends on `kajenn` and `kajenn-orchestra` as libraries. What `src/` imports from them:
  - `kajenn`: `AsgiServer`, `AuthApplicationBase`, `HTTPUnauthorized`; from submodules
    `AsgiConfigBuilder` (`kajenn.config`), `RoutedApplication` (`kajenn.routed_application`),
    `TOKEN_PREFIX` (`kajenn.auth_app.auth_store`).
  - `kajenn_orchestra`: `ConfigurationProfilesApplication`, `RegisterRegistry`, `PageRow`;
    from submodules `SpaCommander`, `SpaWorker` (`kajenn_orchestra.orchestration`),
    `CommanderEnvelopeHandler` (`.orchestration.envelope_handler`), `RequestSlot`
    (`.orchestration.spa_worker`), `CommanderCallFailed` (`.orchestration.worker_connector`),
    `SpaApplication` (`kajenn_orchestra.spa_app`), `SpaConsoleMcpApplication`
    (`kajenn_orchestra.spa_console`).
- genropy itself is a **runtime** requirement (the worker runs a `GnrWsgiSite`) and is not
  declared in `dependencies`: it is installed and configured outside this package. Four
  modules do import `gnr.*` at the top of the file — `spa/genropy_register.py`,
  `spa/legacy_bag.py`, `siteregister/global_store_adapter.py`,
  `siteregister/siteregister_client.py` — so importing them without genropy raises.

### Architecture (rebased on the new core, 2026-08 — `bridge-rebase-new-core`)

- **Front** (`GenropySpaApplication` on the core's `SpaApplication`): ROOT mount (`""`),
  serves `/metrics` natively and forwards site paths to the pool. The pool is born at
  startup from OUR recipe (`spa/config.py`): `orchestration().commander(...)` + ONE
  `group(worker_class=GenropyWorker, ...)` — genro-asgi 0.36 put the pool under the
  application's `orchestration` node, so the path is
  `applications.site.orchestration.commander`. The debug door mounts the core console on
  `_console` when `KAJENN_CONSOLE` is set (mounting IS the gate).
- **Commander** (`GenropySpaCommander` on the core's `SpaCommander`, `spa/genropy_spa_commander.py`,
  #8 / genropy/genro-asgi#59): the vertex with the site's desk. `DeliveryDesk` (`spa/delivery_desk.py`,
  with `SubscriptionIndex`) is the `delivery` branch of the commander's dispatcher —
  `/commander/delivery/{subscribe_table,exchange,deposit,on_datachange}`; `GenropyCommanderEnvelopeHandler`
  is the envelope layer whose `on_new_page` hands the announced `table_subscriptions` to
  `record_page_table_subscriptions`; `on_worker_presented` and `broadcast_subscribed_tables` push the
  source filter down as the order `/commander/delivery/subscribed_tables`; the drop verbs reach the desk.
  `GenropySpaApplication.commander_class` names it.
- **Worker** (`GenropyWorker` on the core's `SpaWorker`): a child process hosting the
  `GnrWsgiSite`; registers user/connection/page items, runs the site in a thread. Carries the
  site's data-plane verbs (`setStoreSubscription`, `subscribeTable`, `notifyDbEvents`,
  `set_datachange`, `reset_datachanges`, `drop_datachanges`, `collect_page`), the request slot
  with the deposits (`GenropyRequestSlot`), the `delivery` orders (`DeliveryOrders`) and the
  `subscribed_tables` filter. `GenropyRegistry` / `GenropyPageRow` (`spa/genropy_register.py`)
  are its registry and its page row: legacy Bag stores, the row queue, the three subscription
  sets, the `user_view`.
- **Register client** (`GenropyRegisterClient`, `siteregister/`): the in-process fake of
  the `gnr.web.daemon` client — the surface the site calls. Reads are worker-local;
  cross-worker delivery rides the end-of-request exchange with the commander's desk.
  The daemon override engages ONLY with `GNR_DAEMON_PROVIDER=genropy-kajenn` (genropy #1070).
- **GnrApp wrapper** (`GnrAppWrapperApplication`, `gnrapp_wrapper/`): a separate, smaller
  thing — the legacy db inside a kajenn `RoutedApplication`; unrelated to the SPA pool.
  `GnrAppAuthApplication` is the same mixin on kajenn's `AuthApplicationBase`: mounted as
  `_auth`, it verifies the `Bearer` tokens of `adm.api_token` in `verify_credential` (#28).

### Cemented decisions — DO NOT reopen

- **One identity** (owner, 2026-08-22): the routing cookie is `spa_connection_id` and
  carries the connection id the SITE itself creates (24h, `HttpOnly; SameSite=Lax`).
  The front mints nothing; it writes the cookie only when the reply names a different id.
  Dead ancestors: `gnr_cid`, `sticky_cid`, the genropy session-cookie decoder.
- **Site-facing semantics imitate pre_refactoring in full** (owner, 2026-08-19). The one
  licensed divergence is the worker->commander dialogue. The bridge changes BASE, not
  semantics.
- **No worker-count selector** (Phase 2, 2026-08-21): the pool always runs and sizes
  itself (`worker_max_number`); `workers=`, `--workers`, `KAJENN_WORKERS` are dead.
- **Population maps live on the commander** (`user_map`, `connection_user_map`,
  `page_connection_map`); the bridge's register reads are worker-local — the site-wide
  read is core work, tracked as S1 in `temp/problemi_kajenn_dal_ponte_2026-08-22.md`.
- **`drop_page` keeps `cascade=` on the bridge** and composes the no-climb drop from the
  registry pieces (D7, 2026-08-20); the core keeps the `*_register` names, the bridge
  exposes `user_items`/`connection_items`/`page_items` as translating properties (§7a).

### Project-Specific Guidelines

- Tests use the **public API only** — never wire internal registry state by hand; build state
  by making lifecycle events happen (on a live lane: `SiteLane.verb` in `tests/lane.py`).
- Docstrings declare what is PROVISIONAL and what is FIXED.
- Verify live state (git/tests/PyPI) before asserting — never trust cache.

### Related Documentation

- The data plane (datachanges, table subscriptions, dbevents): `docs/internal/datachanges.md`
  and `docs/internal/dbevents.md`.
- The pool and its internals: `docs/the-pool.rst`, `docs/internal/pool-internals.rst`.
- What is built today: `docs/architecture/overview.md`.
- The migration that created this repository: `kajenn-meta/MIGRATION_PLAN.md`, Phase 9.

---

**All general policies are inherited from the parent document: [kajenn-meta CLAUDE.md](https://github.com/kajenn-org/kajenn-meta/blob/main/CLAUDE.md)**
