from backend.database.session import normalize_database_url


def test_normalize_postgresql_url_for_psycopg3() -> None:
    source = "postgresql://user:password@host.example/db?sslmode=require"
    assert normalize_database_url(source) == (
        "postgresql+psycopg://user:password@host.example/db?sslmode=require"
    )


def test_normalize_legacy_postgres_url_for_psycopg3() -> None:
    source = "postgres://user:password@host.example/db"
    assert normalize_database_url(source) == "postgresql+psycopg://user:password@host.example/db"


def test_keep_explicit_driver_url_unchanged() -> None:
    source = "postgresql+psycopg://user:password@host.example/db"
    assert normalize_database_url(source) == source


def test_keep_non_postgresql_url_unchanged() -> None:
    source = "sqlite:///./test.db"
    assert normalize_database_url(source) == source
