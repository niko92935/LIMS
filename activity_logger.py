"""Simple activity logging utility for the app.

This module provides record_activity() which creates ActivityLog rows using
the shared SQLAlchemy session factory from db_session. Keep the API small so
it can be called from any module when something meaningful happens.
"""
from datetime import datetime
from typing import Optional, Iterable, Any

from db_session import get_session
from models import ActivityLog


def record_activity(user_id: Optional[int], action_type: str, module_name: str,
                    target_id: Optional[int] = None, old_data: Optional[Any] = None,
                    new_data: Optional[Any] = None) -> int:
    """Create an ActivityLog entry and return its id.

    user_id: id of the acting user (may be None for system actions)
    action_type: short string describing the action (create/update/delete)
    module_name: logical module or entity name (e.g. 'Inventory', 'User Management')
    target_id: optional id of the target entity
    old_data/new_data: optional JSON-serialisable payloads (dict/list/string)
    """
    with get_session() as s:
        log = ActivityLog(
            user_id=user_id,
            action_type=action_type,
            module_name=module_name,
            target_id=target_id,
            old_data=old_data,
            new_data=new_data,
            timestamp=datetime.utcnow(),
        )
        s.add(log)
        s.commit()
        s.refresh(log)
        return log.id


def fetch_activity_logs(search: Optional[str] = None, modules: Optional[Iterable[str]] = None,
                        start_ts: Optional[datetime] = None, end_ts: Optional[datetime] = None,
                        limit: int = 500):
    """Return recent activity log rows (joined with user) matching filters.

    Each record is the ActivityLog ORM instance with .user relationship loaded
    so the widget can access .user.username.
    """
    from sqlalchemy import and_
    from models import ActivityLog, User
    from sqlalchemy.orm import joinedload

    with get_session() as s:
        # eager-load the user relationship so returned ActivityLog instances have
        # their .user populated even after the session is closed (avoids DetachedInstanceError)
        q = s.query(ActivityLog).options(joinedload(ActivityLog.user)).join(User, ActivityLog.user_id == User.id, isouter=True)
        if search:
            like = f"%{search}%"
            q = q.filter(
                (ActivityLog.action_type.ilike(like)) |
                (ActivityLog.module_name.ilike(like))
            )
        if modules:
            q = q.filter(ActivityLog.module_name.in_(list(modules)))
        if start_ts:
            q = q.filter(ActivityLog.timestamp >= start_ts)
        if end_ts:
            q = q.filter(ActivityLog.timestamp <= end_ts)
        q = q.order_by(ActivityLog.timestamp.desc()).limit(limit)
        return q.all()


def clear_activity_logs(modules: Optional[Iterable[str]] = None, before_ts: Optional[datetime] = None):
    """Delete activity log rows.

    By default deletes all rows. If modules is provided, only logs where module_name
    is in modules will be removed. If before_ts is provided, only logs with
    timestamp <= before_ts will be removed.
    Returns the number of rows deleted.
    """
    from models import ActivityLog

    with get_session() as s:
        q = s.query(ActivityLog)
        if modules:
            q = q.filter(ActivityLog.module_name.in_(list(modules)))
        if before_ts:
            q = q.filter(ActivityLog.timestamp <= before_ts)
        count = q.delete(synchronize_session=False)
        s.commit()
        return count
