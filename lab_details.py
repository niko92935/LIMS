from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGroupBox, QLabel, QPushButton,
    QLineEdit, QDialog, QComboBox, QInputDialog, QMessageBox, QScrollArea, QFormLayout, QSizePolicy, QGraphicsDropShadowEffect, QSpinBox, QCheckBox
)
from PyQt5.QtCore import Qt, QEvent, QObject, QRect
from PyQt5.QtGui import QColor, QFontMetrics
from data import get_color
from db_helper import DBHelper
from models import User
import activity_logger
import json
import user_service
from db_session import get_session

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
    """Return a safe value from a QLineEdit field.

    If the widget had a non-string original value (dict/list), prefer to preserve that
    original value unless the user provided valid JSON which can be parsed back into
    a dict/list. This avoids silently converting complex structures into plain strings.
    """
    txt = (field.text() if hasattr(field, 'text') else str(field)).strip()
    orig = getattr(field, '_orig_value', None)
    if isinstance(orig, (dict, list)):
        if _is_json(txt):
            try:
                parsed = json.loads(txt)
                return parsed
            except Exception:
                return orig
        try:
            if txt == json.dumps(orig, ensure_ascii=False):
                return orig
        except Exception:
            pass
        # If the user provided non-JSON edits / text, keep original to avoid corruption
        return orig
    return txt

# ---------- Add missing hover filter class ----------
class CardHoverFilter(QObject):
    """Event filter to animate/adjust shadow and style on hover for card widgets."""
    def __init__(self, shadow_effect, base_style="", hover_style="", parent=None):
        super().__init__(parent)
        self.shadow = shadow_effect
        self.base_style = base_style or ""
        # theme-friendly bluish overlay
        default_hover = self.base_style + "QGroupBox { transform: translateY(-6px); background-color: rgba(3,105,161,0.06); }"
        self.hover_style = hover_style or default_hover

    def eventFilter(self, obj, event):
        try:
            if event.type() == QEvent.Enter:
                if self.shadow:
                    self.shadow.setBlurRadius(20)
                    self.shadow.setOffset(0, 6)
                obj.setStyleSheet(self.hover_style)
                return False
            if event.type() == QEvent.Leave:
                if self.shadow:
                    self.shadow.setBlurRadius(8)
                    self.shadow.setOffset(0, 2)
                obj.setStyleSheet(self.base_style)
                return False
        except Exception:
            pass
        return False

# Build module-level picklists from DB (fallback to empty lists)
try:
    _db_tmp = DBHelper()
    _labs_meta = _db_tmp.get_labs_full() or []
    component_categories = []
    component_custom_fields = []
    component_actions = []
    component_statuses = []
    for L in _labs_meta:
        c = L.get("category")
        if c and c not in component_categories:
            component_categories.append(c)
        for k in (L.get("custom") or {}).keys():
            if k and k not in component_custom_fields:
                component_custom_fields.append(k)
        # traverse components tree to collect statuses and custom actions if present
        def _collect_statuses(nodes):
            for n in nodes or []:
                st = (n.get("status") or "").strip()
                if st and st not in component_statuses:
                    component_statuses.append(st)
                # collect custom actions from node if any
                for act in (n.get("actions") or []) or []:
                    if act and act not in component_actions:
                        component_actions.append(act)
                _collect_statuses(n.get("children", []) or [])
        _collect_statuses(L.get("components", []) or [])
    # ensure common dashboard statuses are present and in a sensible order
    for s in ["Active", "Damaged", "Under Maintenance", "Repaired", "Replaced"]:
        if s not in component_statuses:
            component_statuses.insert(len(component_statuses), s)
except Exception:
    component_categories = []
    component_custom_fields = []
    component_actions = []
    component_statuses = ["Active", "Damaged", "Under Maintenance", "Repaired", "Replaced"]


class ComponentDialog(QDialog):
    def __init__(self, component=None):
        super().__init__()
        self.setWindowTitle("Component")
        # allow dialog to expand so advanced area is visible on smaller devices
        self.setMinimumSize(400, 350)
        self.custom_fields = []

        layout = QFormLayout()
        self.name_input = QLineEdit()
        self.desc_input = QLineEdit()
        layout.addRow("Component Name:", self.name_input)

        # Category dropdown + add/delete
        self.category_dropdown = QComboBox()
        self.category_dropdown.addItems(component_categories)
        self.add_cat_btn = QPushButton("Add Category")
        self.add_cat_btn.clicked.connect(self.add_category)
        self.del_cat_btn = QPushButton("Delete Category")
        self.del_cat_btn.clicked.connect(self.delete_category)
        cat_layout = QHBoxLayout()
        cat_layout.addWidget(self.category_dropdown)
        cat_layout.addWidget(self.add_cat_btn)
        cat_layout.addWidget(self.del_cat_btn)
        layout.addRow("Category:", cat_layout)

        layout.addRow("Description:", self.desc_input)

        # Status dropdown
        self.status_dropdown = QComboBox()
        self.status_dropdown.addItems(component_statuses + component_actions)
        layout.addRow("Status:", self.status_dropdown)

        # --- Inventory integration for components: allow selecting an in-stock inventory item and qty
        try:
            from db_session import get_session
            from models import InventoryItem
            comp_inv_items = []
            with get_session() as s:
                invs = s.query(InventoryItem).filter(InventoryItem.status.ilike('%stock%')).filter(InventoryItem.quantity > 0).order_by(InventoryItem.name).all()
                for it in invs:
                    comp_inv_items.append((it.id, it.name, it.category, int(getattr(it, 'quantity', 0))))
        except Exception:
            comp_inv_items = []

        if comp_inv_items:
            inv_layout = QHBoxLayout()
            self.inventory_dropdown = QComboBox()
            self.inventory_dropdown.addItem("-- Select from inventory --", None)
            for iid, name, cat, qty in comp_inv_items:
                self.inventory_dropdown.addItem(f"{name} ({qty})", iid)
            self.inventory_qty_spin = QSpinBox()
            self.inventory_qty_spin.setMinimum(1)
            self.inventory_qty_spin.setMaximum(comp_inv_items[0][3] if comp_inv_items else 1)
            self.inventory_qty_spin.setValue(1)
            self.inventory_qty_spin.setEnabled(False)

            # create quick maps for name/category lookup
            comp_inv_name_map = {iid: name for (iid, name, _cat, _qty) in comp_inv_items}
            comp_inv_cat_map = {iid: cat for (iid, name, cat, _qty) in comp_inv_items}

            def _on_comp_inv_change(idx):
                iid = self.inventory_dropdown.itemData(idx)
                if not iid:
                    self.inventory_qty_spin.setEnabled(False)
                    return
                avail = next((q for (id_, n, c, q) in comp_inv_items if id_ == iid), 1)
                try:
                    self.inventory_qty_spin.setMaximum(avail)
                    self.inventory_qty_spin.setEnabled(True)
                    if self.inventory_qty_spin.value() > avail:
                        self.inventory_qty_spin.setValue(avail)
                except Exception:
                    pass
                # ensure the selected inventory name/category are added to custom fields for visibility
                try:
                    inv_name = comp_inv_name_map.get(iid)
                    inv_cat = comp_inv_cat_map.get(iid)
                    if inv_name:
                        found = False
                        for name, widget in self.custom_fields:
                            if name == 'Model/Entity':
                                try:
                                    widget.setText(str(inv_name))
                                except Exception:
                                    pass
                                found = True
                                break
                        if not found:
                            self.add_field_to_form('Model/Entity', inv_name)
                    # if the inventory entry has a category, add it to the shared category picklist
                    if inv_cat:
                        try:
                            if inv_cat not in component_categories:
                                component_categories.insert(0, inv_cat)
                            # refresh this dialog's category dropdown and preselect
                            try:
                                self.category_dropdown.clear()
                                self.category_dropdown.addItems(component_categories)
                                self.category_dropdown.setCurrentText(inv_cat)
                            except Exception:
                                pass
                        except Exception:
                            pass
                    # also ensure the selected quantity is visible as a custom field
                    try:
                        used = int(self.inventory_qty_spin.value() or 0)
                        if used > 0:
                            # create/update a custom Quantity field so cards show it
                            found_q = False
                            for nm, widget in self.custom_fields:
                                if nm == 'Quantity':
                                    try:
                                        widget.setText(str(used))
                                    except Exception:
                                        pass
                                    found_q = True
                                    break
                            if not found_q:
                                self.add_field_to_form('Quantity', str(used))
                    except Exception:
                        pass
                except Exception:
                    pass

            self.inventory_dropdown.currentIndexChanged.connect(_on_comp_inv_change)
            inv_layout.addWidget(self.inventory_dropdown)
            inv_layout.addWidget(QLabel("Qty:"))
            inv_layout.addWidget(self.inventory_qty_spin)
            layout.addRow("Use In-stock:", inv_layout)

        # Custom Fields
        self.custom_field_dropdown = QComboBox()
        self.custom_field_dropdown.addItems(component_custom_fields)
        self.add_field_btn = QPushButton("Add Field")
        self.add_field_btn.clicked.connect(self.add_existing_field)
        self.create_field_btn = QPushButton("Create Field")
        self.create_field_btn.clicked.connect(self.create_new_field)
        self.del_field_btn = QPushButton("Delete Field")
        self.del_field_btn.clicked.connect(self.delete_field)
        field_layout = QHBoxLayout()
        field_layout.addWidget(self.custom_field_dropdown)
        field_layout.addWidget(self.add_field_btn)
        field_layout.addWidget(self.create_field_btn)
        field_layout.addWidget(self.del_field_btn)
        layout.addRow("Custom Fields:", field_layout)

        self.custom_field_container = QVBoxLayout()
        layout.addRow(self.custom_field_container)

        # Save Button + Advanced options
        # remember whether we're editing an existing component; if not, this is a create
        self._is_edit = True if component else False
        save_btn = QPushButton("Save")
        save_btn.clicked.connect(self._on_save_clicked)
        save_btn.setMinimumHeight(36)

        # Advanced options toggle (collapsible area) - RESPONSIVE DESIGN
        self.advanced_btn = QPushButton("▼ Advanced Options")
        self.advanced_btn.setCheckable(True)
        self.advanced_btn.setChecked(False)
        self.advanced_btn.setToolTip("Show advanced options")
        self.advanced_btn.setMinimumHeight(40)
        self.advanced_btn.setStyleSheet("""
            QPushButton {
                text-align: left;
                padding-left: 10px;
                background-color: #f0f0f0;
                border: 1px solid #ddd;
                border-radius: 4px;
                font-weight: bold;
                font-size: 12px;
            }
            QPushButton:hover {
                background-color: #e8e8e8;
            }
        """)

        self._advanced_area = QGroupBox()
        self._advanced_area.setTitle("Advanced Options")
        self._advanced_area.setVisible(False)
        self._advanced_area.setStyleSheet("""
            QGroupBox {
                border: 2px solid #ddd;
                border-radius: 4px;
                margin-top: 8px;
                padding-top: 12px;
                font-weight: bold;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 3px 0 3px;
            }
        """)
        adv_layout = QVBoxLayout()
        adv_layout.setContentsMargins(12, 12, 12, 12)
        adv_layout.setSpacing(8)
        # 'Instock items mendatory' checkbox (default ON)
        self.adv_require_instock = QCheckBox("Instock items mendatory")
        self.adv_require_instock.setChecked(True)
        self.adv_require_instock.setMinimumHeight(28)
        self.adv_require_instock.setStyleSheet("font-size: 12px; padding: 4px;")
        adv_layout.addWidget(self.adv_require_instock)
        self._advanced_area.setLayout(adv_layout)

        def _toggle_adv():
            # toggle visibility and update button text
            is_visible = self.advanced_btn.isChecked()
            self._advanced_area.setVisible(is_visible)
            arrow = "▼" if is_visible else "▶"
            self.advanced_btn.setText(f"{arrow} Advanced Options")
            try:
                # adjust dialog size so the advanced area becomes visible immediately
                self.adjustSize()
            except Exception:
                pass
        self.advanced_btn.toggled.connect(lambda _: _toggle_adv())
        
        # Put advanced toggle on its own row for responsiveness
        adv_h = QHBoxLayout()
        adv_h.addWidget(self.advanced_btn)
        layout.addRow(adv_h)
        # advanced area below
        layout.addRow(self._advanced_area)
        # Save button on its own row
        save_h = QHBoxLayout()
        save_h.addStretch()
        save_h.addWidget(save_btn)
        layout.addRow(save_h)

        self.setLayout(layout)

        # If editing existing component
        if component:
            # component may be DB-derived (keys optional)
            self.name_input.setText(component.get('name', ''))
            cat = component.get('category', '')
            if cat and cat not in component_categories:
                component_categories.insert(0, cat)
            self.category_dropdown.clear()
            self.category_dropdown.addItems(component_categories)
            if cat:
                self.category_dropdown.setCurrentText(cat)
            self.desc_input.setText(component.get('desc', ''))
            for k, v in (component.get('custom') or {}).items():
                # do not expose internal fields (prefixed with '_') in the edit dialog
                if isinstance(k, str) and k.startswith('_'):
                    continue
                if k not in component_custom_fields:
                    component_custom_fields.insert(0, k)
                self.add_field_to_form(k, v)
            self.custom_field_dropdown.clear()
            self.custom_field_dropdown.addItems(component_custom_fields)
            # if editing and this component was linked to inventory earlier, preselect the dropdown
            try:
                inv_src = (component.get('custom') or {}).get('_inventory_source')
                inv_id = None
                inv_qty = None
                if isinstance(inv_src, dict):
                    inv_id = inv_src.get('id')
                    inv_qty = inv_src.get('qty')
                if not inv_id:
                    inv_id = component.get('inventory_item_id') or component.get('inventory_id')
                if inv_id and hasattr(self, 'inventory_dropdown'):
                    for idx in range(self.inventory_dropdown.count()):
                        if self.inventory_dropdown.itemData(idx) == inv_id:
                            self.inventory_dropdown.setCurrentIndex(idx)
                            try:
                                if inv_qty is not None:
                                    self.inventory_qty_spin.setValue(int(inv_qty))
                            except Exception:
                                pass
                            break
            except Exception:
                pass

    # --- Category Functions ---
    def add_category(self):
        text, ok = QInputDialog.getText(self, "Add Category", "Enter category name:")
        if ok and text.strip():
            if text.strip() not in component_categories:
                component_categories.insert(0, text.strip())
            self.category_dropdown.clear()
            self.category_dropdown.addItems(component_categories)
            self.category_dropdown.setCurrentIndex(0)

    def delete_category(self):
        current = self.category_dropdown.currentText()
        if current in component_categories:
            reply = QMessageBox.question(self, "Delete Category", f'Delete "{current}"?', QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if reply == QMessageBox.Yes:
                component_categories.remove(current)
                self.category_dropdown.clear()
                self.category_dropdown.addItems(component_categories)

    # --- Custom Fields ---
    def create_new_field(self):
        text, ok = QInputDialog.getText(self, "Create Field", "Enter field name:")
        if ok and text.strip():
            if text.strip() not in component_custom_fields:
                component_custom_fields.insert(0, text.strip())
            self.custom_field_dropdown.clear()
            self.custom_field_dropdown.addItems(component_custom_fields)
            self.custom_field_dropdown.setCurrentIndex(0)
            self.add_field_to_form(text.strip())

    def add_existing_field(self):
        field_name = self.custom_field_dropdown.currentText()
        if field_name:
            self.add_field_to_form(field_name)

    def delete_field(self):
        current = self.custom_field_dropdown.currentText()
        if current in component_custom_fields:
            reply = QMessageBox.question(self, "Delete Field", f'Delete "{current}"?', QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if reply == QMessageBox.Yes:
                component_custom_fields.remove(current)
                self.custom_field_dropdown.clear()
                self.custom_field_dropdown.addItems(component_custom_fields)
                for i in reversed(range(self.custom_field_container.count())):
                    layout_item = self.custom_field_container.itemAt(i)
                    if layout_item is not None:
                        h_layout = layout_item
                        try:
                            label_widget = h_layout.itemAt(0).widget()
                            if label_widget and label_widget.text() == current:
                                for j in reversed(range(h_layout.count())):
                                    w = h_layout.itemAt(j).widget()
                                    if w:
                                        w.setParent(None)
                        except Exception:
                            pass

    def add_field_to_form(self, field_name, value=""):
        field_input = QLineEdit()
        field_input.setPlaceholderText(f"Enter {field_name}")
        # Ensure only strings are passed to setText. If value is a dict/list (or other non-str),
        # serialize to JSON for display and keep original value attached to the widget so
        # save logic can try to restore the original type (without changing features).
        try:
            if isinstance(value, str) or value is None:
                field_input.setText(value or "")
            elif isinstance(value, (dict, list)):
                # store original non-string value to allow restoring on save
                field_input._orig_value = value
                field_input.setText(json.dumps(value, ensure_ascii=False))
            else:
                # for numbers and other types, use string representation
                field_input.setText(str(value))
        except Exception:
            try:
                field_input.setText(str(value))
            except Exception:
                field_input.setText("")
        h_layout = QHBoxLayout()
        label = QLabel(field_name)
        h_layout.addWidget(label)
        h_layout.addWidget(field_input)

        del_btn = QPushButton("X")
        del_btn.setFixedSize(25, 25)
        del_btn.setStyleSheet("background-color:red;color:white;font-weight:bold;border-radius:5px;")
        def remove_field():
            for i in reversed(range(h_layout.count())):
                w = h_layout.itemAt(i).widget()
                if w:
                    w.setParent(None)
            try:
                self.custom_field_container.removeItem(h_layout)
            except Exception:
                pass
        del_btn.clicked.connect(remove_field)
        h_layout.addWidget(del_btn)
        self.custom_field_container.addLayout(h_layout)
        # remember the original value if not set above
        if not hasattr(field_input, '_orig_value'):
            field_input._orig_value = value
        self.custom_fields.append((field_name, field_input))

    def _on_save_clicked(self):
        # If a create operation (not edit) and an inventory dropdown exists, require a selection
        try:
            # only require a selection when the advanced 'require instock' toggle is ON
            require_instock = True
            try:
                require_instock = bool(getattr(self, 'adv_require_instock', None) and self.adv_require_instock.isChecked())
            except Exception:
                pass
            if require_instock and not self._is_edit and hasattr(self, 'inventory_dropdown') and self.inventory_dropdown.count() > 0:
                if not self.inventory_dropdown.currentData():
                    QMessageBox.warning(self, "Missing Selection", "Please select an in-stock inventory item to create this component.")
                    return
        except Exception:
            pass
        # otherwise accept the dialog
        try:
            self.accept()
        except Exception:
            try:
                super().accept()
            except Exception:
                pass


class SubDetailDialog(QDialog):
    def __init__(self, component, sub_detail=None):
        super().__init__()
        self.setWindowTitle("Sub-detail")
        self.setFixedSize(400, 350)
        self.component = component
        self.custom_fields = []

        layout = QFormLayout()
        self.name_input = QLineEdit()
        self.desc_input = QLineEdit()
        layout.addRow("Sub-detail Name:", self.name_input)

        # Category
        self.category_dropdown = QComboBox()
        self.category_dropdown.addItems(component_categories)
        self.add_cat_btn = QPushButton("Add Category")
        self.add_cat_btn.clicked.connect(self.add_category)
        self.del_cat_btn = QPushButton("Delete Category")
        self.del_cat_btn.clicked.connect(self.delete_category)
        cat_layout = QHBoxLayout()
        cat_layout.addWidget(self.category_dropdown)
        cat_layout.addWidget(self.add_cat_btn)
        cat_layout.addWidget(self.del_cat_btn)
        layout.addRow("Category:", cat_layout)

        layout.addRow("Description:", self.desc_input)

        # Custom fields
        self.custom_field_dropdown = QComboBox()
        self.custom_field_dropdown.addItems(component_custom_fields)
        self.add_field_btn = QPushButton("Add Field")
        self.add_field_btn.clicked.connect(self.add_existing_field)
        self.create_field_btn = QPushButton("Create Field")
        self.create_field_btn.clicked.connect(self.create_new_field)
        self.del_field_btn = QPushButton("Delete Field")
        self.del_field_btn.clicked.connect(self.delete_field)
        field_layout = QHBoxLayout()
        field_layout.addWidget(self.custom_field_dropdown)
        field_layout.addWidget(self.add_field_btn)
        field_layout.addWidget(self.create_field_btn)
        field_layout.addWidget(self.del_field_btn)
        layout.addRow("Custom Fields:", field_layout)

        self.custom_field_container = QVBoxLayout()
        layout.addRow(self.custom_field_container)

        # Save button
        save_btn = QPushButton("Save")
        save_btn.clicked.connect(self.accept)
        layout.addWidget(save_btn)

        self.setLayout(layout)

        if sub_detail:
            self.name_input.setText(sub_detail.get('name',''))
            cat = sub_detail.get('category','')
            if cat and cat not in component_categories:
                component_categories.insert(0, cat)
            self.category_dropdown.clear()
            self.category_dropdown.addItems(component_categories)
            if cat:
                self.category_dropdown.setCurrentText(cat)
            self.desc_input.setText(sub_detail.get('desc',''))
            for k, v in (sub_detail.get('custom') or {}).items():
                # hide internal fields from the edit UI
                if isinstance(k, str) and k.startswith('_'):
                    continue
                if k not in component_custom_fields:
                    component_custom_fields.insert(0, k)
                self.add_field_to_form(k, v)
            self.custom_field_dropdown.clear()
            self.custom_field_dropdown.addItems(component_custom_fields)

    def add_category(self):
        text, ok = QInputDialog.getText(self, "Add Category", "Enter category name:")
        if ok and text.strip():
            if text.strip() not in component_categories:
                component_categories.insert(0, text.strip())
            self.category_dropdown.clear()
            self.category_dropdown.addItems(component_categories)
            self.category_dropdown.setCurrentIndex(0)

    def delete_category(self):
        current = self.category_dropdown.currentText()
        if current in component_categories:
            reply = QMessageBox.question(self, 'Delete Category',
                                         f'Are you sure to delete "{current}"?',
                                         QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if reply == QMessageBox.Yes:
                component_categories.remove(current)
                self.category_dropdown.clear()
                self.category_dropdown.addItems(component_categories)

    def create_new_field(self):
        text, ok = QInputDialog.getText(self, "Create Field", "Enter field name:")
        if ok and text.strip():
            if text.strip() not in component_custom_fields:
                component_custom_fields.insert(0, text.strip())
            self.custom_field_dropdown.clear()
            self.custom_field_dropdown.addItems(component_custom_fields)
            self.custom_field_dropdown.setCurrentIndex(0)
            self.add_field_to_form(text.strip())

    def add_existing_field(self):
        field_name = self.custom_field_dropdown.currentText()
        if field_name:
            self.add_field_to_form(field_name)

    def delete_field(self):
        current = self.custom_field_dropdown.currentText()
        if current in component_custom_fields:
            reply = QMessageBox.question(self, 'Delete Field',
                                         f'Are you sure to delete "{current}"?',
                                         QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if reply == QMessageBox.Yes:
                component_custom_fields.remove(current)
                self.custom_field_dropdown.clear()
                self.custom_field_dropdown.addItems(component_custom_fields)
                for i in reversed(range(self.custom_field_container.count())):
                    layout_item = self.custom_field_container.itemAt(i)
                    if layout_item is not None:
                        h_layout = layout_item
                        label_widget = h_layout.itemAt(0).widget()
                        if label_widget and label_widget.text() == current:
                            for j in reversed(range(h_layout.count())):
                                widget = h_layout.itemAt(j).widget()
                                if widget:
                                    widget.setParent(None)

    def add_field_to_form(self, field_name, value=""):
        field_input = QLineEdit()
        field_input.setPlaceholderText(f"Enter {field_name}")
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
        h_layout = QHBoxLayout()
        label = QLabel(field_name)
        h_layout.addWidget(label)
        h_layout.addWidget(field_input)

        del_btn = QPushButton("X")
        del_btn.setFixedSize(25, 25)
        del_btn.setStyleSheet("background-color:red;color:white;font-weight:bold;border-radius:5px;")
        def remove_field():
            for i in reversed(range(h_layout.count())):
                w = h_layout.itemAt(i).widget()
                if w:
                    w.setParent(None)
            try:
                self.custom_field_container.removeItem(h_layout)
            except Exception:
                pass
        del_btn.clicked.connect(remove_field)
        h_layout.addWidget(del_btn)
        self.custom_field_container.addLayout(h_layout)
        if not hasattr(field_input, '_orig_value'):
            field_input._orig_value = value
        self.custom_fields.append((field_name, field_input))


class LabDetailWindow(QWidget):
    def __init__(self, lab, parent=None, current_user_id: int = None):
        super().__init__(parent)
        self.lab = lab or {}
        self.db = DBHelper()
        # optionally attribute actions to a current_user_id when provided
        self.current_user_id = current_user_id
        
        # Combined lab-scoping + permission enforcement:
        # - If user has assigned lab_id, they can ONLY access that lab (lab_id takes priority)
        # - If user has no lab_id but lacks 'labs.view' permission, deny access
        if self.current_user_id and self.lab.get('id'):
            try:
                with get_session() as s:
                    u = s.query(User).get(self.current_user_id)
                    user_lab_id = getattr(u, 'lab_id', None) if u else None
                    
                    # Check lab-scoping first: if user has assigned lab, they can ONLY access that lab
                    if user_lab_id and int(user_lab_id) != int(self.lab.get('id')):
                        from PyQt5.QtWidgets import QMessageBox
                        QMessageBox.warning(None, "Access Denied", "You don't have access to this lab.")
                        self.setWindowTitle("Access Denied")
                        return
                    
                    # If user has no assigned lab, check 'labs.view' permission
                    if not user_lab_id:
                        if not user_service.check_permission(u, 'labs.view'):
                            from PyQt5.QtWidgets import QMessageBox
                            QMessageBox.warning(None, "Access Denied", "You don't have permission to view this lab.")
                            self.setWindowTitle("Access Denied")
                            return
            except Exception:
                pass
        
        self.setWindowTitle(f"Lab Details - {self.lab.get('name','')}")
        self.setGeometry(50, 50, 1000, 600)
        self.setStyleSheet("background-color: #f5f5f5;")
        # keep filters so they are not GC'd
        self._hover_filters = []

        main_layout = QVBoxLayout()
        main_layout.setContentsMargins(15, 15, 15, 15)
        main_layout.setSpacing(10)

        # --- Lab Info ---
        lab_info = QGroupBox("Lab Info")
        lab_layout = QVBoxLayout()
        for key, value in [("Name", self.lab.get('name','')), ("Category", self.lab.get('category','')),
                           ("Room", self.lab.get('room','')), ("In-charge", self.lab.get('incharge','')),
                           ("Description", self.lab.get('desc',''))]:
            lbl = QLabel(f"<b>{key}:</b> {value}")
            lbl.setStyleSheet("background: transparent;")
            lab_layout.addWidget(lbl)
        lab_info.setLayout(lab_layout)
        main_layout.addWidget(lab_info)

        # --- Components Section ---
        self.comp_widget = QWidget()
        self.comp_layout = FlowLayout()  # Flow layout allows wrapping
        self.comp_widget.setLayout(self.comp_layout)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.comp_widget)
        main_layout.addWidget(scroll)

        # + Add Component button
        add_comp_btn = QPushButton("+ Add Component")
        add_comp_btn.setFixedSize(120, 35)
        add_comp_btn.setStyleSheet("""
            QPushButton {background-color:#007ACC;color:white;font-weight:bold;border-radius:5px;}
            QPushButton:hover {background-color:#005F99;}
        """)
        add_comp_btn.clicked.connect(self.add_component)
        main_layout.addWidget(add_comp_btn, alignment=Qt.AlignHCenter)

        self.setLayout(main_layout)
        self.load_components()

    def _check_permission(self, permission_name: str) -> bool:
        """Centralized permission check for LabDetailWindow using user id."""
        try:
            return user_service.check_permission_by_id(self.current_user_id, permission_name)
        except Exception:
            return False

    # helper to search tree for a node id
    def _find_node_in_tree(self, tree, node_id):
        for n in tree:
            if n.get("id") == node_id:
                return n
            child = self._find_node_in_tree(n.get("children", []), node_id)
            if child:
                return child
        return None

    def _collect_all_descendants(self, node):
        """Recursively collect this node and all its children into a flat list."""
        result = [node]
        for child in node.get("children", []) or []:
            result.extend(self._collect_all_descendants(child))
        return result

    def load_components(self):
        # clear existing
        for i in reversed(range(self.comp_layout.count())):
            item = self.comp_layout.itemAt(i)
            if item:
                w = item.widget()
                if w:
                    w.setParent(None)

        # load from DB if lab has id
        comps = []
        try:
            if "id" in self.lab and self.lab["id"]:
                comps = self.db.get_components_tree(self.lab["id"])
            else:
                comps = self.lab.get("components", [])
        except Exception:
            comps = self.lab.get("components", [])

        for idx, comp in enumerate(comps):
            self.add_component_card(comp, idx)

    def add_component_card(self, comp, index):
        card = QGroupBox()
        card.setMinimumSize(200, 180)
        card.setMaximumSize(280, 280)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        card.setStyleSheet(f"QGroupBox {{background-color: {get_color(index)}; border-radius:10px;padding:8px;}}")
        layout = QVBoxLayout()
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(4)

        for key, value in [("Name", comp.get('name','')), ("Category", comp.get('category','')),
                           ("Description", comp.get('desc',''))]:
            lbl = QLabel(f"<b>{key}:</b> {value}")
            lbl.setWordWrap(True)
            lbl.setStyleSheet("background: transparent;")
            # Elide text if too long
            try:
                fm = QFontMetrics(lbl.font())
                elided_text = fm.elidedText(f"<b>{key}:</b> {value}", Qt.ElideRight, 260)
                lbl.setText(elided_text)
            except Exception:
                pass
            layout.addWidget(lbl)
            lbl.setStyleSheet("background: transparent;")
            layout.addWidget(lbl)

        # Custom fields — hide internal keys and convert _inventory_source to friendly labels if needed
        raw_custom = comp.get('custom') or {}
        display_custom = [(k, v) for (k, v) in raw_custom.items() if not (isinstance(k, str) and k.startswith('_'))]
        # fallback: if _inventory_source exists but no Model/Entity present, try to fetch friendly values
        if ('Model/Entity' not in raw_custom) and raw_custom.get('_inventory_source'):
            try:
                inv_info = raw_custom.get('_inventory_source')
                iid = None
                if isinstance(inv_info, dict):
                    iid = inv_info.get('id')
                if iid:
                    from db_session import get_session
                    from models import InventoryItem
                    with get_session() as s:
                        inv = s.query(InventoryItem).get(iid)
                        if inv:
                            display_custom.append(('Model/Entity', inv.name or ''))
                            # prefer inventory category as component category for display if not already set
                            try:
                                if not comp.get('category') and inv.category:
                                    comp['category'] = inv.category
                                    if inv.category not in component_categories:
                                        component_categories.insert(0, inv.category)
                                # no Model Category custom field — category shown via the main Category label (inventory category applied to component if missing)
                            except Exception:
                                pass
            except Exception:
                pass
        for k, v in display_custom:
            lbl = QLabel(f"<b>{k}:</b> {v}")
            lbl.setWordWrap(True)
            lbl.setStyleSheet("background: transparent;")
            # Elide long custom field values
            try:
                fm = QFontMetrics(lbl.font())
                elided_text = fm.elidedText(f"<b>{k}:</b> {v}", Qt.ElideRight, 260)
                lbl.setText(elided_text)
            except Exception:
                pass
            layout.addWidget(lbl)

        # Status/action dropdown
        status_layout = QHBoxLayout()
        status_layout.setContentsMargins(0, 0, 0, 0)
        status_layout.setSpacing(2)
        status_dropdown = QComboBox()
        status_dropdown.addItems(component_statuses + component_actions)
        status_dropdown.setCurrentText(comp.get("status", component_statuses[0] if component_statuses else "Active"))
        status_dropdown.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        status_dropdown.setMinimumWidth(100)

        add_action_btn = QPushButton("+")
        add_action_btn.setFixedSize(22, 22)
        add_action_btn.clicked.connect(lambda _, dd=status_dropdown: self.add_custom_action(dd))
        del_action_btn = QPushButton("X")
        del_action_btn.setFixedSize(22, 22)
        del_action_btn.clicked.connect(lambda _, dd=status_dropdown: self.delete_custom_action(dd))

        status_label = QLabel("Status:")
        status_label.setStyleSheet("background: transparent; font-size: 11px;")

        arrow_btn = QPushButton("▾")
        arrow_btn.setFixedSize(18, 18)
        arrow_btn.setFlat(True)
        arrow_btn.setStyleSheet("background: transparent; border: none; font-size: 12px;")
        arrow_btn.setCursor(Qt.PointingHandCursor)
        arrow_btn.clicked.connect(lambda _, dd=status_dropdown: dd.showPopup())

        combo_container = QHBoxLayout()
        combo_container.setContentsMargins(0, 0, 0, 0)
        combo_container.setSpacing(1)
        combo_container.addWidget(status_dropdown)
        combo_container.addWidget(arrow_btn)
        combo_wrapper = QWidget()
        combo_wrapper.setLayout(combo_container)

        status_layout.addWidget(status_label)
        status_layout.addWidget(combo_wrapper)
        status_layout.addWidget(add_action_btn)
        status_layout.addWidget(del_action_btn)
        layout.addLayout(status_layout)

        # Buttons: Open / Edit / Delete
        btn_layout = QHBoxLayout()
        btn_layout.setContentsMargins(0, 0, 0, 0)
        btn_layout.setSpacing(2)
        open_btn = QPushButton("Open")
        edit_btn = QPushButton("Edit")
        delete_btn = QPushButton("Delete")
        open_btn.setFixedSize(48, 22)
        edit_btn.setFixedSize(48, 22)
        delete_btn.setFixedSize(48, 22)
        open_btn.setStyleSheet("font-size: 10px; padding: 2px;")
        edit_btn.setStyleSheet("font-size: 10px; padding: 2px;")
        delete_btn.setStyleSheet("font-size: 10px; padding: 2px;")

        open_btn.clicked.connect(lambda _, c=comp: self.open_component_items(c))
        edit_btn.clicked.connect(lambda _, c=comp: self.edit_component(c))
        delete_btn.clicked.connect(lambda _, c=comp: self.delete_component(c))

        btn_layout.addWidget(open_btn)
        btn_layout.addWidget(edit_btn)
        btn_layout.addWidget(delete_btn)
        layout.addLayout(btn_layout)

        card.setLayout(layout)

        # apply hover effect & shadow (recursive for component cards)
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

        self.comp_layout.addWidget(card)

    # --- Add/Edit/Delete (DB-backed) ---
    def add_component(self):
        # Permission: allow either lab detail-level or generic component creation
        if not (self._check_permission("lab_details.add_component") or self._check_permission("components.create")):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to add components.")
            return
        # Check if inventory is empty before allowing component creation
        try:
            from db_session import get_session
            from models import InventoryItem
            with get_session() as s:
                inv_count = s.query(InventoryItem).filter(InventoryItem.quantity > 0).count()
                if inv_count == 0:
                    QMessageBox.warning(self, "Out of products", "No inventory items available. Cannot add new components.")
                    return
        except Exception:
            # If DB check fails, continue anyway (non-critical)
            pass
        
        dialog = ComponentDialog()
        if dialog.exec_() == QDialog.Accepted:
            # build custom dict while preserving original non-string types when possible
            custom = {}
            for name, field in dialog.custom_fields:
                try:
                    custom[name] = _value_from_widget(field)
                except Exception:
                    # fallback to text
                    custom[name] = (field.text().strip() if getattr(field, 'text', None) else "")

            comp = {
                "name": dialog.name_input.text().strip(),
                "category": dialog.category_dropdown.currentText(),
                "desc": dialog.desc_input.text().strip(),
                # build custom dict while preserving original non-string types when possible
                "custom": custom,
                "status": dialog.status_dropdown.currentText() if getattr(dialog, "status_dropdown", None) else "Active"
            }
            # if dialog provided an inventory selection, record it in the component's custom data
            try:
                iid = getattr(dialog, 'inventory_dropdown', None) and dialog.inventory_dropdown.currentData()
                used = int(getattr(dialog, 'inventory_qty_spin', None) and dialog.inventory_qty_spin.value() or 0)
                if iid and used > 0:
                    comp.setdefault('custom', {})
                    comp['custom']['_inventory_source'] = {'id': iid, 'qty': used}
                    # make quantity visible on cards via friendly custom field
                    try:
                        comp['custom']['Quantity'] = int(used)
                    except Exception:
                        comp['custom']['Quantity'] = str(used)
                    # also attempt to record a friendly Model/Entity and apply inventory category to the saved component/item
                    try:
                        from db_session import get_session
                        from models import InventoryItem
                        with get_session() as s:
                            inv = s.query(InventoryItem).get(iid)
                            if inv:
                                try:
                                    comp['custom']['Model/Entity'] = inv.name or ''
                                except Exception:
                                    pass
                                try:
                                    # prefer to set the component's category and add to picklist instead
                                    if inv.category:
                                        # ensure global category picklist contains this category
                                        if inv.category not in component_categories:
                                            component_categories.insert(0, inv.category)
                                        # set component category if missing
                                        if not comp.get('category'):
                                            comp['category'] = inv.category
                                except Exception:
                                    pass
                    except Exception:
                        pass
            except Exception:
                pass
            try:
                if "id" in self.lab and self.lab["id"]:
                    new_id = self.db.add_component(self.lab["id"], None, comp)
                    try:
                        activity_logger.record_activity(self.current_user_id if hasattr(self, 'current_user_id') else None, "add_component", "Components", target_id=new_id, new_data={"name": comp.get('name')})
                    except Exception:
                        pass
                else:
                    self.lab.setdefault("components", []).append(comp)
                # If the dialog included an inventory selection, decrement that inventory item
                try:
                    iid = getattr(dialog, 'inventory_dropdown', None) and dialog.inventory_dropdown.currentData()
                    used = int(getattr(dialog, 'inventory_qty_spin', None) and dialog.inventory_qty_spin.value() or 0)
                    if iid and used > 0:
                        try:
                            from db_session import get_session
                            from models import InventoryItem
                            with get_session() as s:
                                inv = s.query(InventoryItem).get(iid)
                                if inv:
                                    curr = int(getattr(inv, 'quantity', 0) or 0)
                                    inv.quantity = max(curr - used, 0)
                                    if inv.quantity <= 0:
                                        inv.status = 'Out of stock'
                                    s.commit()
                        except Exception as _e:
                            print('Inventory update error (component):', _e)
                except Exception:
                    pass
            except Exception as e:
                QMessageBox.warning(self, "Save Failed", str(e))
        self.load_components()

    def edit_component(self, comp):
        # Permission: require edit permission at lab-details or component level
        if not (self._check_permission("lab_details.edit_component") or self._check_permission("components.update")):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to edit components.")
            return
        dialog = ComponentDialog(comp)
        if dialog.exec_() == QDialog.Accepted:
            # build custom dict while preserving original non-string types when possible
            custom = {}
            for name, field in dialog.custom_fields:
                try:
                    custom[name] = _value_from_widget(field)
                except Exception:
                    custom[name] = (field.text().strip() if getattr(field, 'text', None) else "")

            # detect inventory selection in dialog and record linkage + friendly labels
            try:
                iid = getattr(dialog, 'inventory_dropdown', None) and dialog.inventory_dropdown.currentData()
                used = int(getattr(dialog, 'inventory_qty_spin', None) and dialog.inventory_qty_spin.value() or 0)
                if iid and used > 0:
                    try:
                        custom.setdefault('_inventory_source', {'id': iid, 'qty': used})
                        # keep a friendly Quantity field for UI/card display
                        try:
                            custom['Quantity'] = int(used)
                        except Exception:
                            custom['Quantity'] = str(used)
                        # ensure friendly fields exist too
                        from db_session import get_session
                        from models import InventoryItem
                        with get_session() as s:
                            inv = s.query(InventoryItem).get(iid)
                            if inv:
                                try:
                                    custom.setdefault('Model/Entity', inv.name or '')
                                except Exception:
                                    pass
                                # category handled via the dialog's category_dropdown; ensure picklist includes it
                                try:
                                    if inv.category and inv.category not in component_categories:
                                        component_categories.insert(0, inv.category)
                                        try:
                                            self.category_dropdown.clear()
                                            self.category_dropdown.addItems(component_categories)
                                            self.category_dropdown.setCurrentText(inv.category)
                                        except Exception:
                                            pass
                                except Exception:
                                    pass
                    except Exception:
                        pass
            except Exception:
                pass

            updated = {
                "name": dialog.name_input.text().strip(),
                "category": dialog.category_dropdown.currentText(),
                "desc": dialog.desc_input.text().strip(),
                # preserve original non-string types (dict/list) when editing
                "custom": custom,
                "status": dialog.status_dropdown.currentText() if getattr(dialog, "status_dropdown", None) else comp.get("status","Active")
            }
            try:
                # Adjust inventory counts: if the component previously referenced a different
                # inventory entry restore that amount, and decrement the newly-selected one.
                try:
                    # determine original stored inventory linkage (fresh DB node if available)
                    orig_src = None
                    if comp.get('id') and self.lab.get('id'):
                        try:
                            tree = self.db.get_components_tree(self.lab['id'])
                            node = self._find_node_in_tree(tree, comp.get('id')) if tree else None
                        except Exception:
                            node = None
                        if node:
                            orig_src = (node.get('custom') or {}).get('_inventory_source')
                    else:
                        orig_src = (comp.get('custom') or {}).get('_inventory_source')

                    new_src = custom.get('_inventory_source') if isinstance(custom.get('_inventory_source'), dict) else None
                    if orig_src or new_src:
                        from db_session import get_session
                        from models import InventoryItem
                        with get_session() as s:
                            # restore previous source if switching to a different inventory record
                            if isinstance(orig_src, dict) and orig_src.get('id'):
                                try:
                                    o_iid = orig_src.get('id')
                                    o_qty = int(orig_src.get('qty') or 0)
                                    # if switching to a different inventory item, restore old qty
                                    if new_src is None or (isinstance(new_src, dict) and new_src.get('id') != o_iid):
                                        old_inv = s.query(InventoryItem).get(o_iid)
                                        if old_inv and o_qty > 0:
                                            curr = int(getattr(old_inv, 'quantity', 0) or 0)
                                            old_inv.quantity = curr + o_qty
                                            if old_inv.quantity > 0:
                                                old_inv.status = 'In-stock'
                                except Exception:
                                    pass

                            # decrement new source appropriately
                            if isinstance(new_src, dict) and new_src.get('id'):
                                try:
                                    n_iid = new_src.get('id')
                                    n_qty = int(new_src.get('qty') or 0)
                                    new_inv = s.query(InventoryItem).get(n_iid)
                                    if new_inv and n_qty > 0:
                                        curr = int(getattr(new_inv, 'quantity', 0) or 0)
                                        # if it's the same inventory item as before, only change by the diff
                                        if isinstance(orig_src, dict) and orig_src.get('id') == n_iid:
                                            o_qty = int(orig_src.get('qty') or 0)
                                            diff = n_qty - o_qty
                                            if diff > 0:
                                                take = min(curr, diff)
                                                new_inv.quantity = curr - take
                                                if new_inv.quantity <= 0:
                                                    new_inv.status = 'Out of stock'
                                            elif diff < 0:
                                                # user reduced used quantity; restore stock
                                                new_inv.quantity = curr + ( -diff )
                                                if new_inv.quantity > 0:
                                                    new_inv.status = 'In-stock'
                                        else:
                                            take = min(curr, n_qty)
                                            new_inv.quantity = curr - take
                                            if new_inv.quantity <= 0:
                                                new_inv.status = 'Out of stock'
                                except Exception:
                                    pass
                            try:
                                s.commit()
                            except Exception:
                                pass
                except Exception:
                    pass

                # if this component already exists in DB, merge preserved fields
                # (lab_id, parent_id) then update; otherwise update the in-memory dict
                if comp.get("id"):
                    # merge preserved fields from DB node so update doesn't wipe lab_id/parent_id
                    try:
                        tree = self.db.get_components_tree(self.lab["id"]) if self.lab.get("id") else []
                        node = self._find_node_in_tree(tree, comp.get("id")) if tree else None
                    except Exception:
                        node = None
                    if node:
                        merged = dict(node)
                        merged.update(updated)
                        self.db.update_component(comp["id"], merged)
                        try:
                            activity_logger.record_activity(self.current_user_id if hasattr(self, 'current_user_id') else None, "update_component", "Components", target_id=comp.get('id'), new_data=updated)
                        except Exception:
                            pass
                    else:
                        self.db.update_component(comp["id"], updated)
                else:
                    comp.update(updated)
            except Exception as e:
                QMessageBox.warning(self, "Update Failed", str(e))
        self.load_components()

    def delete_component(self, comp):
        # Permission: require delete permission
        if not (self._check_permission("lab_details.delete_component") or self._check_permission("components.delete")):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to delete components.")
            return

        reply = QMessageBox.question(self, "Delete", "Delete this component and all its children?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply == QMessageBox.Yes:
            try:
                # Collect all nodes (this component and all descendants) for logging
                nodes_to_log = []
                if comp.get("id") and self.lab.get("id"):
                    try:
                        tree = self.db.get_components_tree(self.lab["id"]) if self.lab.get("id") else []
                        node = self._find_node_in_tree(tree, comp.get("id")) if tree else None
                    except Exception:
                        node = None
                    if node:
                        nodes_to_log = self._collect_all_descendants(node)
                else:
                    nodes_to_log = [comp]
                
                # If this component was created from an inventory item, restore stock
                inv_info = None
                if comp.get("id") and self.lab.get("id"):
                    # fetch fresh node to read stored custom JSON
                    try:
                        tree = self.db.get_components_tree(self.lab["id"]) if self.lab.get("id") else []
                        node = self._find_node_in_tree(tree, comp.get("id")) if tree else None
                    except Exception:
                        node = None
                    if node:
                        inv_info = (node.get('custom') or {}).get('_inventory_source')
                else:
                    inv_info = (comp.get('custom') or {}).get('_inventory_source')
                if inv_info:
                    try:
                        from db_session import get_session
                        from models import InventoryItem
                        iid = inv_info.get('id')
                        qty = int(inv_info.get('qty', 0) or 0)
                        if iid and qty > 0:
                            with get_session() as s:
                                inv = s.query(InventoryItem).get(iid)
                                if inv:
                                    curr = int(getattr(inv, 'quantity', 0) or 0)
                                    inv.quantity = curr + qty
                                    if inv.quantity > 0:
                                        inv.status = 'In-stock'
                                    s.commit()
                    except Exception as _e:
                        print('Inventory restore error (component):', _e)
                if comp.get("id"):
                    self.db.delete_component(comp["id"])
                    # Log each node deletion with its name only
                    try:
                        for node in nodes_to_log:
                            activity_logger.record_activity(self.current_user_id if hasattr(self, 'current_user_id') else None, "delete", "Components", target_id=node.get('id'), old_data=node.get('name'))
                    except Exception:
                        pass
                else:
                    if comp in self.lab.get("components", []):
                        self.lab["components"].remove(comp)
            except Exception as e:
                QMessageBox.warning(self, "Delete Failed", str(e))
        self.load_components()

    def open_component_items(self, comp):
        # Permission: require view permission on lab-details or components
        if not (self._check_permission("lab_details.view") or self._check_permission("components.view")):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to view component items.")
            return

        try:
            # ensure comp is the fresh DB node if possible
            node = comp
            if comp.get("id") and self.lab.get("id"):
                tree = self.db.get_components_tree(self.lab["id"])
                # helper to find node
                def _find(tree_list, nid):
                    for n in tree_list:
                        if n.get("id") == nid:
                            return n
                        c = _find(n.get("children", []), nid)
                        if c: return c
                    return None
                found = _find(tree, comp.get("id"))
                if found:
                    node = found
            # do NOT pass LabDetailWindow as parent so updates remain local to dialog
            # forward current_user_id so nested dialogs enforce the same permissions
            dlg = ItemsDialog(node, parent=None, current_user_id=self.current_user_id)
            dlg.exec_()
            # do NOT force reload of LabDetailWindow here
        except Exception:
            pass

    def add_custom_action(self, dropdown):
        # Permission: manage custom actions within lab details
        if not self._check_permission("lab_details.manage_custom_actions"):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to manage custom actions.")
            return

        text, ok = QInputDialog.getText(self, "Custom Action", "Enter action name:")
        if ok and text.strip():
            if text.strip() not in component_actions:
                component_actions.insert(0, text.strip())
            dropdown.clear()
            dropdown.addItems(component_statuses + component_actions)
            dropdown.setCurrentText(text.strip())

    def delete_custom_action(self, dropdown):
        current = dropdown.currentText()
        if not self._check_permission("lab_details.manage_custom_actions"):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to manage custom actions.")
            return
        if current in component_actions:
            reply = QMessageBox.question(self, "Delete Action", f"Delete '{current}'?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if reply == QMessageBox.Yes:
                component_actions.remove(current)
                dropdown.clear()
                dropdown.addItems(component_statuses + component_actions)


# --- FlowLayout Class ---
from PyQt5.QtWidgets import QLayout
from PyQt5.QtCore import QPoint, QRect, QSize

class FlowLayout(QLayout):
    def __init__(self, parent=None, margin=0, spacing=6):
        super().__init__(parent)
        if parent is not None:
            self.setContentsMargins(margin, margin, margin, margin)
        self._spacing = spacing
        self.itemList = []

    def addItem(self, item):
        self.itemList.append(item)

    def count(self):
        return len(self.itemList)

    def itemAt(self, index):
        if 0 <= index < len(self.itemList):
            return self.itemList[index]
        return None

    def takeAt(self, index):
        if 0 <= index < len(self.itemList):
            return self.itemList.pop(index)
        return None

    def expandingDirections(self):
        return 0

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self.doLayout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self.doLayout(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for item in self.itemList:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        size += QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        return size

    def doLayout(self, rect, testOnly):
        x = rect.x()
        y = rect.y()
        lineHeight = 0
        effectiveSpacing = self._spacing
        right = rect.x() + rect.width()
        for item in self.itemList:
            widget = item.widget()
            spaceX = effectiveSpacing
            spaceY = effectiveSpacing
            nextX = x + item.sizeHint().width() + spaceX
            if nextX - spaceX > right and lineHeight > 0:
                x = rect.x()
                y = y + lineHeight + spaceY
                nextX = x + item.sizeHint().width() + spaceX
                lineHeight = 0
            if not testOnly:
                item.setGeometry(QRect(QPoint(x, y), item.sizeHint()))
            x = nextX
            lineHeight = max(lineHeight, item.sizeHint().height())
        return y + lineHeight - rect.y()


# --- AddItemDialog & ComponentItemsDialog (DB-backed) ---
from PyQt5.QtWidgets import QTextEdit, QSpacerItem

class AddItemDialog(QDialog):
    def __init__(self, comp, item=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add / Edit Item")
        # allow dialog to expand so advanced area is visible on smaller devices
        self.setMinimumSize(420, 420)
        self.comp = comp
        self.custom_fields = []

        layout = QFormLayout(self)

        # Basic fields
        self.name_input = QLineEdit()
        self.category_dropdown = QComboBox()
        self.category_dropdown.addItems(component_categories)

        # category add/delete
        self.add_cat_btn = QPushButton("Add Category")
        self.add_cat_btn.clicked.connect(self.add_category)
        self.del_cat_btn = QPushButton("Delete Category")
        self.del_cat_btn.clicked.connect(self.delete_category)
        cat_layout = QHBoxLayout()
        cat_layout.addWidget(self.category_dropdown)
        cat_layout.addWidget(self.add_cat_btn)
        cat_layout.addWidget(self.del_cat_btn)

        self.desc_input = QLineEdit()
        layout.addRow("Name:", self.name_input)
        layout.addRow("Category:", cat_layout)
        layout.addRow("Description:", self.desc_input)

        # Status (per-item)
        self.status_dropdown = QComboBox()
        self.status_dropdown.addItems(component_statuses + component_actions)
        layout.addRow("Status:", self.status_dropdown)

        # --- Inventory integration: show in-stock inventory items (if any)
        try:
            # use SQLAlchemy session if available; import locally to avoid hard dependency
            from db_session import get_session
            from models import InventoryItem
            inv_items = []
            with get_session() as s:
                invs = s.query(InventoryItem).filter(InventoryItem.status.ilike('%stock%')).filter(InventoryItem.quantity > 0).order_by(InventoryItem.name).all()
                for it in invs:
                    inv_items.append((it.id, it.name, it.category, int(getattr(it, 'quantity', 0))))
        except Exception:
            inv_items = []

        if inv_items:
            inv_layout = QHBoxLayout()
            self.inventory_dropdown = QComboBox()
            # first entry = no-selection
            self.inventory_dropdown.addItem("-- Select from inventory --", None)
            for iid, name, cat, qty in inv_items:
                self.inventory_dropdown.addItem(f"{name} ({qty})", iid)
            self.inventory_qty_spin = QSpinBox()
            self.inventory_qty_spin.setMinimum(1)
            # default max to first item's qty (will be adjusted on change)
            self.inventory_qty_spin.setMaximum(inv_items[0][3] if inv_items else 1)
            self.inventory_qty_spin.setValue(1)
            self.inventory_qty_spin.setEnabled(False)

            # map id -> name and id -> category for quick lookup when adding custom fields
            inv_name_map = {iid: name for (iid, name, _cat, _qty) in inv_items}
            inv_cat_map = {iid: cat for (iid, _name, cat, _qty) in inv_items}

            def _on_inv_change(idx):
                iid = self.inventory_dropdown.itemData(idx)
                    # if no selection, disable qty and remove any Model/Entity custom field we previously added
                if not iid:
                    self.inventory_qty_spin.setEnabled(False)
                    # remove any existing Model/Entity custom field we previously added
                    try:
                        for i in reversed(range(self.custom_field_container.count())):
                            item = self.custom_field_container.itemAt(i)
                            inner = item.layout() if item is not None else None
                            if inner:
                                label_widget = inner.itemAt(0).widget() if inner.count() > 0 else None
                                if label_widget and label_widget.text() == 'Model/Entity':
                                    # remove widgets in inner layout
                                    for j in reversed(range(inner.count())):
                                        w = inner.itemAt(j).widget()
                                        if w:
                                            w.setParent(None)
                                    self.custom_field_container.removeItem(inner)
                                    # cleanup custom_fields list: remove Model/Entity only
                                    self.custom_fields = [cf for cf in self.custom_fields if cf[0] != 'Model/Entity']
                                    break
                    except Exception:
                        pass
                    return
                avail = next((q for (id_, n, c, q) in inv_items if id_ == iid), 1)
                try:
                    self.inventory_qty_spin.setMaximum(avail)
                    self.inventory_qty_spin.setEnabled(True)
                    if self.inventory_qty_spin.value() > avail:
                        self.inventory_qty_spin.setValue(avail)
                except Exception:
                    pass
                # ensure the selected inventory name is present as a custom field so it appears on item cards
                try:
                    inv_name = inv_name_map.get(iid)
                    inv_cat = inv_cat_map.get(iid)
                    # if custom field already exists, update; otherwise add Model/Entity
                    if inv_name:
                        found = False
                        for name, widget in self.custom_fields:
                            if name == 'Model/Entity':
                                try:
                                    widget.setText(str(inv_name))
                                except Exception:
                                    pass
                                found = True
                                break
                        if not found:
                            self.add_field_to_form('Model/Entity', inv_name)
                    # for inventory category, add to global picklist and preselect this dialog's category
                    if inv_cat:
                        try:
                            if inv_cat not in component_categories:
                                component_categories.insert(0, inv_cat)
                            try:
                                self.category_dropdown.clear()
                                self.category_dropdown.addItems(component_categories)
                                self.category_dropdown.setCurrentText(inv_cat)
                            except Exception:
                                pass
                        except Exception:
                            pass
                except Exception:
                    pass

            self.inventory_dropdown.currentIndexChanged.connect(_on_inv_change)
            inv_layout.addWidget(self.inventory_dropdown)
            inv_layout.addWidget(QLabel("Qty:"))
            inv_layout.addWidget(self.inventory_qty_spin)
            layout.addRow("Use In-stock:", inv_layout)

        # Custom fields area
        self.custom_field_dropdown = QComboBox()
        self.custom_field_dropdown.addItems(component_custom_fields)
        self.add_field_btn = QPushButton("Add Field")
        self.add_field_btn.clicked.connect(self.add_existing_field)
        self.create_field_btn = QPushButton("Create Field")
        self.create_field_btn.clicked.connect(self.create_new_field)
        self.del_field_btn = QPushButton("Delete Field")
        self.del_field_btn.clicked.connect(self.delete_field)
        fld_layout = QHBoxLayout()
        fld_layout.addWidget(self.custom_field_dropdown)
        fld_layout.addWidget(self.add_field_btn)
        fld_layout.addWidget(self.create_field_btn)
        fld_layout.addWidget(self.del_field_btn)
        layout.addRow("Custom Fields:", fld_layout)

        # container where added custom fields appear
        self.custom_field_container = QVBoxLayout()
        layout.addRow(self.custom_field_container)

        # OK / Cancel
        btn_h = QHBoxLayout()
        btn_h.addStretch()
        # when editing an existing item, show "Update" to make intent explicit
        # track whether this dialog is for editing an existing item or creating a new one
        self._is_edit = True if item else False
        ok_label = "Update" if item else "OK"
        ok_btn = QPushButton(ok_label)
        cancel_btn = QPushButton("Cancel")
        ok_btn.clicked.connect(self._on_ok_clicked)
        cancel_btn.clicked.connect(self.reject)
        btn_h.addWidget(ok_btn)
        btn_h.addWidget(cancel_btn)
        # Advanced options toggle (collapsible) - responsive
        self.advanced_btn = QPushButton("▼ Advanced Options")
        self.advanced_btn.setCheckable(True)
        self.advanced_btn.setChecked(False)
        self.advanced_btn.setToolTip("Show advanced options")
        self.advanced_btn.setMinimumHeight(40)
        self.advanced_btn.setStyleSheet("""
            QPushButton {
                text-align: left;
                padding-left: 10px;
                background-color: #f0f0f0;
                border: 1px solid #ddd;
                border-radius: 4px;
                font-weight: bold;
                font-size: 12px;
            }
            QPushButton:hover { background-color: #e8e8e8; }
        """)

        self._advanced_area = QGroupBox()
        self._advanced_area.setTitle("Advanced Options")
        self._advanced_area.setVisible(False)
        adv_layout = QVBoxLayout()
        adv_layout.setContentsMargins(8,8,8,8)
        self.adv_require_instock = QCheckBox("Instock items mendatory")
        self.adv_require_instock.setChecked(True)
        self.adv_require_instock.setMinimumHeight(28)
        adv_layout.addWidget(self.adv_require_instock)
        self._advanced_area.setLayout(adv_layout)

        def _toggle_adv():
            is_visible = self.advanced_btn.isChecked()
            self._advanced_area.setVisible(is_visible)
            arrow = "▼" if is_visible else "▶"
            self.advanced_btn.setText(f"{arrow} Advanced Options")
            try:
                self.adjustSize()
            except Exception:
                pass
        self.advanced_btn.toggled.connect(lambda _: _toggle_adv())

        # place advanced button on its own row and OK/Cancel on separate row for responsiveness
        adv_row = QHBoxLayout()
        adv_row.addWidget(self.advanced_btn)
        layout.addRow(adv_row)
        layout.addRow(self._advanced_area)
        layout.addRow(btn_h)

        # populate when editing
        if item:
            self.name_input.setText(item.get("name", ""))
            if item.get("category") and item.get("category") not in component_categories:
                component_categories.insert(0, item.get("category"))
            self.category_dropdown.clear()
            self.category_dropdown.addItems(component_categories)
            if item.get("category"):
                self.category_dropdown.setCurrentText(item.get("category", ""))
            self.desc_input.setText(item.get("desc", ""))
            self.status_dropdown.setCurrentText(item.get("status", "Active"))
            for k, v in (item.get("custom") or {}).items():
                # don't show internal keys in the dialog UI
                if isinstance(k, str) and k.startswith('_'):
                    continue
                if k not in component_custom_fields:
                    component_custom_fields.insert(0, k)
                self.add_field_to_form(k, v)
            self.custom_field_dropdown.clear()
            self.custom_field_dropdown.addItems(component_custom_fields)
            # if the item was linked to an inventory source earlier, preselect the inventory dropdown
            try:
                inv_src = (item.get('custom') or {}).get('_inventory_source')
                inv_id = None
                inv_qty = None
                if isinstance(inv_src, dict):
                    inv_id = inv_src.get('id')
                    inv_qty = inv_src.get('qty')
                # fallback: maybe the outer item dict contains inventory linkage keys
                if not inv_id:
                    inv_id = item.get('inventory_item_id') or item.get('inventory_id')
                if inv_id and hasattr(self, 'inventory_dropdown'):
                    # find index in dropdown with matching itemData
                    for idx in range(self.inventory_dropdown.count()):
                        if self.inventory_dropdown.itemData(idx) == inv_id:
                            # set index and update qty
                            self.inventory_dropdown.setCurrentIndex(idx)
                            try:
                                if inv_qty is not None:
                                    self.inventory_qty_spin.setValue(int(inv_qty))
                            except Exception:
                                pass
                            break
            except Exception:
                pass

    # category helpers (same as earlier)
    def add_category(self):
        text, ok = QInputDialog.getText(self, "Add Category", "Enter category name:")
        if ok and text.strip():
            if text.strip() not in component_categories:
                component_categories.insert(0, text.strip())
            self.category_dropdown.clear()
            self.category_dropdown.addItems(component_categories)
            self.category_dropdown.setCurrentIndex(0)

    def delete_category(self):
        current = self.category_dropdown.currentText()
        if current in component_categories:
            reply = QMessageBox.question(self, "Delete Category", f'Delete "{current}"?', QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if reply == QMessageBox.Yes:
                component_categories.remove(current)
                self.category_dropdown.clear()
                self.category_dropdown.addItems(component_categories)

    # custom field helpers (same as earlier)
    def create_new_field(self):
        text, ok = QInputDialog.getText(self, "Create Field", "Enter field name:")
        if ok and text.strip():
            if text.strip() not in component_custom_fields:
                component_custom_fields.insert(0, text.strip())
            self.custom_field_dropdown.clear()
            self.custom_field_dropdown.addItems(component_custom_fields)
            self.custom_field_dropdown.setCurrentIndex(0)
            self.add_field_to_form(text.strip())

    def add_existing_field(self):
        field_name = self.custom_field_dropdown.currentText()
        if field_name:
            self.add_field_to_form(field_name)

    def delete_field(self):
        current = self.custom_field_dropdown.currentText()
        if current in component_custom_fields:
            reply = QMessageBox.question(self, "Delete Field", f'Delete "{current}"?', QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if reply == QMessageBox.Yes:
                component_custom_fields.remove(current)
                self.custom_field_dropdown.clear()
                self.custom_field_dropdown.addItems(component_custom_fields)
                for i in reversed(range(self.custom_field_container.count())):
                    layout_item = self.custom_field_container.itemAt(i)
                    if layout_item is not None:
                        try:
                            label_widget = layout_item.itemAt(0).widget()
                            if label_widget and label_widget.text() == current:
                                for j in reversed(range(layout_item.count())):
                                    w = layout_item.itemAt(j).widget()
                                    if w: w.setParent(None)
                                self.custom_field_container.removeItem(layout_item)
                        except Exception:
                            pass

    def add_field_to_form(self, field_name, value=""):
        field_input = QLineEdit()
        field_input.setPlaceholderText(f"Enter {field_name}")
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
        h_layout = QHBoxLayout()
        label = QLabel(field_name)
        h_layout.addWidget(label)
        h_layout.addWidget(field_input)

        del_btn = QPushButton("X")
        del_btn.setFixedSize(25, 25)
        del_btn.setStyleSheet("background-color:red;color:white;font-weight:bold;border-radius:5px;")
        def remove_field():
            for i in reversed(range(h_layout.count())):
                w = h_layout.itemAt(i).widget()
                if w:
                    w.setParent(None)
            try:
                self.custom_field_container.removeItem(h_layout)
            except Exception:
                pass
        del_btn.clicked.connect(remove_field)
        h_layout.addWidget(del_btn)
        self.custom_field_container.addLayout(h_layout)
        if not hasattr(field_input, '_orig_value'):
            field_input._orig_value = value
        self.custom_fields.append((field_name, field_input))

    def get_data(self):
        custom = {}
        for name, widget in self.custom_fields:
            if widget:
                try:
                    custom[name] = _value_from_widget(widget)
                except Exception:
                    custom[name] = (widget.text().strip() if getattr(widget, 'text', None) else "")
        out = {
            "name": self.name_input.text().strip(),
            "category": self.category_dropdown.currentText(),
            "desc": self.desc_input.text().strip(),
            "status": self.status_dropdown.currentText(),
            "custom": custom
        }
        # include inventory selection if present
        try:
            if hasattr(self, 'inventory_dropdown') and self.inventory_dropdown.count() > 0:
                iid = self.inventory_dropdown.currentData()
                if iid:
                    out["inventory_item_id"] = iid
                    out["inventory_used_qty"] = int(self.inventory_qty_spin.value())
        except Exception:
            pass
        return out

    def _on_ok_clicked(self):
        # When creating a new item (not editing), require selecting an in-stock item if that option is available
        try:
            require_instock = True
            try:
                require_instock = bool(getattr(self, 'adv_require_instock', None) and self.adv_require_instock.isChecked())
            except Exception:
                pass
            if require_instock and not self._is_edit and hasattr(self, 'inventory_dropdown') and self.inventory_dropdown.count() > 0:
                if not self.inventory_dropdown.currentData():
                    QMessageBox.warning(self, "Missing Selection", "Please select an in-stock inventory item before creating this item.")
                    return
        except Exception:
            # if validation check fails unexpectedly, allow submit to proceed rather than blocking
            pass
        try:
            self.accept()
        except Exception:
            try:
                super().accept()
            except Exception:
                pass

from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QWidget, QGroupBox, QMessageBox
)

class ItemsDialog(QDialog):
    def __init__(self, node, parent=None, lab_id=None, current_user_id: int = None):
        super().__init__(parent)
        self.db = DBHelper()
        self.node = node or {}
        self.parent_widget = parent
        self.lab_id = lab_id or self.node.get("lab_id") or getattr(parent, "lab", {}).get("id")
        # propagate the optional current_user_id from the parent so nested dialogs can enforce permissions
        self.current_user_id = current_user_id
        self.setWindowTitle(f"Items - {self.node.get('name','')}")
        self.setGeometry(60, 60, 700, 420)
        # Enable window maximize, minimize, and fullscreen options
        self.setWindowFlags(self.windowFlags() | Qt.WindowMinMaxButtonsHint | Qt.WindowFullscreenButtonHint)

        main = QVBoxLayout(self)

        # Scrollable container for cards
        self.container = QWidget()
        self.flow = FlowLayout(self.container)
        self.container.setLayout(self.flow)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.container)
        main.addWidget(scroll)

        # Add button
        btn_h = QHBoxLayout()
        add_btn = QPushButton("+ Add Item")
        add_btn.setFixedSize(120, 34)
        add_btn.clicked.connect(self.add_item)
        btn_h.addStretch()
        btn_h.addWidget(add_btn)
        main.addLayout(btn_h)

        # Close button
        close_h = QHBoxLayout()
        close_h.addStretch()
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        close_h.addWidget(close_btn)
        main.addLayout(close_h)

        self.load_items()

    def _check_permission(self, permission_name: str) -> bool:
        """Centralized permission check for ItemsDialog using optional user id."""
        try:
            return user_service.check_permission_by_id(self.current_user_id, permission_name)
        except Exception:
            return False

    def _clear_flow(self):
        while self.flow.count():
            it = self.flow.takeAt(0)
            w = it.widget()
            if w:
                w.setParent(None)

    def _find_node(self, tree, node_id):
        for n in tree:
            if n.get("id") == node_id:
                return n
            c = self._find_node(n.get("children", []), node_id)
            if c:
                return c
        return None

    def _collect_all_descendants(self, node):
        """Recursively collect this node and all its children into a flat list."""
        result = [node]
        for child in node.get("children", []) or []:
            result.extend(self._collect_all_descendants(child))
        return result

    def load_items(self):
        self._clear_flow()
        items = []
        try:
            if self.lab_id and self.node.get("id") is not None:
                tree = self.db.get_components_tree(self.lab_id)
                found = self._find_node(tree, self.node.get("id"))
                if found:
                    self.node = found
                    items = found.get("children", [])
                else:
                    items = []
            else:
                items = self.node.get("sub_items", []) or self.node.get("sub_details", [])
        except Exception as e:
            print("Load items error:", e)
            items = self.node.get("sub_items", []) or self.node.get("sub_details", [])

        for idx, item in enumerate(items):
            card = self._make_item_card(item, idx)
            self.flow.addWidget(card)

    def _make_item_card(self, item, idx):
        card = QGroupBox()
        card.setMinimumSize(200, 150)
        card.setMaximumSize(260, 240)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        card.setStyleSheet(f"QGroupBox {{background-color: {get_color(idx)}; border-radius:8px; padding:6px;}}")
        v = QVBoxLayout()
        v.setContentsMargins(6, 6, 6, 6)
        v.setSpacing(3)

        for k in ["name", "category", "desc"]:
            val = item.get(k,'')
            lbl = QLabel()
            lbl.setWordWrap(True)
            lbl.setStyleSheet("background: transparent; font-size: 11px;")
            # Elide long text properly
            try:
                fm = QFontMetrics(lbl.font())
                plain_val = str(val)
                elided_val = fm.elidedText(plain_val, Qt.ElideRight, 230)
                lbl.setText(f"<b>{k.title()}:</b> {elided_val}")
            except Exception:
                lbl.setText(f"<b>{k.title()}:</b> {val}")
            v.addWidget(lbl)

        # build display list from custom fields while hiding internal keys like '_inventory_source'
        raw_custom = item.get('custom') or {}
        display_custom = [(k, v) for (k, v) in raw_custom.items() if not (isinstance(k, str) and k.startswith('_'))]
        # if item only has internal _inventory_source but lacks friendly keys, try to fetch inventory name & category for display
        if ('Model/Entity' not in raw_custom) and raw_custom.get('_inventory_source'):
            try:
                inv_info = raw_custom.get('_inventory_source')
                iid = None
                if isinstance(inv_info, dict):
                    iid = inv_info.get('id')
                if iid:
                    from db_session import get_session
                    from models import InventoryItem
                    with get_session() as s:
                        inv = s.query(InventoryItem).get(iid)
                        if inv:
                            display_custom.append(('Model/Entity', inv.name or ''))
                            # prefer inventory category for display if item has no category
                            try:
                                if not item.get('category') and inv.category:
                                    item['category'] = inv.category
                                    if inv.category not in component_categories:
                                        component_categories.insert(0, inv.category)
                            except Exception:
                                pass
            except Exception:
                pass

        for k, val in display_custom:
            lbl = QLabel()
            lbl.setWordWrap(True)
            lbl.setStyleSheet("background: transparent; font-size: 10px;")
            # Elide custom field values
            try:
                fm = QFontMetrics(lbl.font())
                plain_val = str(val)
                elided_val = fm.elidedText(plain_val, Qt.ElideRight, 220)
                lbl.setText(f"<b>{k}:</b> {elided_val}")
            except Exception:
                lbl.setText(f"<b>{k}:</b> {val}")
            v.addWidget(lbl)

        # Status
        status_h = QHBoxLayout()
        status_h.setContentsMargins(0, 0, 0, 0)
        status_h.setSpacing(2)
        status_h.addWidget(QLabel("<b>Status:</b>"))
        status_lbl = QLabel(item.get("status", "Active"))
        status_lbl.setStyleSheet("background: transparent; font-size: 10px;")
        status_h.addWidget(status_lbl)
        status_h.addStretch()
        v.addLayout(status_h)

        # Action buttons
        h = QHBoxLayout()
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(2)
        open_btn = QPushButton("Items")
        edit_btn = QPushButton("Edit")
        del_btn = QPushButton("Delete")
        open_btn.setFixedSize(50, 20)
        edit_btn.setFixedSize(45, 20)
        del_btn.setFixedSize(45, 20)
        open_btn.setStyleSheet("font-size: 10px; padding: 2px;")
        edit_btn.setStyleSheet("font-size: 10px; padding: 2px;")
        del_btn.setStyleSheet("font-size: 10px; padding: 2px;")

        open_btn.clicked.connect(lambda _, it=item: self.open_sub_items(it))
        edit_btn.clicked.connect(lambda _, it=item: self.edit_item(it))
        del_btn.clicked.connect(lambda _, it=item: self.delete_item(it))

        h.addWidget(open_btn)
        h.addWidget(edit_btn)
        h.addWidget(del_btn)
        v.addLayout(h)

        card.setLayout(v)
        card.mouseDoubleClickEvent = lambda ev, s=item: self.edit_item(s)

        # apply hover effect & shadow for item cards (recursive)
        try:
            shadow = QGraphicsDropShadowEffect(card)
            shadow.setBlurRadius(6)
            shadow.setOffset(0, 1)
            shadow.setColor(QColor(0, 0, 0, 30))
            card.setGraphicsEffect(shadow)
            base_style = card.styleSheet()
            hover_style = base_style + "QGroupBox { transform: translateY(-4px); background-color: rgba(3,105,161,0.06); }"
            card.setCursor(Qt.PointingHandCursor)
            filt = CardHoverFilter(shadow, base_style, hover_style, parent=self)
            card.installEventFilter(filt)
            self._hover_filters.append(filt)
        except Exception:
            pass

        return card

    def add_item(self):
        # Permission: require add permission for sub-items (either lab_details.add_item or components.create)
        if not (self._check_permission("lab_details.add_item") or self._check_permission("components.create")):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to add items.")
            return
        # Check if inventory is empty before allowing item creation
        try:
            from db_session import get_session
            from models import InventoryItem
            with get_session() as s:
                inv_count = s.query(InventoryItem).filter(InventoryItem.quantity > 0).count()
                if inv_count == 0:
                    QMessageBox.warning(self, "Out of products", "No inventory items available. Cannot add new items.")
                    return
        except Exception:
            # If DB check fails, continue anyway (non-critical)
            pass
        
        dlg = AddItemDialog(self.node, parent=self)
        if dlg.exec_() == QDialog.Accepted:
            data = dlg.get_data()
            if not data.get("name"):
                return
            # If an inventory item was selected, decrement its quantity in DB
            try:
                iid = data.get("inventory_item_id")
                used = int(data.get("inventory_used_qty", 0) or 0)
                if iid and used > 0:
                    try:
                        from db_session import get_session
                        from models import InventoryItem
                        with get_session() as s:
                            inv = s.query(InventoryItem).get(iid)
                            if inv:
                                curr = int(getattr(inv, 'quantity', 0) or 0)
                                if curr >= used:
                                    inv.quantity = curr - used
                                    if inv.quantity <= 0:
                                        inv.status = 'Out of stock'
                                    s.commit()
                    except Exception as _e:
                        print('Inventory update error:', _e)
            except Exception:
                pass
            try:
                # attach inventory linkage into custom before saving so delete can restore later
                custom = data.get("custom", {}) or {}
                iid = data.get("inventory_item_id")
                used = int(data.get("inventory_used_qty", 0) or 0)
                if iid and used > 0:
                    custom['_inventory_source'] = {'id': iid, 'qty': used}
                    try:
                        custom['Quantity'] = int(used)
                    except Exception:
                        custom['Quantity'] = str(used)
                    # ensure friendly model/entity present and make inventory category part of picklist / saved category
                    try:
                        from db_session import get_session
                        from models import InventoryItem
                        with get_session() as s:
                            inv = s.query(InventoryItem).get(iid)
                            if inv:
                                try:
                                    custom.setdefault('Model/Entity', inv.name or '')
                                except Exception:
                                    pass
                                try:
                                    # add inventory category into global picklist and prefer it for saved item
                                    if inv.category:
                                        if inv.category not in component_categories:
                                            component_categories.insert(0, inv.category)
                                        # ensure saved category reflects inventory category
                                        data['category'] = inv.category
                                except Exception:
                                    pass
                    except Exception:
                        pass
                if self.lab_id and self.node.get("id") is not None:
                    new_child_id = self.db.add_component(self.lab_id, self.node.get("id"), {
                        "name": data["name"],
                        "category": data.get("category", ""),
                        "desc": data.get("desc", ""),
                        "custom": custom,
                        "status": data.get("status", "Active")
                    })
                    tree = self.db.get_components_tree(self.lab_id)
                    found = self._find_node(tree, self.node.get("id"))
                    if found:
                        self.node = found
                    try:
                        # log add_item for persistence-backed child
                        activity_logger.record_activity(self.current_user_id if hasattr(self, 'current_user_id') else None, "add_item", "Components", target_id=new_child_id, new_data={"name": data.get('name'), "parent_id": self.node.get('id')})
                    except Exception:
                        pass
                else:
                    # in-memory node append — include inventory linkage in custom
                    self.node.setdefault("sub_items", []).append({
                        "name": data["name"],
                        "category": data.get("category", ""),
                        "desc": data.get("desc", ""),
                        "custom": custom,
                        "status": data.get("status", "Active"),
                        "sub_items": []
                    })
            except Exception as e:
                QMessageBox.warning(self, "Save Failed", str(e))
                return
            self.load_items()

    def edit_item(self, item):
        # Permission: require edit permission for sub-items
        if not (self._check_permission("lab_details.edit_item") or self._check_permission("components.update")):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to edit items.")
            return
        dlg = AddItemDialog(self.node, item=item, parent=self)
        if dlg.exec_() == QDialog.Accepted:
            data = dlg.get_data()
            if not data.get("name"):
                return
            try:
                if item.get("id"):
                    node = None
                    try:
                        if self.lab_id:
                            tree = self.db.get_components_tree(self.lab_id)
                            node = self._find_node(tree, item.get("id"))
                    except Exception:
                        node = None
                    # ensure inventory linkage and friendly labels are preserved/added when editing
                    custom = data.get("custom", {}) or {}
                    iid = data.get("inventory_item_id")
                    used = int(data.get("inventory_used_qty", 0) or 0)
                    if iid and used > 0:
                        custom['_inventory_source'] = {'id': iid, 'qty': used}
                        try:
                            custom['Quantity'] = int(used)
                        except Exception:
                            custom['Quantity'] = str(used)
                        try:
                            from db_session import get_session
                            from models import InventoryItem
                            with get_session() as s:
                                inv = s.query(InventoryItem).get(iid)
                                if inv:
                                    try:
                                        custom.setdefault('Model/Entity', inv.name or '')
                                    except Exception:
                                        pass
                                    try:
                                        # ensure inventory category becomes the saved category (not a custom field)
                                        if inv.category:
                                            if inv.category not in component_categories:
                                                component_categories.insert(0, inv.category)
                                            # ensure the data's category reflects inventory category
                                            data['category'] = inv.category
                                    except Exception:
                                        pass
                        except Exception:
                            pass
                    updated = {
                        "name": data.get("name", ""),
                        "category": data.get("category", ""),
                        "desc": data.get("desc", ""),
                        "custom": custom,
                        "status": data.get("status", "Active")
                    }
                    # Before persisting update: adjust inventory counts to reflect edits
                    try:
                        # find original custom source for this item (DB node if available)
                        orig_src = None
                        if item.get('id') and self.lab_id:
                            try:
                                tree = self.db.get_components_tree(self.lab_id)
                                node = self._find_node(tree, item.get('id')) if tree else None
                            except Exception:
                                node = None
                            if node:
                                orig_src = (node.get('custom') or {}).get('_inventory_source')
                        else:
                            orig_src = (item.get('custom') or {}).get('_inventory_source')

                        new_src = custom.get('_inventory_source') if isinstance(custom.get('_inventory_source'), dict) else None
                        if orig_src or new_src:
                            from db_session import get_session
                            from models import InventoryItem
                            with get_session() as s:
                                # restore original inventory if switching to a different item
                                if isinstance(orig_src, dict) and orig_src.get('id'):
                                    try:
                                        o_iid = orig_src.get('id')
                                        o_qty = int(orig_src.get('qty') or 0)
                                        if new_src is None or (isinstance(new_src, dict) and new_src.get('id') != o_iid):
                                            old_inv = s.query(InventoryItem).get(o_iid)
                                            if old_inv and o_qty > 0:
                                                curr = int(getattr(old_inv, 'quantity', 0) or 0)
                                                old_inv.quantity = curr + o_qty
                                                if old_inv.quantity > 0:
                                                    old_inv.status = 'In-stock'
                                    except Exception:
                                        pass
                                # decrement new source appropriately
                                if isinstance(new_src, dict) and new_src.get('id'):
                                    try:
                                        n_iid = new_src.get('id')
                                        n_qty = int(new_src.get('qty') or 0)
                                        new_inv = s.query(InventoryItem).get(n_iid)
                                        if new_inv and n_qty > 0:
                                            curr = int(getattr(new_inv, 'quantity', 0) or 0)
                                            if isinstance(orig_src, dict) and orig_src.get('id') == n_iid:
                                                o_qty = int(orig_src.get('qty') or 0)
                                                diff = n_qty - o_qty
                                                if diff > 0:
                                                    take = min(curr, diff)
                                                    new_inv.quantity = curr - take
                                                    if new_inv.quantity <= 0:
                                                        new_inv.status = 'Out of stock'
                                                elif diff < 0:
                                                    new_inv.quantity = curr + (-diff)
                                                    if new_inv.quantity > 0:
                                                        new_inv.status = 'In-stock'
                                            else:
                                                take = min(curr, n_qty)
                                                new_inv.quantity = curr - take
                                                if new_inv.quantity <= 0:
                                                    new_inv.status = 'Out of stock'
                                    except Exception:
                                        pass
                                try:
                                    s.commit()
                                except Exception:
                                    pass
                    except Exception:
                        pass

                    if node:
                        merged = dict(node)
                        merged.update(updated)
                        self.db.update_component(item["id"], merged)
                        try:
                            activity_logger.record_activity(self.current_user_id if hasattr(self, 'current_user_id') else None, "update_item", "Components", target_id=item.get('id'), new_data=updated)
                        except Exception:
                            pass
                    else:
                        self.db.update_component(item["id"], updated)
                else:
                    item.update({
                        "name": data.get("name", ""),
                        "category": data.get("category", ""),
                        "desc": data.get("desc", ""),
                        "custom": data.get("custom", {}),
                        "status": data.get("status", "Active")
                    })
            except Exception as e:
                QMessageBox.warning(self, "Update Failed", str(e))
                return
            self.load_items()

    def open_sub_items(self, item):
        node = item
        try:
            if self.lab_id and item.get("id"):
                tree = self.db.get_components_tree(self.lab_id)
                found = self._find_node(tree, item.get("id"))
                if found:
                    node = found
        except Exception:
            pass
        # Permission: require view permission for sub-items before opening nested dialog
        if not (self._check_permission("lab_details.view") or self._check_permission("components.view")):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to view sub-items.")
            return

        dlg = ItemsDialog(node, parent=self, lab_id=self.lab_id, current_user_id=self.current_user_id)
        dlg.exec_()
        self.load_items()

    def delete_item(self, item):
        # Permission: require delete permission for sub-items
        if not (self._check_permission("lab_details.delete_item") or self._check_permission("components.delete")):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to delete items.")
            return
        reply = QMessageBox.question(self, "Delete", "Delete this item and all its children?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply == QMessageBox.Yes:
            try:
                if item.get("id"):
                    # Collect all descendants for logging
                    nodes_to_log = []
                    if self.lab_id:
                        try:
                            tree = self.db.get_components_tree(self.lab_id)
                            found = self._find_node(tree, item.get("id"))
                            if found:
                                nodes_to_log = self._collect_all_descendants(found)
                        except Exception:
                            nodes_to_log = [item]
                    else:
                        nodes_to_log = [item]
                    
                    self.db.delete_component(item["id"])
                    # Log each node deletion with its name only
                    try:
                        for node in nodes_to_log:
                            activity_logger.record_activity(self.current_user_id if hasattr(self, 'current_user_id') else None, "delete", "Components", target_id=node.get('id'), old_data=node.get('name'))
                    except Exception:
                        pass
                else:
                    if "sub_items" in self.node and item in self.node["sub_items"]:
                        self.node["sub_items"].remove(item)
                    elif "sub_details" in self.node and item in self.node["sub_details"]:
                        self.node["sub_details"].remove(item)
            except Exception as e:
                QMessageBox.critical(self, "Delete Failed", str(e))
                return
            self.load_items()
            if hasattr(self.parent_widget, "load_components"):
                try:
                    self.parent_widget.load_components()
                except Exception:
                    pass


