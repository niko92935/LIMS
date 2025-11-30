# db_helper_orm.py
# ------------------------------------------------------
# SQLAlchemy ORM-based database helper
# ------------------------------------------------------

from sqlalchemy.orm import Session
from sqlalchemy import select
from datetime import datetime
from models import (
    User, Lab, Device, InventoryItem, ActivityLog, AppSetting
)
from database import engine
from contextlib import contextmanager
from db_helper import DB_FILE


# Create session factory
from sqlalchemy.orm import sessionmaker
SessionLocal = sessionmaker(bind=engine)


class DBHelperORM:
    def __init__(self):
        self.session: Session = SessionLocal()

    # ------------------------
    # USER METHODS
    # ------------------------
    def add_user(self, username, password=None, password_hash=None, role="user"):
        user = User(
            username=username,
            password=password,
            password_hash=password_hash,
            role=role
        )
        self.session.add(user)
        self.session.commit()
        return user.id

    def check_user(self, username, password):
        stmt = select(User).where(User.username == username, User.password == password)
        user = self.session.execute(stmt).scalar_one_or_none()
        return user is not None

    # ------------------------
    # LAB METHODS
    # ------------------------
    def add_lab(self, name, location, created_by=None):
        lab = Lab(name=name, location=location, created_by=created_by)
        self.session.add(lab)
        self.session.commit()
        return lab.id

    # ------------------------
    # DEVICE METHODS
    # ------------------------
    def add_device(self, lab_id, name, category, status="Active", desc=None, custom_data=None):
        device = Device(
            lab_id=lab_id,
            name=name,
            category=category,
            status=status,
            desc=desc,
            custom_data=custom_data or {}
        )
        self.session.add(device)
        self.session.commit()
        return device.id

    # ------------------------
    # INVENTORY METHODS
    # ------------------------
    def add_inventory_item(self, lab_id, name, category, quantity=1, status="In-stock", desc=None, custom_data=None):
        item = InventoryItem(
            lab_id=lab_id,
            name=name,
            category=category,
            status=status,
            quantity=quantity,
            desc=desc,
            custom_data=custom_data or {}
        )
        self.session.add(item)
        self.session.commit()
        return item.id

    # ------------------------
    # ACTIVITY LOG METHODS
    # ------------------------
    def log_action(self, user_id, action_type, module_name, target_id=None, old_data=None, new_data=None):
        log = ActivityLog(
            user_id=user_id,
            action_type=action_type,
            module_name=module_name,
            target_id=target_id,
            old_data=old_data,
            new_data=new_data,
            timestamp=datetime.utcnow()
        )
        self.session.add(log)
        self.session.commit()
        return log.id

# Prefer re-using central db_session if available
try:
    from db_session import engine as _engine, SessionLocal
except Exception:
    # fall back to a local engine if central session not present
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    _engine = create_engine(f"sqlite:///{DB_FILE}", connect_args={"check_same_thread": False})
    SessionLocal = sessionmaker(bind=_engine, autoflush=False, autocommit=False)

@contextmanager
def get_session():
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()



