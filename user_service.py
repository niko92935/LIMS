"""user_service.py
High-level user management + permission helpers for the LIMS app.

This module provides:
- password hashing and verification using bcrypt
- helpers to create/update users and assign permissions
- a flexible `check_permission(user, permission)` routine
- a `permission_required(permission)` decorator usable in GUI callbacks

The functions are written to be DB-session-friendly and use SQLAlchemy ORM models
from `models.py` and the `get_session` helper in `db_session.py`.

Security notes:
- Passwords are hashed using bcrypt (recommended); always call `change_password`
  or `create_user` with a plain password and store only the hash.
"""

from typing import Iterable, List, Optional
from datetime import datetime
import bcrypt
import logging

from sqlalchemy.orm import Session

from models import (
    User,
    Role,
    Permission,
    UserRole,
    UserPermission,
    RolePermission,
)
from db_session import get_session

logger = logging.getLogger(__name__)

# Modules/actions used in the UI when creating a user. Admin UI should render
# every module and its actions so an admin can check individual permissions.
# A more comprehensive map of modules -> actions used by the UI when granting
# permissions at user creation. This list is intentionally exhaustive and tries
# to reflect all meaningful actions discovered across the application's
# modules (labs, lab details/components/subfields, devices, inventory, reports,
# activity, user management, roles/permissions, settings, dashboard, exports).
#
# Keep the keys human-friendly (used as group labels in the UI) and each action
# will be converted into canonical permission names like 'inventory.create'.
MODULES = {
    
    "Labs": [
        "create",
        "view",
        "update",
        "delete",
        "export_csv",
        "export_excel",
        "export_pdf",
        "manage_fields",
    ],

    "Lab Details": [
        "view",
        "update",
        "delete",
        "open",
        "add_component",
        "edit_component",
        "delete_component",
        "add_item",
        "edit_item",
        "delete_item",
        "manage_custom_actions",
    ],

    "Components": ["create", "view", "update", "delete"],
    "Subfields": ["create", "view", "update", "delete"],

    "Devices": [
        "create",
        "view",
        "update",
        "delete",
        "update_status",
        "maintenance",
    ],
      "Items": [
        "add_item",
        "open_items",
        "edit",
        "delete",
    ],
      "Lab Overview": [
        "perform_action",
        "set_status",
        "export_csv",
        "export_excel",
        "export_pdf",
    ],


    "Inventory": [
        "create",
        "delete",
        "add_custom_type",
        "upload_invoice",
        "add_to_inventory",
        "remove_selected",
        "export_csv",
        "export_excel",
        "export_pdf",
    ],
   
    "Create Request": [
        "create_request",
        "accept_request",
        "reject_request",
        "manage_requests",
        "export_csv",
        "export_excel",
        "export_pdf",
        "add_custom_type",
    ],

  

  

    "Activity Log": [
        "view",
        "delete",
        "export_csv",
        "export_excel",
        "export_pdf",
    ],
      "Settings": [
        "view",
        "backup_database",
        "restore_database",
        "reset_application",
    ],

    "User Management": [
        "create",
        "view",
        "update",
        "delete",
        "change_password",
        "enable_disable",
    ],

  
}


class PermissionDenied(Exception):
    """Raised when a permission check fails."""


def _permission_name(module: str, action: str) -> str:
    return f"{module.strip().lower().replace(' ', '_')}.{action.strip().lower()}"


def hash_password(plain_password: str) -> str:
    """Return a bcrypt hash for a password (utf-8 string)."""
    if plain_password is None:
        raise ValueError("Password cannot be None")
    hashed = bcrypt.hashpw(plain_password.encode("utf-8"), bcrypt.gensalt())
    return hashed.decode("utf-8")


def verify_password(plain_password: str, hashed_password: Optional[str]) -> bool:
    """Verify a password against a stored bcrypt hash.

    Returns False if the stored hash is empty or invalid.
    """
    if not plain_password or not hashed_password:
        return False
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
    except Exception:
        return False


def seed_default_roles_and_permissions(session: Session) -> None:
    """Ensure the three roles and the canonical permissions exist.

    Roles: Admin, Manager, Viewer
    Permissions: generated from MODULES constants
    Admin role is granted all permissions by default.
    """
    # create roles if missing
    for role_name in ("Admin", "Manager", "Viewer"):
        if not session.query(Role).filter_by(name=role_name).first():
            session.add(Role(name=role_name, description=f"Built-in role: {role_name}"))

    # create permissions
    created = []
    for module, actions in MODULES.items():
        for action in actions:
            name = _permission_name(module, action)
            if not session.query(Permission).filter_by(name=name).first():
                created.append(Permission(module=module, action=action, name=name, description=f"{action} on {module}"))

    if created:
        session.add_all(created)

    session.flush()

    # grant all permissions to Admin role
    admin_role = session.query(Role).filter_by(name="Admin").one()
    all_perms = session.query(Permission).all()
    existing = {p.id for p in admin_role.permissions}
    to_add = [p for p in all_perms if p.id not in existing]
    if to_add:
        admin_role.permissions.extend(to_add)


def create_user(
    session: Session,
    username: str,
    password: str,
    role_names: Optional[Iterable[str]] = None,
    permission_names: Optional[Iterable[str]] = None,
    full_name: Optional[str] = None,
    email: Optional[str] = None,
    phone: Optional[str] = None,
    is_active: bool = True,
    lab_id: Optional[int] = None,
) -> User:
    """Create a new user with optional roles and explicit permissions.

    - role_names: iterable of role names to attach (e.g. ['Admin'])
    - permission_names: iterable of canonical permission names (e.g. 'inventory.create')

    The caller must ensure the caller (Admin) has permission to create users.
    """
    if session.query(User).filter_by(username=username).first():
        raise ValueError("username already taken")

    hashed = hash_password(password)

    user = User(
        username=username,
        password=None,
        password_hash=hashed,
        full_name=full_name,
        email=email,
        phone=phone,
        is_active=is_active,
        lab_id=lab_id,
    )
    session.add(user)
    session.flush()  # get id

    # attach roles
    if role_names:
        for rn in role_names:
            role = session.query(Role).filter_by(name=rn).first()
            if not role:
                role = Role(name=rn)
                session.add(role)
                session.flush()
            # create association if not present
            if not session.query(UserRole).filter_by(user_id=user.id, role_id=role.id).first():
                session.add(UserRole(user_id=user.id, role_id=role.id))

    # attach explicit permissions (per-user grants)
    if permission_names:
        for pname in permission_names:
            perm = session.query(Permission).filter_by(name=pname).first()
            if not perm:
                # allow admins to grant custom permissions on the fly
                if "." in pname:
                    module, action = pname.split(".", 1)
                else:
                    module, action = pname, "view"
                perm = Permission(module=module, action=action, name=pname)
                session.add(perm)
                session.flush()
            if not session.query(UserPermission).filter_by(user_id=user.id, permission_id=perm.id).first():
                session.add(UserPermission(user_id=user.id, permission_id=perm.id, allowed=True))

    session.commit()
    session.refresh(user)
    return user


def update_user(
    session: Session,
    user_id: int,
    full_name: Optional[str] = None,
    email: Optional[str] = None,
    phone: Optional[str] = None,
    is_active: Optional[bool] = None,
    lab_id: Optional[int] = None,
    role_names: Optional[Iterable[str]] = None,
    permission_names: Optional[Iterable[str]] = None,
) -> User:
    """Update user profile, roles and explicit permissions.

    - If role_names provided, the user's roles will be replaced by the provided list.
    - If permission_names provided, the user's explicit permissions will be replaced by that list
      (permissions not in the list will be removed, new ones created if needed).
    """
    user = session.query(User).get(user_id)
    if not user:
        raise ValueError("user not found")

    changed = False
    if full_name is not None:
        user.full_name = full_name
        changed = True
    if email is not None:
        user.email = email
        changed = True
    if phone is not None:
        user.phone = phone
        changed = True
    if is_active is not None:
        user.is_active = is_active
        changed = True
    if lab_id is not None:
        user.lab_id = lab_id
        changed = True

    if role_names is not None:
        # replace roles
        user.roles.clear()
        for rn in role_names:
            role = session.query(Role).filter_by(name=rn).first()
            if not role:
                role = Role(name=rn)
                session.add(role)
                session.flush()
            user.roles.append(role)
        changed = True

    if permission_names is not None:
        # Build set of desired permission ids
        desired = set()
        for pname in permission_names:
            perm = session.query(Permission).filter_by(name=pname).first()
            if not perm:
                if "." in pname:
                    module, action = pname.split(".", 1)
                else:
                    module, action = pname, "view"
                perm = Permission(module=module, action=action, name=pname)
                session.add(perm)
                session.flush()
            desired.add(perm.id)

        # remove existing user_permissions not in desired
        for up in list(user.user_permissions):
            if up.permission_id not in desired:
                session.delete(up)

        # add missing ones
        existing = {up.permission_id for up in user.user_permissions}
        for pid in desired - existing:
            session.add(UserPermission(user_id=user.id, permission_id=pid, allowed=True))

        changed = True

    if changed:
        user.updated_at = datetime.utcnow()
        session.commit()
        session.refresh(user)

    return user


def change_password(session: Session, user_id: int, new_password: str) -> None:
    """Change password for a given user; stores bcrypt hash."""
    user = session.query(User).get(user_id)
    if not user:
        raise ValueError("user not found")
    user.password_hash = hash_password(new_password)
    user.password = None
    user.updated_at = datetime.utcnow()
    session.commit()


def assign_permissions(session: Session, user_id: int, permission_names: Iterable[str], allow: bool = True):
    """Assign (or update) a batch of explicit user permissions.

    This will create permissions if they do not exist and set the per-user allowed flag.
    """
    user = session.query(User).get(user_id)
    if not user:
        raise ValueError("user not found")

    for name in permission_names:
        perm = session.query(Permission).filter_by(name=name).first()
        if not perm:
            if "." in name:
                module, action = name.split(".", 1)
            else:
                module, action = name, "view"
            perm = Permission(module=module, action=action, name=name)
            session.add(perm)
            session.flush()

        up = session.query(UserPermission).filter_by(user_id=user.id, permission_id=perm.id).first()
        if up:
            up.allowed = allow
        else:
            session.add(UserPermission(user_id=user.id, permission_id=perm.id, allowed=allow))

    session.commit()


def _permission_from_string(session: Session, permission_string: str) -> Optional[Permission]:
    return session.query(Permission).filter_by(name=permission_string).first()


def check_permission(user: User, permission_string: str) -> bool:
    """Check if a user is allowed the given permission.

    Resolution order:
    1) If user is inactive -> False
    2) If explicit UserPermission exists -> use allowed flag
    3) If any of the user's roles has the permission -> allow
    4) Otherwise -> deny

    `permission_string` must be the canonical name (module.action)
    """
    if not user or not user.is_active:
        return False

    # Quick admin bypass: any user assigned the 'Admin' role (case-insensitive)
    # should be treated as allowed for all permissions. This ensures Admin users
    # can perform actions even if the particular permission string is not
    # present in the DB (helps keep older code paths working).
    try:
        for role in getattr(user, "roles", []) or []:
            if getattr(role, 'name', '') and getattr(role, 'name', '').lower() == 'admin':
                return True
    except Exception:
        # If something goes wrong reading roles, fall back to normal checks
        pass

    # -- explicit per-user permissions have highest priority
    for up in getattr(user, "user_permissions", []):
        if up.permission and up.permission.name == permission_string:
            return bool(up.allowed)

    # -- check role-based permissions
    for role in getattr(user, "roles", []):
        for rp in getattr(role, "permissions", []):
            if rp.name == permission_string:
                return True

    # not found -> access denied
    # Attempt fallback mapping for similar actions (eg. create <-> generate)
    try:
        if "." in permission_string:
            module, action = permission_string.split(".", 1)
            # treat create and generate as equivalent in some modules like Reports
            if action in ("create", "generate"):
                alt = "generate" if action == "create" else "create"
                alt_name = f"{module}.{alt}"
                # check explicit user permissions
                for up in getattr(user, "user_permissions", []):
                    if up.permission and up.permission.name == alt_name:
                        return bool(up.allowed)
                # check role permissions
                for role in getattr(user, "roles", []):
                    for rp in getattr(role, "permissions", []):
                        if rp.name == alt_name:
                            return True
    except Exception:
        pass

    return False


def check_permission_by_id(user_id: Optional[int], permission_string: str) -> bool:
    """Helper to check permission by a user id.

    Many UI widgets keep only the current_user_id (a stable scalar) and rely
    on opening a fresh session to resolve the User instance. This helper
    centralizes that logic so UI pages don't duplicate the session lookup
    and error handling.

    Returns False if user_id is falsy, the user was not found, or any error
    occurs (deny-by-default).
    """
    if not user_id:
        return False
    try:
        with get_session() as s:
            user = s.query(User).get(user_id)
            return check_permission(user, permission_string) if user else False
    except Exception:
        return False


def permission_required(permission: str):
    """Decorator for permission-protected functions.

    The wrapped function is expected to accept a User instance either as the first
    positional argument or as a keyword argument named 'user' or 'current_user'.

    If permission check fails a PermissionDenied is raised.
    """

    def _decorator(fn):
        def _wrapper(*args, **kwargs):
            # find user parameter
            user = kwargs.get("user") or kwargs.get("current_user")
            if not user and len(args) > 0:
                # assume first positional argument is the user
                user = args[0]

            if not isinstance(user, User):
                raise ValueError("permission_required-decorated function must be called with a User instance argument")

            if not check_permission(user, permission):
                raise PermissionDenied(f"Access denied: user {user.username} missing permission {permission}")

            return fn(*args, **kwargs)

        _wrapper.__name__ = fn.__name__
        _wrapper.__doc__ = fn.__doc__
        return _wrapper

    return _decorator


if __name__ == "__main__":
    # quick demo / bootstrap helper for developers: create default roles & permissions
    import logging

    logging.basicConfig(level=logging.INFO)
    with get_session() as session:
        seed_default_roles_and_permissions(session)
        session.commit()
        print("Seeded roles and permissions")
