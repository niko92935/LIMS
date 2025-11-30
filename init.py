# init.py
# ------------------------------------------------------
# Initializes database schema
try:
    from db_session import engine
    from models import Base  # type: ignore
    Base.metadata.create_all(bind=engine)
except Exception:
    # ignore if models or db_session are not yet available
    pass
