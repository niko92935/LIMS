import sys
from PyQt5.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QPushButton, QLabel, QGroupBox,
    QHBoxLayout, QDialog, QLineEdit, QFormLayout, QComboBox, QInputDialog,
    QMessageBox, QCheckBox, QScrollArea, QGridLayout, QGraphicsDropShadowEffect, QSizePolicy
)
from PyQt5.QtCore import Qt, QEvent, QObject
from PyQt5.QtGui import QColor, QFontMetrics
import time
from data import get_color
from lab_details import LabDetailWindow
from db_helper import DBHelper
from models import User
import activity_logger
import json
import user_service
from db_session import get_session

# Dictionary to track failed password attempts per lab
_lab_password_attempts = {}
# Dictionary to track lockout timestamp per lab (5 minutes = 300 seconds)
_lab_lockout_time = {}
_LOCKOUT_DURATION = 300  # 5 minutes in seconds

# Helper to check if user is admin
def _is_user_admin(user_id):
    """Check if the current user is an Admin."""
    if not user_id:
        return False
    try:
        with get_session() as s:
            u = s.query(User).get(user_id)
            if not u:
                return False
            # Check if user has 'Admin' role
            for role in getattr(u, 'roles', []):
                if role.name == 'Admin':
                    return True
            return False
    except Exception:
        return False

# Helpers for safely handling JSON-like custom field values
def _is_json(s):
    if not isinstance(s, str):
        return False
    s = s.strip()
    if not s:
        return False
    try:
        json.loads(s)
        return True
    except Exception:
        return False

def _value_from_widget(field):
    txt = (field.text() if hasattr(field, 'text') else str(field)).strip()
    orig = getattr(field, '_orig_value', None)
    if isinstance(orig, (dict, list)):
        if _is_json(txt):
            try:
                return json.loads(txt)
            except Exception:
                return orig
        try:
            if txt == json.dumps(orig, ensure_ascii=False):
                return orig
        except Exception:
            pass
        return orig
    return txt


class CreateLabDialog(QDialog):
    def __init__(self, store=None, lab=None, current_user_id=None):
        super().__init__()
        self.setWindowTitle("Create Lab")
        self.setFixedSize(500, 600)
        self.setStyleSheet("background-color: #f0f0f0;")
        self.custom_fields = []
        self.store = store
        self.lab = lab
        self.current_user_id = current_user_id
        self.db = DBHelper()

        layout = QFormLayout()
        self.name_input = QLineEdit()
        self.room_input = QLineEdit()
        self.incharge_input = QLineEdit()
        self.desc_input = QLineEdit()
        layout.addRow("Lab Name:", self.name_input)

        # Category: build picklist from DB labs' meta categories
        self.category_dropdown = QComboBox()
        try:
            labs_meta = self.db.get_labs_full()
            cats = []
            for L in labs_meta:
                c = L.get("category")
                if c and c not in cats:
                    cats.append(c)
            self.local_categories = cats
            self.category_dropdown.addItems(cats)
        except Exception:
            self.local_categories = []

        self.add_category_btn = QPushButton("Add Category")
        self.add_category_btn.clicked.connect(self.add_category)
        self.delete_category_btn = QPushButton("Delete Category")
        self.delete_category_btn.clicked.connect(self.delete_category)
        cat_layout = QHBoxLayout()
        cat_layout.addWidget(self.category_dropdown)
        cat_layout.addWidget(self.add_category_btn)
        cat_layout.addWidget(self.delete_category_btn)
        layout.addRow("Category:", cat_layout)

        layout.addRow("Room No:", self.room_input)
        layout.addRow("Lab In-charge:", self.incharge_input)
        layout.addRow("Description:", self.desc_input)
        # Password: optional, minimum 8 characters when provided. Leave blank to keep existing when editing.
        self.password_input = QLineEdit()
        self.password_input.setEchoMode(QLineEdit.Password)
        # For creation (no existing lab) password is required; when editing, leaving blank preserves current
        if not self.lab:
            self.password_input.setPlaceholderText("Required - min 8 characters")
        else:
            self.password_input.setPlaceholderText("Leave blank to keep current password")
        layout.addRow("Lab Password:", self.password_input)

        # Custom Fields: build picklist from DB labs' custom keys
        self.custom_field_dropdown = QComboBox()
        try:
            labs_meta = self.db.get_labs_full()
            cfields = []
            for L in labs_meta:
                for k in (L.get("custom") or {}).keys():
                    if k and k not in cfields:
                        cfields.append(k)
            self.local_custom_fields = cfields
            self.custom_field_dropdown.addItems(cfields)
        except Exception:
            self.local_custom_fields = []

        self.add_field_btn = QPushButton("Add Field")
        self.add_field_btn.clicked.connect(self.add_existing_field)
        self.create_field_btn = QPushButton("Create Custom Field")
        self.create_field_btn.clicked.connect(self.create_new_custom_field)
        self.delete_field_btn = QPushButton("Delete Field")
        self.delete_field_btn.clicked.connect(self.delete_custom_field)

        field_layout = QHBoxLayout()
        field_layout.addWidget(self.custom_field_dropdown)
        field_layout.addWidget(self.add_field_btn)
        field_layout.addWidget(self.create_field_btn)
        field_layout.addWidget(self.delete_field_btn)
        layout.addRow("Custom Fields:", field_layout)

        self.custom_field_container = QVBoxLayout()
        layout.addRow(self.custom_field_container)

        create_btn = QPushButton("Create Lab" if not self.lab else "Update Lab")
        create_btn.setStyleSheet("""
            QPushButton {
                background-color: #4CAF50; 
                color: white; 
                font-weight: bold;
                padding: 8px 15px;
                border-radius: 5px;
            }
            QPushButton:hover {
                background-color: #45a049;
            }
        """)
        create_btn.clicked.connect(self.create_lab)
        layout.addWidget(create_btn)

        self.setLayout(layout)
        # populate when editing
        if self.lab:
            self.name_input.setText(self.lab.get("name",""))
            cat = self.lab.get("category","")
            if cat and self.category_dropdown.findText(cat) == -1:
                self.category_dropdown.insertItem(0, cat)
            if cat:
                self.category_dropdown.setCurrentText(cat)
            # show placeholder/hint for password when editing
            if self.lab.get('password'):
                self.password_input.setPlaceholderText("Leave blank to keep current password")

    def _check_permission(self, permission_name: str) -> bool:
        """Check if current user has the required permission."""
        # Use centralized helper to avoid duplicating session logic in GUI
        # classes. The helper will deny-by-default if user_id is falsy or on
        # error.
        try:
            return user_service.check_permission_by_id(self.current_user_id, permission_name)
        except Exception:
            return False

    def _populate_lab_fields(self):
        """Populate form fields when editing an existing lab."""
        if self.lab:
            self.name_input.setText(self.lab.get("name",""))
            cat = self.lab.get("category","")
            if cat and self.category_dropdown.findText(cat) == -1:
                self.category_dropdown.insertItem(0, cat)
            if cat:
                self.category_dropdown.setCurrentText(cat)
            self.room_input.setText(self.lab.get("room",""))
            self.incharge_input.setText(self.lab.get("incharge",""))
            self.desc_input.setText(self.lab.get("desc",""))
            for name, value in (self.lab.get("custom") or {}).items():
                self.add_field_to_form(name, value)

    # --- Category functions ---
    def add_category(self):
        # only allow users with manage_fields permission
        if not self._check_permission("labs.manage_fields"):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to manage lab fields (add category).")
            return

        text, ok = QInputDialog.getText(self, "Add Category", "Enter new category:")
        if ok:
            text = text.strip()
            if not text:
                return
            if text not in self.local_categories:
                self.local_categories.insert(0, text)
            self.category_dropdown.clear()
            self.category_dropdown.addItems(self.local_categories)
            self.category_dropdown.setCurrentIndex(0)

    def delete_category(self):
        current = self.category_dropdown.currentText()
        if not current:
            return
        reply = QMessageBox.question(self, 'Delete Category',
                                     f'Are you sure you want to delete category \"{current}\" from picklist? '
                                     'This will clear the category from any labs that used it.',
                                     QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply == QMessageBox.Yes:
            if not self._check_permission("labs.manage_fields"):
                QMessageBox.warning(self, "Access Denied", "You don't have permission to manage lab fields (delete category).")
                return
            if current in self.local_categories:
                self.local_categories.remove(current)
            idx = self.category_dropdown.findText(current)
            if idx != -1:
                self.category_dropdown.removeItem(idx)
            # Remove category from any lab that uses it (persist change)
            try:
                labs = self.db.get_labs_full()
                for L in labs:
                    if L.get("category") == current:
                        L["category"] = ""
                        self.db.update_lab_full(L["id"], L)
            except Exception:
                pass

    # --- Custom field functions ---
    def create_new_custom_field(self):
        if not self._check_permission("labs.manage_fields"):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to manage lab fields (create custom field).")
            return

        text, ok = QInputDialog.getText(self, "Create Custom Field", "Enter field name:")
        if ok:
            name = text.strip()
            if not name:
                return
            if name not in self.local_custom_fields:
                self.local_custom_fields.insert(0, name)
            self.custom_field_dropdown.clear()
            self.custom_field_dropdown.addItems(self.local_custom_fields)
            self.custom_field_dropdown.setCurrentIndex(0)
            self.add_field_to_form(name)

    def add_existing_field(self):
        if not self._check_permission("labs.manage_fields"):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to manage lab fields (add field).")
            return

        field_name = self.custom_field_dropdown.currentText()
        if field_name:
            self.add_field_to_form(field_name)

    def delete_custom_field(self):
        current = self.custom_field_dropdown.currentText()
        if not current:
            return
        reply = QMessageBox.question(
            self, 'Delete Custom Field',
            f'Are you sure you want to delete \"{current}\" from picklist and remove it from labs?',
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply == QMessageBox.Yes:
            if not self._check_permission("labs.manage_fields"):
                QMessageBox.warning(self, "Access Denied", "You don't have permission to manage lab fields (delete field).")
                return
            if current in self.local_custom_fields:
                self.local_custom_fields.remove(current)
            idx = self.custom_field_dropdown.findText(current)
            if idx != -1:
                self.custom_field_dropdown.removeItem(idx)
            # Remove widgets in the form container that match this field
            for i in reversed(range(self.custom_field_container.count())):
                item = self.custom_field_container.itemAt(i)
                inner_layout = item.layout() if item is not None else None
                if inner_layout:
                    label_widget = inner_layout.itemAt(0).widget() if inner_layout.count() > 0 else None
                    if label_widget and label_widget.text() == current:
                        for j in reversed(range(inner_layout.count())):
                            w = inner_layout.itemAt(j).widget()
                            if w:
                                w.setParent(None)
                        self.custom_field_container.removeItem(inner_layout)
            # Clean up custom_fields list
            self.custom_fields = [cf for cf in self.custom_fields if cf[0] != current]
            # Persist removal across DB labs
            try:
                labs = self.db.get_labs_full()
                for L in labs:
                    custom = L.get("custom", {})
                    if current in custom:
                        custom.pop(current, None)
                        L["custom"] = custom
                        self.db.update_lab_full(L["id"], L)
            except Exception:
                pass

    def add_field_to_form(self, field_name, value=""):
        # avoid duplicate field entries in this dialog
        if any(f[0] == field_name for f in self.custom_fields):
            return

        field_input = QLineEdit()
        field_input.setPlaceholderText(f"Enter {field_name}")
        h_layout = QHBoxLayout()
        label = QLabel(field_name)
        h_layout.addWidget(label)
        h_layout.addWidget(field_input)

        delete_btn = QPushButton("X")
        delete_btn.setFixedSize(25, 25)
        delete_btn.setStyleSheet("background-color:red;color:white;font-weight:bold;border-radius:5px;")

        def remove_field():
            for i in reversed(range(h_layout.count())):
                w = h_layout.itemAt(i).widget()
                if w:
                    w.setParent(None)
            self.custom_field_container.removeItem(h_layout)
            self.custom_fields[:] = [cf for cf in self.custom_fields if cf[0] != field_name]

        delete_btn.clicked.connect(remove_field)
        h_layout.addWidget(delete_btn)

        # set initial value safely and remember original pointer for complex types
        try:
            if isinstance(value, str) or value is None:
                field_input.setText(value or "")
            elif isinstance(value, (dict, list)):
                field_input._orig_value = value
                field_input.setText(json.dumps(value, ensure_ascii=False))
            else:
                field_input.setText(str(value))
        except Exception:
            try:
                field_input.setText(str(value))
            except Exception:
                field_input.setText("")

        if not hasattr(field_input, '_orig_value'):
            field_input._orig_value = value

        self.custom_field_container.addLayout(h_layout)
        self.custom_fields.append((field_name, field_input))

    # --- Create Lab ---
    def create_lab(self):
        # Check permission to create/update labs
        permission = "labs.update" if (self.lab and "id" in self.lab) else "labs.create"
        if not self._check_permission(permission):
            QMessageBox.warning(self, "Access Denied", f"You don't have permission to {permission.split('.')[1]} labs.")
            return

        # build custom dict while preserving original non-string types when possible
        custom = {}
        for name, field in self.custom_fields:
            try:
                custom[name] = _value_from_widget(field)
            except Exception:
                custom[name] = field.text() if getattr(field, 'text', None) else ""

        # password handling: validate when provided, preserve existing on edit when left blank
        pw = self.password_input.text().strip()
        # When creating a new lab, password is mandatory
        creating = not (self.lab and "id" in self.lab)
        if creating:
            if not pw or len(pw) < 8:
                QMessageBox.warning(self, "Invalid Password", "Please enter a password with at least 8 characters to create a lab.")
                return
        else:
            if pw and len(pw) < 8:
                QMessageBox.warning(self, "Invalid Password", "Password must be at least 8 characters long.")
                return

        lab = {
            "name": self.name_input.text(),
            "category": self.category_dropdown.currentText(),
            "room": self.room_input.text(),
            "incharge": self.incharge_input.text(),
            "desc": self.desc_input.text(),
            # include password so creation persists protection
            "password": pw,
            "custom": custom,
            "components": []
        }
        try:
            if self.lab and "id" in self.lab:
                # update existing
                updated = dict(self.lab)
                updated.update(lab)
                # preserve password if editor left the field blank
                if not pw and self.lab.get("password"):
                    updated["password"] = self.lab.get("password")
                else:
                    updated["password"] = pw
                self.db.update_lab_full(self.lab["id"], updated)
                try:
                    activity_logger.record_activity(self.current_user_id, "update_lab", "Labs", target_id=self.lab.get('id'), new_data=updated)
                except Exception:
                    pass
            else:
                nid = self.db.add_lab_full(lab)
                lab["id"] = nid
                # set password for newly created lab
                lab["password"] = pw
                try:
                    activity_logger.record_activity(self.current_user_id, "create_lab", "Labs", target_id=nid, new_data={"name": lab.get('name')})
                except Exception:
                    pass
        except Exception as e:
            QMessageBox.warning(self, "Save Failed", str(e))
            return
        self.accept()


class CardHoverFilter(QObject):
    """Event filter to animate/adjust shadow and style on hover for a card widget."""
    def __init__(self, shadow_effect, base_style="", hover_style="", parent=None):
        super().__init__(parent)
        self.shadow = shadow_effect
        self.base_style = base_style or ""
        # use subtle theme-friendly bluish overlay instead of white
        default_hover = self.base_style + "QGroupBox { transform: translateY(-6px); background-color: rgba(3,105,161,0.08); }"
        self.hover_style = hover_style or default_hover

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Enter:
            try:
                self.shadow.setBlurRadius(20)
                self.shadow.setOffset(0, 6)
            except Exception:
                pass
            try:
                obj.setStyleSheet(self.hover_style)
            except Exception:
                pass
            return False
        if event.type() == QEvent.Leave:
            try:
                self.shadow.setBlurRadius(8)
                self.shadow.setOffset(0, 2)
            except Exception:
                pass
            try:
                obj.setStyleSheet(self.base_style)
            except Exception:
                pass
            return False
        return False


class LabsPage(QWidget):
    def __init__(self, store=None, current_user_id=None):
        super().__init__()
        # keep hover filter references so they aren't GC'd
        self._hover_filters = []
        self.store = store
        self.current_user_id = current_user_id
        self.setWindowTitle("Labs Module")
        self.setGeometry(100, 100, 1000, 600)
        self.setStyleSheet("background-color: #e6f2ff;")

        self.selected_labs = []

        main_layout = QVBoxLayout()
        main_layout.setContentsMargins(15, 15, 15, 15)
        main_layout.setSpacing(10)

        # --- Top buttons ---
        top_btn_widget = QWidget()
        top_btn_layout = QHBoxLayout(top_btn_widget)
        top_btn_layout.setContentsMargins(0,0,0,0)
        top_btn_layout.setAlignment(Qt.AlignLeft)

        self.add_lab_btn = QPushButton("+ Create Lab")
        self.add_lab_btn.setFixedSize(160, 44)
        self.add_lab_btn.setStyleSheet("""
            QPushButton {
                background-color: #007ACC;
                color: white;
                font-size: 16px;
                font-weight: bold;
                border-radius: 22px;
            }
            QPushButton:hover { background-color: #005F99; }
        """)
        self.add_lab_btn.clicked.connect(self.open_create_lab_dialog)
        top_btn_layout.addWidget(self.add_lab_btn)

        self.select_all_btn = QPushButton("Select All")
        self.select_all_btn.setFixedSize(120, 44)
        self.select_all_btn.setStyleSheet("""
            QPushButton {
                background-color: #FFA500;
                color: white;
                font-weight: bold;
                border-radius: 22px;
            }
            QPushButton:hover { background-color: #e69500; }
        """)
        self.select_all_btn.clicked.connect(self.select_all_labs)
        top_btn_layout.addWidget(self.select_all_btn)

        # Deselect All button placed next to Select All
        self.deselect_all_btn = QPushButton("Deselect All")
        self.deselect_all_btn.setFixedSize(120, 44)
        self.deselect_all_btn.setStyleSheet("""
            QPushButton {
                background-color: #9CA3AF; /* grey */
                color: white;
                font-weight: bold;
                border-radius: 22px;
            }
            QPushButton:hover { background-color: #7f8a91; }
        """)
        self.deselect_all_btn.clicked.connect(self.deselect_all_labs)
        top_btn_layout.addWidget(self.deselect_all_btn)

        self.delete_selected_btn = QPushButton("Delete Selected")
        self.delete_selected_btn.setFixedSize(150, 44)
        self.delete_selected_btn.setStyleSheet("""
            QPushButton {
                background-color: #FF4C4C;
                color: white;
                font-weight: bold;
                border-radius: 22px;
            }
            QPushButton:hover { background-color: #e04343; }
        """)
        self.delete_selected_btn.clicked.connect(self.delete_selected_labs)
        top_btn_layout.addWidget(self.delete_selected_btn)

        main_layout.addWidget(top_btn_widget)

        # --- Scrollable area for lab cards ---
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_content = QWidget()
        self.grid_layout = QGridLayout(self.scroll_content)
        self.grid_layout.setContentsMargins(0,0,0,0)
        self.grid_layout.setHorizontalSpacing(20)
        self.grid_layout.setVerticalSpacing(20)
        self.scroll_area.setWidget(self.scroll_content)
        main_layout.addWidget(self.scroll_area)

        self.setLayout(main_layout)
        self.load_labs()

    def open_create_lab_dialog(self):
        # guard creating labs
        if not self._check_permission("labs.create"):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to create labs.")
            return
        dialog = CreateLabDialog(store=self.store, current_user_id=self.current_user_id)
        if dialog.exec_():
            self.load_labs()

    def load_labs(self):
        # Clear layout
        for i in reversed(range(self.grid_layout.count())):
            widget = self.grid_layout.itemAt(i).widget()
            if widget:
                widget.setParent(None)

        # clear stored filters
        self._hover_filters.clear()

        db = DBHelper()
        lab_list = db.get_labs_full()
        
        # Get current user's assigned lab_id (if lab-scoped)
        assigned_lab_id = None
        if self.current_user_id:
            try:
                with get_session() as s:
                    u = s.query(User).get(self.current_user_id)
                    assigned_lab_id = getattr(u, 'lab_id', None) if u else None
            except Exception:
                pass
        
        # Filter labs: apply lab-scoping AND permission check
        # If user has assigned lab_id, they can ONLY see that lab (regardless of permissions)
        # If user has no assigned lab_id, they can see labs they have 'labs.view' permission for
        filtered_labs = []
        for lab in lab_list:
            if assigned_lab_id:
                # Lab-scoped user: only show their assigned lab
                if int(lab.get('id')) == int(assigned_lab_id):
                    filtered_labs.append(lab)
            else:
                # Unrestricted user: check 'labs.view' permission
                if self._check_permission("labs.view"):
                    filtered_labs.append(lab)
                # If no 'labs.view' permission, hide all labs (deny-by-default)
        
        lab_list = filtered_labs
        
        # store for selection operations
        self.lab_list = lab_list
        self.checkboxes = []
        columns = 4
        row, col = 0, 0

        for index, lab in enumerate(lab_list):
            card = QGroupBox()
            card.setMinimumSize(200, 180)
            card.setMaximumSize(280, 320)
            card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            card.setStyleSheet(f"""
                QGroupBox {{
                    background-color: {get_color(index)};
                    border-radius: 10px;
                    padding: 8px;
                }}
            """)

            layout = QVBoxLayout()
            layout.setContentsMargins(8, 8, 8, 8)
            layout.setSpacing(3)
            # top row contains the select checkbox and (optionally) a lock indicator
            checkbox = QCheckBox("Select")
            checkbox.stateChanged.connect(lambda state, l=lab: self.toggle_lab_selection(l, state))
            top_row = QHBoxLayout()
            top_row.setContentsMargins(0, 0, 0, 0)
            top_row.addWidget(checkbox)
            top_row.addStretch()
            # show a small lock icon for password-protected labs
            try:
                if lab.get('password'):
                    # Show unlocked icon for admin users (admin bypass), otherwise show locked icon
                    try:
                        if _is_user_admin(self.current_user_id):
                            lock_lbl = QLabel("🔓")
                            lock_lbl.setToolTip("Password protected — admin bypass enabled")
                        else:
                            lock_lbl = QLabel("🔒")
                            lock_lbl.setToolTip("Password protected — action requires password")
                    except Exception:
                        lock_lbl = QLabel("🔒")
                        lock_lbl.setToolTip("Password protected — action requires password")
                    lock_lbl.setStyleSheet("font-size:14px; color: #333; background: transparent;")
                    top_row.addWidget(lock_lbl)
            except Exception:
                # keep UI robust if lab is missing expected fields
                pass
            layout.addLayout(top_row)
            self.checkboxes.append(checkbox)

            for key, value in [("Name", lab.get('name','')), ("Category", lab.get('category','')), 
                               ("Room", lab.get('room','')), ("In-charge", lab.get('incharge','')), 
                               ("Description", lab.get('desc',''))]:
                lbl = QLabel()
                lbl.setWordWrap(True)
                lbl.setStyleSheet("background: transparent; font-size: 11px;")
                # Elide long text properly
                try:
                    fm = QFontMetrics(lbl.font())
                    plain_val = str(value)
                    elided_val = fm.elidedText(plain_val, Qt.ElideRight, 250)
                    lbl.setText(f"<b>{key}:</b> {elided_val}")
                except Exception:
                    lbl.setText(f"<b>{key}:</b> {value}")
                layout.addWidget(lbl)

            for key, value in (lab.get('custom') or {}).items():
                lbl = QLabel()
                lbl.setWordWrap(True)
                lbl.setStyleSheet("background: transparent; font-size: 10px;")
                # Elide custom field values
                try:
                    fm = QFontMetrics(lbl.font())
                    plain_val = str(value)
                    elided_val = fm.elidedText(plain_val, Qt.ElideRight, 250)
                    lbl.setText(f"<b>{key}:</b> {elided_val}")
                except Exception:
                    lbl.setText(f"<b>{key}:</b> {value}")
                layout.addWidget(lbl)

            btn_layout = QHBoxLayout()
            btn_layout.setContentsMargins(0, 0, 0, 0)
            btn_layout.setSpacing(2)
            edit_btn = QPushButton("Edit")
            delete_btn = QPushButton("Delete")
            open_btn = QPushButton("OPEN")
            edit_btn.setFixedSize(50, 22)
            delete_btn.setFixedSize(50, 22)
            open_btn.setFixedSize(50, 22)
            edit_btn.setStyleSheet("font-size: 10px; padding: 2px;")
            delete_btn.setStyleSheet("font-size: 10px; padding: 2px;")
            open_btn.setStyleSheet("font-size: 10px; padding: 2px;")
            edit_btn.clicked.connect(lambda _, l=lab: self.edit_lab(l))
            delete_btn.clicked.connect(lambda _, l=lab: self.delete_lab(l))
            open_btn.clicked.connect(lambda _, l=lab: self.open_lab_details(l))
            # Admin-only: allow changing lab password directly from card
            try:
                if _is_user_admin(self.current_user_id):
                    change_pw_btn = QPushButton("Change PW")
                    change_pw_btn.setFixedSize(80, 22)
                    change_pw_btn.setStyleSheet("font-size: 10px; padding: 2px;")
                    change_pw_btn.clicked.connect(lambda _, l=lab: self.change_lab_password(l))
                    btn_layout.addWidget(change_pw_btn)
            except Exception:
                pass
            btn_layout.addWidget(edit_btn)
            btn_layout.addWidget(delete_btn)
            btn_layout.addWidget(open_btn)
            layout.addLayout(btn_layout)

            card.setLayout(layout)
            # add hover shadow and style transition (theme-friendly)
            try:
                shadow = QGraphicsDropShadowEffect(card)
                shadow.setBlurRadius(8)
                shadow.setOffset(0, 2)
                shadow.setColor(QColor(0, 0, 0, 40))
                card.setGraphicsEffect(shadow)
                base_style = card.styleSheet()
                hover_style = base_style + "QGroupBox { transform: translateY(-6px); background-color: rgba(3,105,161,0.08); }"
                card.setCursor(Qt.PointingHandCursor)
                filt = CardHoverFilter(shadow, base_style, hover_style, parent=self)
                card.installEventFilter(filt)
                self._hover_filters.append(filt)
            except Exception:
                pass
            self.grid_layout.addWidget(card, row, col)
            col += 1
            if col >= columns:
                col = 0
                row += 1

    def _prompt_and_verify_password(self, lab) -> bool:
        """If the lab has a password, prompt the user and verify it with forget password support."""
        pwd = lab.get("password") if isinstance(lab, dict) else None
        if not pwd:
            return True
        # If current user is an Admin, bypass the password check entirely
        try:
            if _is_user_admin(self.current_user_id):
                return True
        except Exception:
            # On error while checking admin, fall back to normal behavior
            pass
        
        lab_id = lab.get("id")
        
        # Initialize attempt counter if not present
        if lab_id not in _lab_password_attempts:
            _lab_password_attempts[lab_id] = 0
        
        # Check if lab is currently locked due to max attempts
        if lab_id in _lab_lockout_time:
            current_time = time.time()
            elapsed = current_time - _lab_lockout_time[lab_id]
            if elapsed < _LOCKOUT_DURATION:
                remaining = int(_LOCKOUT_DURATION - elapsed)
                minutes = remaining // 60
                seconds = remaining % 60
                QMessageBox.warning(
                    self,
                    "Lab Locked",
                    f"Lab is locked due to too many incorrect password attempts.\n"
                    f"Please try again in {minutes} minute(s) and {seconds} second(s)."
                )
                return False
            else:
                # Lockout period has expired; reset and continue
                del _lab_lockout_time[lab_id]
                _lab_password_attempts[lab_id] = 0
        
        try:
            while True:
                attempts_left = 5 - _lab_password_attempts[lab_id]
                attempts_msg = f" ({attempts_left} attempts left)" if attempts_left > 0 else ""
                
                txt, ok = QInputDialog.getText(
                    self, 
                    "Password Required", 
                    f'Enter password for "{lab.get("name","")}"' + attempts_msg, 
                    QLineEdit.Password
                )
                if not ok:
                    return False
                
                if txt == pwd:
                    # Reset attempts on success
                    _lab_password_attempts[lab_id] = 0
                    return True
                
                # Incorrect password: increment attempts and block after max attempts
                _lab_password_attempts[lab_id] += 1
                # Log failed password attempt
                try:
                    activity_logger.record_activity(
                        self.current_user_id,
                        "failed_password_attempt",
                        "Labs",
                        target_id=lab_id,
                        old_data={"lab_name": lab.get("name"), "attempt_number": _lab_password_attempts[lab_id]}
                    )
                except Exception:
                    pass
                # If maximum attempts reached, deny further tries (no forget-password flow)
                if _lab_password_attempts[lab_id] >= 5:
                    # Lock the lab for 5 minutes
                    _lab_lockout_time[lab_id] = time.time()
                    # Log lockout event
                    try:
                        activity_logger.record_activity(
                            self.current_user_id,
                            "lab_locked",
                            "Labs",
                            target_id=lab_id,
                            old_data={"lab_name": lab.get("name"), "reason": "Maximum password attempts exceeded"}
                        )
                    except Exception:
                        pass
                    QMessageBox.warning(
                        self,
                        "Access Denied",
                        "Maximum password attempts reached. Access denied. Lab will be locked for 5 minutes."
                    )
                    return False
                else:
                    # Show wrong password message with remaining attempts
                    QMessageBox.warning(
                        self,
                        "Access Denied",
                        f"Incorrect password. {attempts_left - 1} attempts remaining."
                    )
        except Exception:
            return False

    def toggle_lab_selection(self, lab, state):
        if state == Qt.Checked:
            if lab not in self.selected_labs:
                self.selected_labs.append(lab)
        else:
            if lab in self.selected_labs:
                self.selected_labs.remove(lab)

    def select_all_labs(self):
        db = DBHelper()
        lab_list = db.get_labs_full()
        self.selected_labs = list(lab_list)
        for cb in self.checkboxes:
            cb.setChecked(True)

    def deselect_all_labs(self):
        # clear selection list and uncheck all checkboxes
        self.selected_labs.clear()
        for cb in self.checkboxes:
            cb.setChecked(False)

    def _check_permission(self, permission_name: str) -> bool:
        """Check if current user has the required permission.

        This mirrors the behavior implemented in other UI classes and
        ensures permission checks deny by default if we can't verify the
        current user or an error occurs.
        """
        # Delegate to centralized helper which handles session and denial
        try:
            return user_service.check_permission_by_id(self.current_user_id, permission_name)
        except Exception:
            return False

    def delete_selected_labs(self):
        if not self.selected_labs:
            QMessageBox.information(self, "Delete Labs", "No labs selected!")
            return
        # Only users with delete permission can delete selected labs
        if not self._check_permission("labs.delete"):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to delete labs.")
            return
        reply = QMessageBox.question(self, "Delete Selected",
                                     f"Are you sure you want to delete {len(self.selected_labs)} labs?",
                                     QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply == QMessageBox.Yes:
            db = DBHelper()
            for lab in list(self.selected_labs):
                try:
                    # require password if the lab has one
                    try:
                        if not self._prompt_and_verify_password(lab):
                            # skip this lab
                            continue
                    except Exception:
                        # if verification fails for any reason, skip this lab
                        continue
                    if "id" in lab:
                        # collect components (children) names for logging
                        try:
                            comps = db.get_components_tree(lab["id"]) or []
                        except Exception:
                            comps = []
                        def _collect(nodes):
                            out = []
                            for n in nodes:
                                out.append(n)
                                out.extend(_collect(n.get("children", []) or []))
                            return out
                        flat = _collect(comps)

                        # delete lab and related rows
                        db.delete_lab(lab["id"])

                        # record lab deletion and each child deletion (name only)
                        try:
                            activity_logger.record_activity(self.current_user_id if hasattr(self, 'current_user_id') else None, "delete_lab", "Labs", target_id=lab.get('id'), old_data=lab.get('name'))
                        except Exception:
                            pass
                        try:
                            for node in flat:
                                try:
                                    activity_logger.record_activity(self.current_user_id if hasattr(self, 'current_user_id') else None, "delete", "Components", target_id=node.get('id'), old_data=node.get('name'))
                                except Exception:
                                    pass
                        except Exception:
                            pass
                except Exception:
                    pass
            self.selected_labs.clear()
            self.load_labs()

    def edit_lab(self, lab):
        # guard editing labs
        if not self._check_permission("labs.update"):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to edit labs.")
            return
        # ensure password if lab is protected
        try:
            if not self._prompt_and_verify_password(lab):
                return
        except Exception:
            return
        # open dialog prefilled and let CreateLabDialog handle update
        dialog = CreateLabDialog(store=self.store, lab=lab, current_user_id=self.current_user_id)
        if dialog.exec_():
            self.load_labs()

    def delete_lab(self, lab):
        # Check permission to delete labs
        if not self._check_permission("labs.delete"):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to delete labs.")
            return

        # require password if protected
        try:
            if not self._prompt_and_verify_password(lab):
                return
        except Exception:
            return

        reply = QMessageBox.question(self, 'Delete Confirmation',
                                     f'Are you sure you want to delete "{lab.get('name','')}"?',
                                     QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply == QMessageBox.Yes:
            db = DBHelper()
            if "id" in lab:
                # collect components for logging
                try:
                    comps = db.get_components_tree(lab["id"]) or []
                except Exception:
                    comps = []
                def _collect(nodes):
                    out = []
                    for n in nodes:
                        out.append(n)
                        out.extend(_collect(n.get("children", []) or []))
                    return out
                flat = _collect(comps)

                db.delete_lab(lab["id"])
                try:
                    activity_logger.record_activity(self.current_user_id if hasattr(self, 'current_user_id') else None, "delete_lab", "Labs", target_id=lab.get('id'), old_data=lab.get('name'))
                except Exception:
                    pass
                try:
                    for node in flat:
                        try:
                            activity_logger.record_activity(self.current_user_id if hasattr(self, 'current_user_id') else None, "delete", "Components", target_id=node.get('id'), old_data=node.get('name'))
                        except Exception:
                            pass
                except Exception:
                    pass
            self.load_labs()

    def open_lab_details(self, lab):
        # guard viewing lab details
        if not self._check_permission("labs.view"):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to view labs.")
            return
        # fetch fresh lab dict from DB by id
        db = DBHelper()
        lab_obj = lab
        if isinstance(lab, dict) and "id" in lab:
            labs = db.get_labs_full()
            lab_obj = next((l for l in labs if l["id"] == lab["id"]), None)
        if lab_obj is None:
            QMessageBox.warning(self, "Open Lab", "Could not find selected lab.")
            return
        # verify password before opening details
        try:
            if not self._prompt_and_verify_password(lab_obj):
                return
        except Exception:
            return
        self.detail_window = LabDetailWindow(lab_obj, current_user_id=self.current_user_id)
        self.detail_window.show()

    def change_lab_password(self, lab):
        """Allow Admin users to change a lab's password from the lab card."""
        try:
            if not _is_user_admin(self.current_user_id):
                QMessageBox.warning(self, "Access Denied", "Only Admin users can change lab passwords.")
                return
        except Exception:
            QMessageBox.warning(self, "Access Denied", "Unable to verify admin privileges.")
            return

        if not lab or "id" not in lab:
            QMessageBox.warning(self, "Change Password", "Invalid lab selected.")
            return

        new_pwd, ok = QInputDialog.getText(
            self,
            "Change Lab Password",
            f'Enter new password for "{lab.get("name","")}" (minimum 8 characters):',
            QLineEdit.Password
        )
        if not ok:
            return
        if not new_pwd or len(new_pwd) < 8:
            QMessageBox.warning(self, "Invalid Password", "Password must be at least 8 characters long.")
            try:
                activity_logger.record_activity(
                    self.current_user_id,
                    "change_password_failed",
                    "Labs",
                    target_id=lab.get('id'),
                    old_data={"lab_name": lab.get('name'), "reason": "Password too short"}
                )
            except Exception:
                pass
            return

        try:
            db = DBHelper()
            labs = db.get_labs_full()
            lab_obj = next((l for l in labs if l["id"] == lab["id"]), None)
            if lab_obj:
                lab_obj["password"] = new_pwd
                db.update_lab_full(lab["id"], lab_obj)
                # update local object so UI reflects change
                lab["password"] = new_pwd
                _lab_password_attempts[lab["id"]] = 0
                try:
                    activity_logger.record_activity(
                        self.current_user_id,
                        "change_password",
                        "Labs",
                        target_id=lab.get('id'),
                        old_data={"lab_name": lab_obj.get('name'), "password_changed": True},
                        new_data={"lab_name": lab_obj.get('name'), "password_changed": True}
                    )
                except Exception:
                    pass
                QMessageBox.information(self, "Success", "Lab password changed successfully.")
            else:
                QMessageBox.warning(self, "Change Password", "Lab not found in database.")
        except Exception as e:
            try:
                activity_logger.record_activity(
                    self.current_user_id,
                    "change_password_failed",
                    "Labs",
                    target_id=lab.get('id') if lab else None,
                    old_data={"lab_name": lab.get('name') if lab else None, "reason": str(e)}
                )
            except Exception:
                pass
            QMessageBox.warning(self, "Error", f"Failed to change password: {str(e)}")


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = LabsPage()
    window.show()
    sys.exit(app.exec_())
