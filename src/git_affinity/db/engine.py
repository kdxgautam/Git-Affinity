"""Async engine construction and libpq-URL → asyncpg conversion.

Neon (and most hosted Postgres) hand out libpq-style URLs such as
``postgresql://u:p@ep-x-pooler.region.aws.neon.tech/db?sslmode=require&channel_binding=require``.
asyncpg does not understand libpq query parameters, so they are stripped here and
mapped onto asyncpg ``connect_args``:

- ``sslmode=require|verify-ca|verify-full`` or a ``*.neon.tech`` host → verified TLS
  (``ssl.create_default_context()``: certificate chain *and* hostname are checked;
  verification is never disabled).
- ``sslmode=disable`` → no TLS.
- no ``sslmode`` (or ``allow``/``prefer``) and a local host → no TLS;
  a remote host → verified TLS.
- ``channel_binding`` is dropped: asyncpg has no equivalent flag. Verified TLS with
  hostname checking still protects the connection against interception.
- Pooler hosts (``-pooler.`` in the hostname, i.e. PgBouncer in transaction mode) get
  ``statement_cache_size=0`` so asyncpg does not rely on prepared statements surviving
  across transactions. Session advisory locks do not work through such a pooler, so
  ingestion should use the direct URL (``DATABASE_DIRECT_URL``).

The password is never logged; use ``url.render_as_string(hide_password=True)`` when a
URL must be displayed.
"""

from __future__ import annotations

import ssl
from typing import Any

from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from git_affinity.errors import ConfigurationError

ASYNC_DRIVERNAME = "postgresql+asyncpg"

_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_TLS_REQUIRED_MODES = frozenset({"require", "verify-ca", "verify-full"})
_KNOWN_SSLMODES = frozenset({"disable", "allow", "prefer", *_TLS_REQUIRED_MODES})

# libpq-only connection parameters that asyncpg would reject as unknown keyword
# arguments (SQLAlchemy forwards remaining query parameters to asyncpg.connect()).
_LIBPQ_PARAMS = frozenset(
    {
        "sslmode",
        "channel_binding",
        "sslrootcert",
        "sslcert",
        "sslkey",
        "sslcrl",
        "sslcrldir",
        "sslpassword",
        "sslsni",
        "sslcompression",
        "ssl_min_protocol_version",
        "ssl_max_protocol_version",
        "gssencmode",
        "krbsrvname",
        "gsslib",
        "requirepeer",
        "requiressl",
        "target_session_attrs",
        "options",
        "connect_timeout",
        "keepalives",
        "keepalives_idle",
        "keepalives_interval",
        "keepalives_count",
        "tcp_user_timeout",
        "application_name",
        "fallback_application_name",
        "client_encoding",
        "service",
        "passfile",
        "hostaddr",
        "load_balance_hosts",
    }
)


def _single(value: str | tuple[str, ...] | None) -> str | None:
    if isinstance(value, tuple):
        return value[-1] if value else None
    return value


def is_local_host(host: str | None) -> bool:
    """True for loopback hosts and Unix-socket connections (no host)."""
    if host is None or host == "" or host.startswith("/"):
        return True
    return host.lower().strip("[]") in _LOCAL_HOSTS


def _verified_tls_context(cafile: str | None) -> ssl.SSLContext:
    context = ssl.create_default_context(cafile=cafile)
    # create_default_context already sets these; asserted explicitly so a future
    # refactor cannot silently weaken verification.
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    return context


def prepare_async_url(url: str) -> tuple[URL, dict[str, Any]]:
    """Convert a libpq/SQLAlchemy Postgres URL into an asyncpg URL plus connect_args.

    Raises ConfigurationError (without echoing the URL) for unsupported schemes or
    an unknown ``sslmode``.
    """
    try:
        parsed = make_url(url)
    except ArgumentError as exc:
        raise ConfigurationError("database URL could not be parsed") from exc

    backend = parsed.drivername.split("+", 1)[0]
    if backend not in {"postgresql", "postgres"}:
        raise ConfigurationError(f"unsupported database scheme {backend!r}; expected postgresql")

    query = parsed.query
    sslmode = (_single(query.get("sslmode")) or "").lower() or None
    if sslmode is not None and sslmode not in _KNOWN_SSLMODES:
        raise ConfigurationError(f"unsupported sslmode {sslmode!r}")
    sslrootcert = _single(query.get("sslrootcert"))
    application_name = _single(query.get("application_name"))

    host = parsed.host
    host_lower = (host or "").lower()
    is_neon = host_lower.endswith(".neon.tech")
    is_pooler = "-pooler." in host_lower

    connect_args: dict[str, Any] = {}
    if is_neon or sslmode in _TLS_REQUIRED_MODES:
        use_tls = True
    elif sslmode == "disable":
        use_tls = False
    else:  # no sslmode, "allow" or "prefer": decide by locality
        use_tls = not is_local_host(host)

    if use_tls:
        cafile = sslrootcert if sslrootcert and sslrootcert != "system" else None
        connect_args["ssl"] = _verified_tls_context(cafile)
    else:
        connect_args["ssl"] = False

    if is_pooler:
        connect_args["statement_cache_size"] = 0
    if application_name:
        connect_args["server_settings"] = {"application_name": application_name}
    connect_timeout = _single(query.get("connect_timeout"))
    if connect_timeout:
        try:
            connect_args["timeout"] = float(connect_timeout)
        except ValueError as exc:
            raise ConfigurationError("connect_timeout must be a number of seconds") from exc

    converted = parsed.set(drivername=ASYNC_DRIVERNAME).difference_update_query(
        [key for key in query if key in _LIBPQ_PARAMS]
    )
    if is_pooler and "prepared_statement_cache_size" not in converted.query:
        # SQLAlchemy's asyncpg adapter keeps its own prepared-statement cache.
        converted = converted.update_query_dict({"prepared_statement_cache_size": "0"})
    return converted, connect_args


def create_engine(
    url: str, *, pool_size: int = 5, echo: bool = False, pool_timeout: float = 30
) -> AsyncEngine:
    """Create the application AsyncEngine (pre-ping enabled, asyncpg driver)."""
    async_url, connect_args = prepare_async_url(url)
    return create_async_engine(
        async_url,
        pool_size=pool_size,
        max_overflow=max(2, pool_size // 2),
        pool_timeout=pool_timeout,
        hide_parameters=True,
        pool_pre_ping=True,
        pool_recycle=1800,
        echo=echo,
        connect_args=connect_args,
    )
