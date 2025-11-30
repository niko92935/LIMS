from contextlib import contextmanager
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker
from db_helper import DB_FILE

# canonical DB URL used by all modules
DATABASE_URL = f"sqlite:///{DB_FILE}" if DB_FILE else "sqlite:///lims.db"

engine = create_engine(DATABASE_URL, echo=False, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)

@contextmanager
def get_session():
    """Yield a SQLAlchemy session; caller should use with get_session():"""
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()

# Attempt to create tables if a declarative Base is exported by your models module
try:
    from models import Base  # type: ignore
    Base.metadata.create_all(engine)
    # Lightweight compatibility migration: add missing columns to legacy `users` table
    try:
        inspector = inspect(engine)
        if "users" in inspector.get_table_names():
            existing_cols = {c["name"] for c in inspector.get_columns("users")}

            # Columns introduced by the newer models — add if missing
            needed = [
                ("password_hash", "TEXT"),
                ("full_name", "TEXT"),
                ("email", "TEXT"),
                ("phone", "TEXT"),
                ("is_active", "INTEGER DEFAULT 1"),
            ]

            with engine.connect() as conn:
                for col_name, col_type in needed:
                    if col_name not in existing_cols:
                        try:
                            sql = f"ALTER TABLE users ADD COLUMN {col_name} {col_type}"
                            conn.execute(text(sql))
                            print(f"DB migration: added column users.{col_name}")
                        except Exception as e:
                            # if ALTER TABLE fails, continue — we don't want to block startup
                            print(f"DB migration: failed to add users.{col_name}: {e}")
    except Exception as e:
        # not fatal — keep running even if migration checks failed
        print("DB compatibility check failed:", e)
except Exception:
    # ignore if models/Base not present yet
    pass