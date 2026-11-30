from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.config import settings


def normalize_database_url(database_url: str) -> str:
    """Use psycopg 3 explicitly for PostgreSQL URLs supplied by cloud providers.

    Neon commonly supplies postgresql:// URLs. Without an explicit driver,
    SQLAlchemy may try to load psycopg2, which is not installed here.
    """
    if database_url.startswith("postgres://"):
        return "postgresql+psycopg://" + database_url[len("postgres://"):]
    if database_url.startswith("postgresql://"):
        return "postgresql+psycopg://" + database_url[len("postgresql://"):]
    return database_url


engine = create_engine(
    normalize_database_url(settings.database_url),
    pool_pre_ping=True,
    pool_recycle=1800,
)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
)


def get_db():
    """FastAPI dependency that provides one database session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
