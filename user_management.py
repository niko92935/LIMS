"""PyQt5 user management UI for the LIMS application.

Provides:
- UsersPage widget (search, filtering, user table, actions)
- CreateUserDialog (form + permission checklist)
- EditUserDialog
- PasswordChangeDialog
- PermissionChecklistWidget

These widgets are written to be integrated into the existing dashboard layout.
Pass a `current_user` (User ORM instance) when creating the UsersPage so UI
can enforce permission checks.
"""

from typing import List, Iterable
from PyQt5.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QComboBox,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QAbstractItemView,
    QDialog,
    QFormLayout,
    QMessageBox,
    QCheckBox,
    QGroupBox,
    QScrollArea,
    QSizePolicy,
)
from PyQt5.QtCore import Qt

from models import User, Role, Permission, Lab
from db_session import get_session
import activity_logger
import user_service


def show_permission_denied(parent=None):
    QMessageBox.warning(parent, "Access Denied", "Access Denied — You don't have permission to perform this action.")


class PermissionChecklistWidget(QWidget):
    """Shows modules and action checkboxes built from user_service.MODULES.

    - use `.selected()` to receive canonical permission strings selected by the user
    """

    def __init__(self, parent=None, selected: Iterable[str] = ()):  # selected are permission names like 'inventory.create'
        super().__init__(parent)

        self._selected_initial = set(selected)
        self._checkboxes = []  # list of (perm_name, checkbox)

        layout = QVBoxLayout()
        # Put each module into a group box
        for module, actions in user_service.MODULES.items():
            box = QGroupBox(module)
            box_layout = QVBoxLayout()
            for action in actions:
                name = f"{module.strip().lower().replace(' ', '_')}.{action}"
                # Make checkbox labels user-friendly: replace underscores with spaces
                # and use title case so 'export_csv' becomes 'Export Csv' -> 'Export CSV'
                label = action.replace("_", " ")
                # simple title-case then uppercase common abbreviations
                label = label.title()
                label = label.replace("Csv", "CSV").replace("Pdf", "PDF").replace("Excel", "Excel")
                cb = QCheckBox(label)
                if name in self._selected_initial:
                    cb.setChecked(True)
                box_layout.addWidget(cb)
                self._checkboxes.append((name, cb))
            box.setLayout(box_layout)
            layout.addWidget(box)

        # stretch
        layout.addStretch()
        self.setLayout(layout)

    def selected(self) -> List[str]:
        return [name for name, cb in self._checkboxes if cb.isChecked()]


class CreateUserDialog(QDialog):
    def __init__(self, parent=None, current_user: User = None, current_user_id: int = None):
        super().__init__(parent)
        self.setWindowTitle("Create User")
        
        # Make dialog responsive based on screen size
        try:
            from PyQt5.QtWidgets import QApplication
            screen = QApplication.primaryScreen()
            if screen:
                geo = screen.availableGeometry()
                # Use 70% of screen width and 85% of screen height
                width = int(geo.width() * 0.7)
                height = int(geo.height() * 0.85)
                # Set minimum and resize to calculated dimensions
                self.setMinimumWidth(500)
                self.setMinimumHeight(600)
                self.resize(width, height)
            else:
                self.setMinimumWidth(600)
                self.setMinimumHeight(800)
        except Exception:
            # Fallback to fixed size if screen detection fails
            self.setMinimumWidth(600)
            self.setMinimumHeight(800)
        
        # Prefer a small stable value (user id) to avoid passing detached ORM objects
        self.current_user = None
        self.current_user_id = None
        if current_user_id is not None:
            self.current_user_id = current_user_id
        elif current_user is not None and getattr(current_user, 'id', None) is not None:
            self.current_user_id = current_user.id

        layout = QVBoxLayout()

        form = QFormLayout()
        self.full_name = QLineEdit()
        form.addRow("Full name", self.full_name)

        self.username = QLineEdit()
        form.addRow("Username", self.username)

        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        form.addRow("Password", self.password)

        self.email = QLineEdit()
        form.addRow("Email", self.email)

        self.phone = QLineEdit()
        form.addRow("Phone", self.phone)

        # role dropdown from DB
        self.role_dropdown = QComboBox()
        with get_session() as s:
            roles = s.query(Role).order_by(Role.name).all()
            for r in roles:
                self.role_dropdown.addItem(r.name)
        form.addRow("Role", self.role_dropdown)

        # lab assignment dropdown (optional)
        self.lab_dropdown = QComboBox()
        self.lab_dropdown.addItem("(No lab assignment)", None)
        try:
            with get_session() as s:
                labs = s.query(Lab).order_by(Lab.name).all()
                for lab in labs:
                    self.lab_dropdown.addItem(lab.name, lab.id)
        except Exception:
            pass
        form.addRow("Assign Lab (optional)", self.lab_dropdown)

        layout.addLayout(form)

        # permissions checklist
        self.perm_widget = PermissionChecklistWidget(parent=self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.perm_widget)
        # Make scroll area responsive: use 60% of available height
        scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout.addWidget(QLabel("Permissions (check the modules and actions to grant)"))
        layout.addWidget(scroll, 1)  # stretch factor of 1 to expand

        # buttons
        btn_row = QHBoxLayout()
        self.btn_create = QPushButton("Create")
        self.btn_create.clicked.connect(self._on_create)
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.clicked.connect(self.reject)
        btn_row.addStretch()
        btn_row.addWidget(self.btn_cancel)
        btn_row.addWidget(self.btn_create)

        layout.addLayout(btn_row)

        self.setLayout(layout)

    def _on_create(self):
        # only users with user_management.create can create users — guard here front-end too
        # Load current_user in-session for a reliable permission check
        if not self._has_permission("user_management.create"):
            show_permission_denied(self)
            return

        username = self.username.text().strip()
        password = self.password.text()
        full_name = self.full_name.text().strip() or None
        email = self.email.text().strip() or None
        phone = self.phone.text().strip() or None
        role = self.role_dropdown.currentText()
        permissions = self.perm_widget.selected()

        if not username or not password:
            QMessageBox.warning(self, "Invalid", "Username and password are required")
            return

        # Validate password length (minimum 8 characters)
        if len(password) < 8:
            QMessageBox.warning(self, "Invalid Password", "Password must be at least 8 characters long.")
            return

        try:
            with get_session() as s:
                # ensure caller has permission inside this session
                if not self._has_permission("user_management.create"):
                    show_permission_denied(self)
                    return
                # determine selected lab id (or None)
                sel_lab_id = None
                try:
                    sel_lab_id = self.lab_dropdown.currentData()
                except Exception:
                    sel_lab_id = None

                created_user = user_service.create_user(
                    s,
                    username=username,
                    password=password,
                    full_name=full_name,
                    email=email,
                    phone=phone,
                    role_names=[role] if role else None,
                    permission_names=permissions,
                    lab_id=sel_lab_id,
                )
                try:
                    # log action (actor may be present via dialog data)
                    activity_logger.record_activity(self.current_user_id, "create_user", "User Management", target_id=getattr(created_user, 'id', None), new_data={"username": username})
                except Exception:
                    pass
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to create user: {e}")
            return

        QMessageBox.information(self, "Done", "User created")
        self.accept()

    def _get_current_user(self, session):
        if self.current_user_id is None:
            return None
        return session.query(User).get(self.current_user_id)

    def _has_permission(self, perm_name: str) -> bool:
        # Check permission using a fresh session to avoid detached instances
        try:
            with get_session() as s:
                user = self._get_current_user(s)
                return user_service.check_permission(user, perm_name) if user else False
        except Exception:
            return False


class EditUserDialog(QDialog):
    def __init__(self, parent=None, current_user: User = None, current_user_id: int = None, user_id: int = None):
        super().__init__(parent)
        self.setWindowTitle("Edit User")
        self.current_user = None
        self.current_user_id = None
        if current_user_id is not None:
            self.current_user_id = current_user_id
        elif current_user is not None and getattr(current_user, 'id', None) is not None:
            self.current_user_id = current_user.id
        self.user_id = user_id

        layout = QVBoxLayout()

        form = QFormLayout()
        self.full_name = QLineEdit()
        form.addRow("Full name", self.full_name)

        self.username = QLabel("<auto> for existing user")
        form.addRow("Username", self.username)

        self.email = QLineEdit()
        form.addRow("Email", self.email)

        self.phone = QLineEdit()
        form.addRow("Phone", self.phone)

        self.role_dropdown = QComboBox()
        with get_session() as s:
            roles = s.query(Role).order_by(Role.name).all()
            for r in roles:
                self.role_dropdown.addItem(r.name)

        form.addRow("Role", self.role_dropdown)

        layout.addLayout(form)

        self.perm_widget = PermissionChecklistWidget(parent=self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.perm_widget)
        scroll.setFixedHeight(240)
        layout.addWidget(QLabel("Permissions (individual assignments override role permissions)"))
        layout.addWidget(scroll)

        # lab dropdown for edit dialog (placed after permissions)
        # (only used when editing existing user)
        self.edit_lab_dropdown = QComboBox()
        try:
            with get_session() as s:
                self.edit_lab_dropdown.addItem("(No lab assignment)", None)
                labs = s.query(Lab).order_by(Lab.name).all()
                for lab in labs:
                    self.edit_lab_dropdown.addItem(lab.name, lab.id)
        except Exception:
            pass
        layout.addWidget(QLabel("Assign Lab (optional)"))
        layout.addWidget(self.edit_lab_dropdown)

        btn_row = QHBoxLayout()
        self.btn_save = QPushButton("Save")
        self.btn_save.clicked.connect(self._on_save)
        self.btn_reset_pw = QPushButton("Change password")
        self.btn_reset_pw.clicked.connect(self._on_change_password)
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(self.btn_reset_pw)
        btn_row.addStretch()
        btn_row.addWidget(self.btn_cancel)
        btn_row.addWidget(self.btn_save)

        layout.addLayout(btn_row)

        self.setLayout(layout)

        # Load user data
        if user_id:
            with get_session() as s:
                u = s.query(User).get(user_id)
                if u:
                    self.username.setText(u.username)
                    self.full_name.setText(u.full_name or "")
                    self.email.setText(u.email or "")
                    self.phone.setText(u.phone or "")
                    # select role if present
                    if u.roles:
                        self.role_dropdown.setCurrentText(u.roles[0].name)
                    # pre-check permissions (only direct user permissions, not role-based)
                    selected = [up.permission.name for up in u.user_permissions if up.permission]
                    self.perm_widget = PermissionChecklistWidget(parent=self, selected=selected)
                    scroll.setWidget(self.perm_widget)
                    # set lab selection if present
                    try:
                        if getattr(u, 'lab_id', None):
                            self.edit_lab_dropdown.setCurrentIndex(self.edit_lab_dropdown.findData(u.lab_id))
                        else:
                            self.edit_lab_dropdown.setCurrentIndex(0)
                    except Exception:
                        pass

    def _on_save(self):
        if not self._has_permission("user_management.update"):
            show_permission_denied(self)
            return

        with get_session() as s:
            try:
                updated_user = user_service.update_user(
                    s,
                    self.user_id,
                    full_name=self.full_name.text().strip() or None,
                    email=self.email.text().strip() or None,
                    phone=self.phone.text().strip() or None,
                    role_names=[self.role_dropdown.currentText()],
                    permission_names=self.perm_widget.selected(),
                    lab_id=(self.edit_lab_dropdown.currentData() if getattr(self, 'edit_lab_dropdown', None) else None),
                )
            except Exception as e:
                QMessageBox.critical(self, "Error", f"Failed to update user: {e}")
                return
            try:
                activity_logger.record_activity(self.current_user_id, "update_user", "User Management", target_id=self.user_id, new_data={"full_name": self.full_name.text().strip(), "email": self.email.text().strip()})
            except Exception:
                pass

        QMessageBox.information(self, "Done", "User updated")
        self.accept()

    def _on_change_password(self):
        # forward to PasswordChangeDialog
        dlg = PasswordChangeDialog(parent=self, user_id=self.user_id, current_user_id=self.current_user_id)
        dlg.exec_()

    def _get_current_user(self, session):
        if self.current_user_id is None:
            return None
        return session.query(User).get(self.current_user_id)

    def _has_permission(self, perm_name: str) -> bool:
        try:
            with get_session() as s:
                user = self._get_current_user(s)
                return user_service.check_permission(user, perm_name) if user else False
        except Exception:
            return False


class PasswordChangeDialog(QDialog):
    def __init__(self, parent=None, user_id: int = None, current_user: User = None, current_user_id: int = None):
        super().__init__(parent)
        self.setWindowTitle("Change Password")
        self.user_id = user_id
        self.current_user = None
        self.current_user_id = None
        if current_user_id is not None:
            self.current_user_id = current_user_id
        elif current_user is not None and getattr(current_user, 'id', None) is not None:
            self.current_user_id = current_user.id

        layout = QVBoxLayout()
        form = QFormLayout()
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        form.addRow("New password", self.password)

        self.password2 = QLineEdit()
        self.password2.setEchoMode(QLineEdit.Password)
        form.addRow("Confirm password", self.password2)

        layout.addLayout(form)

        btn_row = QHBoxLayout()
        self.btn_ok = QPushButton("Change")
        self.btn_ok.clicked.connect(self._on_change)
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.clicked.connect(self.reject)
        btn_row.addStretch()
        btn_row.addWidget(self.btn_cancel)
        btn_row.addWidget(self.btn_ok)
        layout.addLayout(btn_row)

        self.setLayout(layout)

    def _on_change(self):
        if not self._has_permission_check():
            show_permission_denied(self)
            return

        # Admin may change any password, non-admins only their own password
        try:
            with get_session() as s:
                user = s.query(User).get(self.current_user_id) if self.current_user_id else None
                if not user:
                    show_permission_denied(self)
                    return
                if user.id != self.user_id and not user_service.check_permission(user, "user_management.change_password"):
                    show_permission_denied(self)
                    return
        except Exception:
            show_permission_denied(self)
            return

        p1 = self.password.text()
        p2 = self.password2.text()
        if not p1 or p1 != p2:
            QMessageBox.warning(self, "Invalid", "Passwords must match and be non-empty")
            return

        # Validate password length (minimum 8 characters)
        if len(p1) < 8:
            QMessageBox.warning(self, "Invalid Password", "Password must be at least 8 characters long.")
            return

        with get_session() as s:
            try:
                user_service.change_password(s, self.user_id, p1)
            except Exception as e:
                QMessageBox.critical(self, "Error", f"Failed to change password: {e}")
                return
            try:
                activity_logger.record_activity(self.current_user_id, "change_password", "User Management", target_id=self.user_id)
            except Exception:
                pass

        QMessageBox.information(self, "Done", "Password changed successfully")
        self.accept()

    def _has_permission_check(self) -> bool:
        try:
            with get_session() as s:
                user = s.query(User).get(self.current_user_id) if self.current_user_id else None
                return user_service.check_permission(user, "user_management.change_password") if user else False
        except Exception:
            return False


class UsersPage(QWidget):
    """Main users page showing search + filters and a table of users with actions.

    Pass `current_user` (User ORM object) so the page can enable/disable actions.
    """

    def __init__(self, parent=None, current_user: User = None, current_user_id: int = None):
        super().__init__(parent)
        # Prefer passing a user id to avoid detached instances; keep last-resolved user id
        self.current_user = None
        self.current_user_id = None
        if current_user_id is not None:
            self.current_user_id = current_user_id
        elif current_user is not None and getattr(current_user, 'id', None) is not None:
            self.current_user_id = current_user.id

        layout = QVBoxLayout()

        top = QHBoxLayout()
        top.addWidget(QLabel("Search"))
        self.search = QLineEdit()
        self.search.setPlaceholderText("search by username, full name or email")
        top.addWidget(self.search)

        top.addWidget(QLabel("Role"))
        self.role_filter = QComboBox()
        self.role_filter.addItem("All")
        with get_session() as s:
            for r in s.query(Role).order_by(Role.name).all():
                self.role_filter.addItem(r.name)
        top.addWidget(self.role_filter)

        top.addWidget(QLabel("Status"))
        self.status_filter = QComboBox()
        self.status_filter.addItems(["All", "Active", "Disabled"])
        top.addWidget(self.status_filter)

        self.btn_search = QPushButton("Go")
        self.btn_search.clicked.connect(self.reload)
        top.addWidget(self.btn_search)

        layout.addLayout(top)

        # Table (extra left column contains checkboxes for bulk-selection)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["", "ID", "Username", "Full name", "Email", "Role(s)", "Status"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        # make selection behave per-row so selecting will highlight the whole user
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        # Make the user list table read-only (no inline editing of any cells)
        # — editing should be done via the Edit dialog. This disables
        # all edit triggers and ensures each item is non-editable below.
        self.table.setEditTriggers(self.table.NoEditTriggers)
        layout.addWidget(self.table)

        # Connect checkbox change handler so ticking a checkbox selects the whole row
        self.table.itemChanged.connect(self._on_checkbox_toggled)

        # Inline editing disabled — do not connect itemChanged handler.
        # Editing actions should use the dedicated Edit dialog so cells are not
        # directly editable in the table view.

        # cache of original row values so we can revert on permission error
        self._row_cache = {}

        # action buttons
        btns = QHBoxLayout()
        self.btn_create = QPushButton("Create User")
        self.btn_create.clicked.connect(self.open_create)
        self.btn_edit = QPushButton("Edit")
        self.btn_edit.clicked.connect(self.open_edit)
        self.btn_pw = QPushButton("Change Password")
        self.btn_pw.clicked.connect(self.open_change_password)
        self.btn_toggle = QPushButton("Enable/Disable")
        self.btn_delete_selected = QPushButton("Delete Selected")
        self.btn_delete_selected.clicked.connect(self.delete_selected)
        self.btn_toggle.clicked.connect(self.toggle_active)

        btns.addWidget(self.btn_create)
        btns.addWidget(self.btn_edit)
        btns.addWidget(self.btn_pw)
        btns.addWidget(self.btn_toggle)
        btns.addWidget(self.btn_delete_selected)
        btns.addStretch()

        layout.addLayout(btns)

        self.setLayout(layout)

        # apply permission-based UI restrictions
        try:
            self._apply_permissions()
        except Exception:
            pass

        # initial load
        self.reload()

    def _get_current_user(self, session):
        if getattr(self, 'current_user_id', None) is None:
            return None
        return session.query(User).get(self.current_user_id)

    def _has_permission(self, perm_name: str) -> bool:
        try:
            # legacy: if no current_user_id provided, allow access
            if getattr(self, 'current_user_id', None) is None:
                return True
            with get_session() as s:
                user = self._get_current_user(s)
                if not user:
                    return False
                # admin shortcut
                try:
                    for r in getattr(user, 'roles', []) or []:
                        if getattr(r, 'name', '').lower() == 'admin':
                            return True
                except Exception:
                    pass
                return user_service.check_permission(user, perm_name)
        except Exception:
            return False

    def _apply_permissions(self):
        # Determine capabilities from user permissions and roles
        can_create = self._has_permission('user_management.create')
        can_view = self._has_permission('user_management.view')
        can_update = self._has_permission('user_management.update')
        can_delete = self._has_permission('user_management.delete')
        can_enable = self._has_permission('user_management.enable_disable')
        can_manage_roles = self._has_permission('user_management.roles.manage')
        can_manage_perms = self._has_permission('user_management.permissions.manage')

        # Enable/disable UI actions
        self.btn_create.setEnabled(can_create)
        # Edit requires update permission or at least view (editing own profile handled in dialogs)
        self.btn_edit.setEnabled(can_update or can_view)
        # Change password: allow if user can update or is editing own account (handled in dialog)
        self.btn_pw.setEnabled(bool(self.current_user_id) or can_update)
        # Toggle (enable/disable) is admin-only in logic; check role or update perm
        try:
            with get_session() as s:
                current = self._get_current_user(s)
                is_admin = any(r.name == 'Admin' for r in getattr(current, 'roles', [])) if current else False
        except Exception:
            is_admin = False
        # Toggle (enable/disable) permitted for Admins or users with explicit enable_disable permission
        self.btn_toggle.setEnabled(is_admin or can_enable)
        self.btn_delete_selected.setEnabled(is_admin or can_delete)

    def reload(self):
        q = self.search.text().strip().lower()
        role_text = self.role_filter.currentText()
        status = self.status_filter.currentText()

        with get_session() as s:
            users_q = s.query(User)
            if q:
                users_q = users_q.filter(
                    (User.username.ilike(f"%{q}%")) |
                    (User.full_name.ilike(f"%{q}%")) |
                    (User.email.ilike(f"%{q}%"))
                )
            if role_text and role_text != "All":
                users_q = users_q.join(User.roles).filter(Role.name == role_text)
            if status == "Active":
                users_q = users_q.filter(User.is_active == True)
            elif status == "Disabled":
                users_q = users_q.filter(User.is_active == False)

            users_objs = users_q.order_by(User.id.desc()).all()

            # serialize the minimal fields while still attached to the session
            users = []
            for u in users_objs:
                try:
                    role_names = [r.name for r in u.roles]
                except Exception:
                    role_names = []
                users.append({
                    'id': u.id,
                    'username': u.username,
                    'full_name': u.full_name or "",
                    'email': u.email or "",
                    'roles': role_names,
                    'is_active': bool(getattr(u, 'is_active', True)),
                })

        # prevent itemChanged signals while building the table
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        # populate cache so we can revert if edits are not allowed
        self._row_cache = {u['id']: u.copy() for u in users}
        for u in users:
            row = self.table.rowCount()
            self.table.insertRow(row)
            # Checkbox for selection (left-most column)
            chk = QTableWidgetItem()
            chk.setFlags(chk.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Unchecked)
            self.table.setItem(row, 0, chk)

            # ID (read-only)
            id_item = QTableWidgetItem(str(u['id']))
            id_item.setFlags(id_item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(row, 1, id_item)

            # Username (read-only)
            user_item = QTableWidgetItem(u['username'])
            user_item.setFlags(user_item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(row, 2, user_item)

            # Full name (read-only in-table)
            fn_item = QTableWidgetItem(u['full_name'])
            fn_item.setFlags(fn_item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(row, 3, fn_item)

            # Email (editable)
            em_item = QTableWidgetItem(u['email'])
            em_item.setFlags(em_item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(row, 4, em_item)

            # Roles (editable as comma-separated list)
            roles_item = QTableWidgetItem(", ".join(u['roles']) or "")
            roles_item.setFlags(roles_item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(row, 5, roles_item)

            # Status (read-only)
            status_item = QTableWidgetItem("Active" if u['is_active'] else "Disabled")
            status_item.setFlags(status_item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(row, 6, status_item)
        # re-enable signals
        self.table.blockSignals(False)
    def _selected_user_id(self):
        sel = self.table.selectedItems()
        if not sel:
            return None
        # assume selection of the first column ID is selected
        row = sel[0].row()
        id_item = self.table.item(row, 1)
        return int(id_item.text()) if id_item else None

    def _on_item_changed(self, item):
        # Handle in-table edits for full_name (col=2), email (col=3) and roles (col=4)
        try:
            row = item.row()
            col = item.column()
            id_item = self.table.item(row, 1)
            if not id_item:
                return
            try:
                uid = int(id_item.text())
            except Exception:
                return

            # determine which field was changed
            field = None
            if col == 3:
                field = 'full_name'
                new_val = item.text().strip()
            elif col == 4:
                field = 'email'
                new_val = item.text().strip()
            elif col == 5:
                field = 'roles'
                new_val = item.text().strip()
            else:
                return

            # get old value from cache
            old = self._row_cache.get(uid, {}).get(field, "")

            # If nothing changed, do nothing
            if ((field != 'roles' and str(old) == new_val) or
                (field == 'roles' and ", ".join(old if isinstance(old, list) else [old]) == new_val)):
                return

            # permission & safety checks inside a session
            with get_session() as s:
                current = s.query(User).get(self.current_user_id) if self.current_user_id else None
                target = s.query(User).get(uid)
                # must have update permission or be editing their own profile
                can_edit = False
                if current and (current.id == uid):
                    can_edit = True
                elif current and user_service.check_permission(current, "settings.update"):
                    can_edit = True

                # managers shouldn't edit Admin users (unless they have settings.update)
                if target and any(r.name == 'Admin' for r in getattr(target, 'roles', [])):
                    if not (current and any(r.name == 'Admin' for r in getattr(current, 'roles', []))):
                        can_edit = False

                if not can_edit:
                    # revert change
                    self.table.blockSignals(True)
                    if field == 'roles':
                        oldtxt = ", ".join(old) if isinstance(old, list) else str(old)
                        item.setText(oldtxt)
                    else:
                        item.setText(str(old))
                    self.table.blockSignals(False)
                    show_permission_denied(self)
                    return

                # perform the actual update
                try:
                    if field == 'roles':
                        # parse comma separated list
                        roles_list = [r.strip() for r in new_val.split(',') if r.strip()]
                        user_service.update_user(s, uid, role_names=roles_list)
                        # update cache to reflect new roles
                        self._row_cache[uid]['roles'] = roles_list
                    else:
                        kwargs = {field: new_val}
                        user_service.update_user(s, uid, **kwargs)
                        self._row_cache[uid][field] = new_val
                except Exception as e:
                    # revert and show error
                    self.table.blockSignals(True)
                    if field == 'roles':
                        oldtxt = ", ".join(old) if isinstance(old, list) else str(old)
                        item.setText(oldtxt)
                    else:
                        item.setText(str(old))
                    self.table.blockSignals(False)
                    QMessageBox.critical(self, "Error", f"Failed to update user: {e}")
                    return

                # record activity for this update (best-effort, do not break UI on failure)
                try:
                    # old may be a list or scalar; include it for audit
                    activity_logger.record_activity(
                        self.current_user_id,
                        "update_user",
                        "User Management",
                        target_id=uid,
                        old_data=old,
                        new_data={field: new_val} if field != 'roles' else {'roles': roles_list},
                    )
                except Exception:
                    pass

        except Exception:
            # don't crash UI due to handler errors
            return

    def _on_checkbox_toggled(self, item):
        """When the left-most checkbox is toggled, select/deselect the entire row.

        Keeps other behavior unchanged. Only reacts to column 0 (checkbox column).
        """
        try:
            if item.column() != 0:
                return
            row = item.row()
            # if checked, select all items in the row; if unchecked, deselect them
            if item.checkState() == Qt.Checked:
                for c in range(self.table.columnCount()):
                    it = self.table.item(row, c)
                    if it:
                        it.setSelected(True)
            else:
                for c in range(self.table.columnCount()):
                    it = self.table.item(row, c)
                    if it:
                        it.setSelected(False)
        except Exception:
            return

    def open_create(self):
        dlg = CreateUserDialog(parent=self, current_user_id=self.current_user_id)
        if dlg.exec_() == QDialog.Accepted:
            self.reload()

    def open_edit(self):
        uid = self._selected_user_id()
        if not uid:
            QMessageBox.information(self, "Choose a user", "Please select a user to edit")
            return
        # guard: Managers cannot edit admin users
        # determine current user in-session to evaluate admin permissions safely
        with get_session() as s:
            target = s.query(User).get(uid)
            current = s.query(User).get(self.current_user_id) if self.current_user_id else None
            if target and any(r.name == "Admin" for r in target.roles) and not (current and any(r.name == "Admin" for r in current.roles)):
                # only admins can edit admin accounts
                show_permission_denied(self)
                return

        dlg = EditUserDialog(parent=self, current_user_id=self.current_user_id, user_id=uid)
        if dlg.exec_() == QDialog.Accepted:
            self.reload()

    def open_change_password(self):
        uid = self._selected_user_id()
        if not uid:
            QMessageBox.information(self, "Choose a user", "Please select a user to change password")
            return
        dlg = PasswordChangeDialog(parent=self, user_id=uid, current_user_id=self.current_user_id)
        if dlg.exec_() == QDialog.Accepted:
            self.reload()

    def toggle_active(self):
        uid = self._selected_user_id()
        if not uid:
            QMessageBox.information(self, "Choose a user", "Please select a user to enable/disable")
            return

        with get_session() as s:
            target = s.query(User).get(uid)
            if not target:
                return
            # Only Admins can disable/enable any account - load current user inside this session
            current = s.query(User).get(self.current_user_id) if self.current_user_id else None
            # Allow if Admin or has explicit enable_disable permission
            allowed = False
            if current and any(r.name == "Admin" for r in current.roles):
                allowed = True
            else:
                try:
                    allowed = user_service.check_permission(current, 'user_management.enable_disable') if current else False
                except Exception:
                    allowed = False
            if not allowed:
                show_permission_denied(self)
                return

            target.is_active = not bool(target.is_active)
            s.commit()
            try:
                action = "enable_user" if bool(target.is_active) else "disable_user"
                activity_logger.record_activity(
                    self.current_user_id,
                    action,
                    "User Management",
                    target_id=uid,
                    new_data={"is_active": bool(target.is_active), "username": getattr(target, 'username', None)},
                )
            except Exception:
                pass

        self.reload()

    def _get_checked_user_ids(self):
        ids = []
        for r in range(self.table.rowCount()):
            chk = self.table.item(r, 0)
            if chk and chk.checkState() == Qt.Checked:
                id_it = self.table.item(r, 1)
                if id_it:
                    try:
                        ids.append(int(id_it.text()))
                    except Exception:
                        pass
        return ids

    def delete_selected(self):
        ids = self._get_checked_user_ids()
        if not ids:
            QMessageBox.information(self, "No selection", "Please select at least one user to delete")
            return

        # Confirm destructive action
        reply = QMessageBox.question(self, "Confirm delete", f"Delete {len(ids)} selected user(s)? This action cannot be undone.", QMessageBox.Yes | QMessageBox.No)
        if reply != QMessageBox.Yes:
            return

        # permission check: only Admins may delete users
        with get_session() as s:
            current = s.query(User).get(self.current_user_id) if self.current_user_id else None
            # allow delete if Admin or has explicit delete permission
            if not current or not (any(r.name == 'Admin' for r in getattr(current, 'roles', [])) or user_service.check_permission(current, 'user_management.delete')):
                show_permission_denied(self)
                return

            # proceed to delete; collect deleted users info for logging
            deletions = []
            try:
                for uid in ids:
                    target = s.query(User).get(uid)
                    if not target:
                        continue
                    # don't allow deleting the last admin (best-effort) — ensure at least one admin remains
                    if any(r.name == 'Admin' for r in getattr(target, 'roles', [])):
                        # check how many admins exist
                        admin_count = s.query(User).join(User.roles).filter(Role.name == 'Admin').count()
                        if admin_count <= 1:
                            QMessageBox.warning(self, "Restricted", "Cannot delete the last Admin user")
                            continue
                    # capture old info for audit before deletion
                    try:
                        old_info = {"username": getattr(target, 'username', None), "roles": [r.name for r in getattr(target, 'roles', [])]}
                    except Exception:
                        old_info = {"username": getattr(target, 'username', None)}
                    s.delete(target)
                    deletions.append({"id": uid, "old": old_info})
                s.commit()
            except Exception as e:
                s.rollback()
                QMessageBox.critical(self, "Error", f"Failed to delete users: {e}")
                return

            # record deletion activities after commit (best-effort)
            try:
                for d in deletions:
                    try:
                        activity_logger.record_activity(self.current_user_id, "delete_user", "User Management", target_id=d.get('id'), old_data=d.get('old'))
                    except Exception:
                        pass
            except Exception:
                pass

        self.reload()
