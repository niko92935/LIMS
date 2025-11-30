"""
Unified models.py
Combines your original SQLAlchemy models (Device / InventoryItem / ActivityLog / AppSetting)
with the SQLite-compatible tables used by the raw db_helper (labs with meta JSON, subfields,
assets, logs, meta_kv, components). This file uses `Base` from your existing database.py.

Password strategy chosen: Option C (both plaintext `password` for compatibility and
`password_hash` for a future migration). The ORM models include clear relationships and
cascades so the DBHelper ORM can use them directly.

Drop this file into your project and keep your existing database.py (which must expose
`Base` and `engine`).
"""

from datetime import datetime
from sqlalchemy import (
    Column,
    Integer,
    String,
    DateTime,
    ForeignKey,
    Text,
    JSON,
    Boolean,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from database import Base  # shared declarative base used app-wide

# ------------------------------------------------------------------
# Users
# ------------------------------------------------------------------
class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    username = Column(String, unique=True, nullable=False)
    # Option C: keep both plaintext and hash columns for migration
    password = Column(String, nullable=True)        # legacy / compatibility
    password_hash = Column(String, nullable=True)   # modern hashed password

    # Keep the deprecated `role` string for backwards compatibility with
    # older code. Prefer the many-to-many `roles` relationship below.
    role = Column(String, default="user")
    # Optional lab assignment: when set, the user is restricted to that lab
    lab_id = Column(Integer, ForeignKey("labs.id"), nullable=True)

    # richer user profile and capabilities
    full_name = Column(String, nullable=True)
    email = Column(String, nullable=True)
    phone = Column(String, nullable=True)
    is_active = Column(Boolean, default=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # relationships (activity logs etc.)
    activity_logs = relationship("ActivityLog", back_populates="user", cascade="all, delete-orphan")

    # optional assigned lab relationship
    # Specify foreign_keys to disambiguate relationship mapping because
    # Lab.created_by -> users.id also creates another FK path between
    # users and labs. Explicitly tell SQLAlchemy that User.lab uses
    # User.lab_id as the foreign key to Lab.id.
    lab = relationship("Lab", backref="assigned_users", foreign_keys=[lab_id])

    # Many-to-many relationships to roles and permissions
    roles = relationship("Role", secondary="user_roles", back_populates="users")
    user_permissions = relationship("UserPermission", back_populates="user", cascade="all, delete-orphan")
    # convenience direct relationship to Permission objects
    permissions = relationship("Permission", secondary="user_permissions", back_populates="users", overlaps="user_permissions")

    def __repr__(self):
        return f"<User id={self.id} username={self.username} role={self.role}>"


# ------------------------------------------------------------------
# Role / Permission (RBAC) tables
# ------------------------------------------------------------------
class Role(Base):
    __tablename__ = "roles"

    id = Column(Integer, primary_key=True)
    name = Column(String, unique=True, nullable=False)
    description = Column(String, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # users assigned to this role
    users = relationship("User", secondary="user_roles", back_populates="roles")

    # permissions attached to this role (optional convenience)
    permissions = relationship("Permission", secondary="role_permissions", back_populates="roles")

    def __repr__(self):
        return f"<Role id={self.id} name={self.name}>"


class Permission(Base):
    __tablename__ = "permissions"

    id = Column(Integer, primary_key=True)
    module = Column(String, nullable=False)
    action = Column(String, nullable=False)  # e.g. create, update, delete, view
    name = Column(String, unique=True, nullable=False)  # canonical: '{module}.{action}'
    description = Column(String, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    roles = relationship("Role", secondary="role_permissions", back_populates="permissions")
    users = relationship("User", secondary="user_permissions", back_populates="permissions", overlaps="user_permissions")

    def __repr__(self):
        return f"<Permission id={self.id} name={self.name}>"


class UserRole(Base):
    __tablename__ = "user_roles"
    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    role_id = Column(Integer, ForeignKey("roles.id"), primary_key=True)
    assigned_at = Column(DateTime, default=datetime.utcnow)


class RolePermission(Base):
    __tablename__ = "role_permissions"
    role_id = Column(Integer, ForeignKey("roles.id"), primary_key=True)
    permission_id = Column(Integer, ForeignKey("permissions.id"), primary_key=True)


class UserPermission(Base):
    __tablename__ = "user_permissions"
    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    permission_id = Column(Integer, ForeignKey("permissions.id"), primary_key=True)

    # allow or explicitly deny a permission for a user (True=allowed, False=denied)
    allowed = Column(Boolean, default=True, nullable=False)
    assigned_at = Column(DateTime, default=datetime.utcnow)

    # relationship helpers
    user = relationship("User", back_populates="user_permissions", overlaps="permissions,users")
    permission = relationship("Permission", overlaps="permissions,users")

# ------------------------------------------------------------------
# Labs
# ------------------------------------------------------------------
class Lab(Base):
    __tablename__ = "labs"

    id = Column(Integer, primary_key=True)
    name = Column(String, unique=True, nullable=False)

    # Legacy "meta" JSON column used by the raw sqlite db_helper to store
    # entire lab metadata (components, custom fields, descriptions, ...)
    # Using Text for widest compatibility; SQLAlchemy's JSON can be used on DBs that support it.
    meta = Column(Text, default='{}')

    # Optional fields carried from the older SQLAlchemy models
    location = Column(String, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    # - Devices (your original SQLAlchemy "Device" model)
    devices = relationship("Device", back_populates="lab", cascade="all, delete-orphan")
    # - Inventory items (original SQLAlchemy)
    inventory_items = relationship("InventoryItem", back_populates="lab", cascade="all, delete-orphan")
    # - Subfields (from raw sqlite schema)
    subfields = relationship("Subfield", back_populates="lab", cascade="all, delete-orphan")
    # - Components (recursive tree)
    components = relationship("Component", back_populates="lab", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<Lab id={self.id} name={self.name}>"

# ------------------------------------------------------------------
# Devices (these correspond to your earlier 'Device' model)
# Kept separate from Component to preserve both old and new semantics.
# ------------------------------------------------------------------
class Device(Base):
    __tablename__ = "devices"

    id = Column(Integer, primary_key=True)
    lab_id = Column(Integer, ForeignKey("labs.id"))

    name = Column(String, nullable=False)
    category = Column(String, nullable=True)
    status = Column(String, default="Active")

    # Accept both `desc` and `description` terminology by using field `desc`.
    desc = Column(String, nullable=True)

    # custom_data stored as JSON where supported; falls back to text on SQLite
    custom_data = Column(JSON, default=dict)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    lab = relationship("Lab", back_populates="devices")

    def __repr__(self):
        return f"<Device id={self.id} name={self.name} lab_id={self.lab_id}>"

# ------------------------------------------------------------------
# InventoryItem (original SQLAlchemy model)
# ------------------------------------------------------------------
class InventoryItem(Base):
    __tablename__ = "inventory_items"

    id = Column(Integer, primary_key=True)
    lab_id = Column(Integer, ForeignKey("labs.id"), nullable=True)

    name = Column(String, nullable=False)
    category = Column(String, nullable=True)
    status = Column(String, default="In-stock")
    quantity = Column(Integer, default=1)

    desc = Column(String, nullable=True)
    custom_data = Column(JSON, default=dict)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    lab = relationship("Lab", back_populates="inventory_items")

    def __repr__(self):
        return f"<InventoryItem id={self.id} name={self.name} lab_id={self.lab_id} qty={self.quantity}>"

# ------------------------------------------------------------------
# InventoryRequest (for create request feature)
# ------------------------------------------------------------------
class InventoryRequest(Base):
    __tablename__ = "inventory_requests"

    id = Column(Integer, primary_key=True)
    lab_id = Column(Integer, ForeignKey("labs.id"), nullable=True)
    requested_by = Column(Integer, ForeignKey("users.id"), nullable=True)

    name = Column(String, nullable=False)
    category = Column(String, nullable=True)
    quantity = Column(Integer, default=1)
    unit_price = Column(String, nullable=True)
    total_price = Column(String, nullable=True)
    purchase_date = Column(String, nullable=True)
    invoice = Column(String, nullable=True)

    # Status: pending, accepted, rejected
    status = Column(String, default="pending")

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    lab = relationship("Lab", backref="inventory_requests", foreign_keys=[lab_id])
    user = relationship("User", backref="inventory_requests", foreign_keys=[requested_by])

    def __repr__(self):
        return f"<InventoryRequest id={self.id} name={self.name} status={self.status}>"

# ------------------------------------------------------------------
# Activity Log (original SQLAlchemy model)
# Stored as `activity_log` (keeps your previous naming)
# ------------------------------------------------------------------
class ActivityLog(Base):
    __tablename__ = "activity_log"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"))

    action_type = Column(String, nullable=False)
    module_name = Column(String, nullable=False)
    target_id = Column(Integer, nullable=True)

    old_data = Column(JSON, nullable=True)
    new_data = Column(JSON, nullable=True)

    timestamp = Column(DateTime, default=datetime.utcnow)

    user = relationship("User", back_populates="activity_logs")

    def __repr__(self):
        return f"<ActivityLog id={self.id} user_id={self.user_id} action={self.action_type}>"

# ------------------------------------------------------------------
# App settings (original SQLAlchemy model)
# ------------------------------------------------------------------
class AppSetting(Base):
    __tablename__ = "app_settings"

    id = Column(Integer, primary_key=True)
    key = Column(String, unique=True, nullable=False)
    value = Column(String, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def __repr__(self):
        return f"<AppSetting {self.key}={self.value}>"

# ------------------------------------------------------------------
# RAW sqlite-compatible tables from db_helper.py (subfields, assets, logs,
# meta_kv, components). These are included to ensure compatibility with the
# original DBHelper and any existing DB content.
# ------------------------------------------------------------------
class Subfield(Base):
    __tablename__ = "subfields"

    id = Column(Integer, primary_key=True)
    lab_id = Column(Integer, ForeignKey("labs.id"))
    name = Column(String)

    hardware = Column(Text, nullable=True)
    software = Column(Text, nullable=True)
    purchase_date = Column(String, nullable=True)

    lab = relationship("Lab", back_populates="subfields")
    assets = relationship("Asset", back_populates="subfield", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<Subfield id={self.id} name={self.name} lab_id={self.lab_id}>"


class Asset(Base):
    __tablename__ = "assets"

    id = Column(Integer, primary_key=True)
    subfield_id = Column(Integer, ForeignKey("subfields.id"))

    name = Column(String)
    serial = Column(String, nullable=True)
    status = Column(String, nullable=True)
    notes = Column(Text, nullable=True)

    subfield = relationship("Subfield", back_populates="assets")

    def __repr__(self):
        return f"<Asset id={self.id} name={self.name} subfield_id={self.subfield_id}>"


class Log(Base):
    __tablename__ = "logs"

    id = Column(Integer, primary_key=True)
    asset_id = Column(Integer, ForeignKey("assets.id"), nullable=True)
    user = Column(String)
    action = Column(String)
    from_lab = Column(String)
    to_lab = Column(String)
    timestamp = Column(String)

    def __repr__(self):
        return f"<Log id={self.id} asset_id={self.asset_id} action={self.action}>"


class MetaKV(Base):
    __tablename__ = "meta_kv"

    id = Column(Integer, primary_key=True)
    key = Column(String, unique=True)
    value = Column(Text)

    def __repr__(self):
        return f"<MetaKV {self.key}>"


class Component(Base):
    __tablename__ = "components"

    id = Column(Integer, primary_key=True)
    lab_id = Column(Integer, ForeignKey("labs.id"), nullable=False)

    # parent_id references components.id for recursive tree
    parent_id = Column(Integer, ForeignKey("components.id"), nullable=True)

    name = Column(String)
    category = Column(String, nullable=True)
    description = Column(Text, nullable=True)
    custom = Column(Text, nullable=True)  # JSON stored as text for compatibility
    status = Column(String, nullable=True)

    # relationship back to lab
    lab = relationship("Lab", back_populates="components")

    # self-referential relationship for children; remote_side required
    children = relationship(
        "Component",
        backref="parent",
        cascade="all, delete-orphan",
        remote_side=[id],
        single_parent=True,
    )

    def __repr__(self):
        return f"<Component id={self.id} name={self.name} parent_id={self.parent_id}>"

# ------------------------------------------------------------------
# Optionally create indexes/constraints for compatibility
# ------------------------------------------------------------------
# Example: keep unique constraint on settings key
# (already enforced by unique=True on key)

# End of models.py
