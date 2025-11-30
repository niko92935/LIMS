from sqlalchemy import Column, Integer, String, DateTime
from sqlalchemy.orm import declarative_base

# single declarative base for all models — engine/session lives in db_session.py
Base = declarative_base()
