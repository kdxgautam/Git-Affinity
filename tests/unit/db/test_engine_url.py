"""URL conversion tests (no database). Hosts/passwords below are fake."""

from __future__ import annotations

import ssl

import pytest

from git_affinity.db.engine import create_engine, is_local_host, prepare_async_url
from git_affinity.errors import ConfigurationError

NEON_DIRECT = (
    "postgresql://user:s3cret@ep-cool-name-123456.us-east-2.aws.neon.tech/neondb"
    "?sslmode=require&channel_binding=require"
)
NEON_POOLER = (
    "postgresql://user:s3cret@ep-cool-name-123456-pooler.us-east-2.aws.neon.tech/neondb"
    "?sslmode=require&channel_binding=require"
)


def _assert_verified(context: object) -> None:
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode is ssl.CERT_REQUIRED
    assert context.check_hostname is True


def test_neon_url_gets_asyncpg_driver_and_verified_tls() -> None:
    url, connect_args = prepare_async_url(NEON_DIRECT)
    assert url.drivername == "postgresql+asyncpg"
    assert url.host == "ep-cool-name-123456.us-east-2.aws.neon.tech"
    assert url.database == "neondb"
    assert url.username == "user"
    assert url.password == "s3cret"
    assert dict(url.query) == {}
    _assert_verified(connect_args["ssl"])
    assert "statement_cache_size" not in connect_args


def test_neon_host_without_sslmode_still_uses_verified_tls() -> None:
    _, connect_args = prepare_async_url("postgresql://u:p@ep-x.eu-central-1.aws.neon.tech/db")
    _assert_verified(connect_args["ssl"])


def test_pooler_disables_statement_cache() -> None:
    url, connect_args = prepare_async_url(NEON_POOLER)
    assert connect_args["statement_cache_size"] == 0
    assert dict(url.query) == {"prepared_statement_cache_size": "0"}
    _assert_verified(connect_args["ssl"])


def test_localhost_without_sslmode_uses_no_tls() -> None:
    for host in ("localhost", "127.0.0.1", "[::1]"):
        url, connect_args = prepare_async_url(f"postgresql://u:p@{host}:55432/git_affinity_test")
        assert url.drivername == "postgresql+asyncpg"
        assert url.port == 55432
        assert connect_args == {"ssl": False}


def test_sslmode_disable_turns_tls_off_even_for_remote_hosts() -> None:
    url, connect_args = prepare_async_url("postgres://u:p@db.example.com/app?sslmode=disable")
    assert url.drivername == "postgresql+asyncpg"
    assert dict(url.query) == {}
    assert connect_args["ssl"] is False


def test_remote_host_without_sslmode_uses_verified_tls() -> None:
    _, connect_args = prepare_async_url("postgresql://u:p@db.example.com/app")
    _assert_verified(connect_args["ssl"])


@pytest.mark.parametrize("mode", ["require", "verify-ca", "verify-full"])
def test_tls_modes_on_localhost_still_verify(mode: str) -> None:
    _, connect_args = prepare_async_url(f"postgresql://u:p@localhost/db?sslmode={mode}")
    _assert_verified(connect_args["ssl"])


@pytest.mark.parametrize("mode", ["prefer", "allow"])
def test_opportunistic_modes_decide_by_locality(mode: str) -> None:
    _, local = prepare_async_url(f"postgresql://u:p@localhost/db?sslmode={mode}")
    _, remote = prepare_async_url(f"postgresql://u:p@db.example.com/db?sslmode={mode}")
    assert local["ssl"] is False
    _assert_verified(remote["ssl"])


def test_libpq_params_stripped_and_mapped() -> None:
    url, connect_args = prepare_async_url(
        "postgresql+psycopg://u:p@localhost/db?sslmode=disable&target_session_attrs=read-write"
        "&options=-c%20search_path%3Dx&application_name=ga&connect_timeout=7"
        "&gssencmode=disable"
    )
    assert url.drivername == "postgresql+asyncpg"
    assert dict(url.query) == {}
    assert connect_args["server_settings"] == {"application_name": "ga"}
    assert connect_args["timeout"] == 7.0


def test_non_postgres_scheme_rejected_without_echoing_url() -> None:
    with pytest.raises(ConfigurationError) as excinfo:
        prepare_async_url("mysql://u:topsecret@localhost/db")
    assert "topsecret" not in str(excinfo.value)


def test_unknown_sslmode_rejected() -> None:
    with pytest.raises(ConfigurationError, match="sslmode"):
        prepare_async_url("postgresql://u:p@localhost/db?sslmode=bogus")


def test_unparseable_url_rejected_without_echoing() -> None:
    with pytest.raises(ConfigurationError) as excinfo:
        prepare_async_url("not a url with secret")
    assert "secret" not in str(excinfo.value)


def test_is_local_host() -> None:
    assert is_local_host(None)
    assert is_local_host("/var/run/postgresql")
    assert is_local_host("LOCALHOST")
    assert not is_local_host("10.0.0.5")


async def test_create_engine_hides_password_and_uses_asyncpg() -> None:
    engine = create_engine(NEON_DIRECT, pool_size=3)
    try:
        assert engine.url.drivername == "postgresql+asyncpg"
        assert "s3cret" not in repr(engine)
        assert "s3cret" not in engine.url.render_as_string(hide_password=True)
        assert engine.pool.size() == 3  # type: ignore[attr-defined]  # QueuePool API
    finally:
        await engine.dispose()
