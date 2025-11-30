import sys
import csv
import json
from pathlib import Path
from datetime import datetime

from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4

import pandas as pd  # for Excel export

from PyQt5.QtCore import Qt, QDate
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QApplication, QWidget, QLabel, QComboBox, QLineEdit, QTextEdit,
    QSpinBox, QDoubleSpinBox, QDateEdit, QPushButton,
    QFileDialog, QTableWidget, QTableWidgetItem, QHBoxLayout,
    QVBoxLayout, QHeaderView, QMessageBox, QGroupBox, QFormLayout,
    QInputDialog, QGridLayout, QSizePolicy, QScrollArea
)

import activity_logger
import user_service
from db_session import get_session


class CreateRequestApp(QWidget):
    def __init__(self, session=None, lab_id=None, current_user_id=None):
        super().__init__()
        self.setWindowTitle("Create Request - Magnetix")
        self.setMinimumSize(1000, 700)
        # in-memory cache of records shown in the table
        # when a SQLAlchemy session is available we persist into DB
        self.requests = []
        # optional SQLAlchemy session factory / context manager
        # if None, we'll use get_session() from db_session
        self._external_session = session
        # optional lab_id (to attach requests to a specific lab)
        self.lab_id = lab_id
        # optional actor id for activity logging
        self.current_user_id = current_user_id

        # DB models lazily imported so the module can still be used in a non-DB context
        try:
            from models import InventoryRequest  # type: ignore
            self.InventoryRequest = InventoryRequest
        except Exception:
            self.InventoryRequest = None
        try:
            from db_session import get_session  # type: ignore
            self.get_session = get_session
        except Exception:
            self.get_session = None

        # item types list (base)
        self.base_items = [
            "Processor", "Motherboard", "RAM", "Storage (HDD/SSD)", "Graphics Card",
            "Power Supply", "Case", "Monitor", "Keyboard", "Mouse", "Cooling",
            "Network Card"
        ]

        self.setup_ui()
        self.apply_styles()
        self.on_item_change(self.item_type_combo.currentText())
        self.refresh_table()  # show any initial data

    def setup_ui(self):
        root = QVBoxLayout()
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(12)

        # Header
        hdr = QLabel("Create Request")
        hdr.setFont(QFont("Segoe UI", 16, QFont.Bold))
        hdr.setAlignment(Qt.AlignCenter)
        hdr.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        root.addWidget(hdr)

        # Top area: Search + Filters (responsive with wrapping)
        top_card = QGroupBox()
        top_layout = QVBoxLayout()
        top_layout.setContentsMargins(8, 8, 8, 8)
        top_layout.setSpacing(8)
        top_card.setLayout(top_layout)

        # Row 1: Search
        search_row = QHBoxLayout()
        search_row.setSpacing(6)
        search_label = QLabel("Search:")
        search_label.setMinimumWidth(60)
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search by model or type...")
        self.search_input.textChanged.connect(self.apply_filters)
        search_row.addWidget(search_label)
        search_row.addWidget(self.search_input, 1)
        top_layout.addLayout(search_row)

        # Row 2: Filter Type + Date Range
        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        
        filter_label = QLabel("Type:")
        filter_label.setMinimumWidth(60)
        self.filter_type = QComboBox()
        self.filter_type.addItem("All")
        self.filter_type.addItems(self.base_items)
        self.filter_type.currentTextChanged.connect(self.apply_filters)
        filter_row.addWidget(filter_label)
        filter_row.addWidget(self.filter_type, 1)
        
        from_label = QLabel("From:")
        self.filter_from = QDateEdit(QDate.currentDate().addMonths(-1))
        self.filter_from.setCalendarPopup(True)
        self.filter_from.dateChanged.connect(self.apply_filters)
        filter_row.addWidget(from_label)
        filter_row.addWidget(self.filter_from, 1)
        
        to_label = QLabel("To:")
        self.filter_to = QDateEdit(QDate.currentDate())
        self.filter_to.setCalendarPopup(True)
        self.filter_to.dateChanged.connect(self.apply_filters)
        filter_row.addWidget(to_label)
        filter_row.addWidget(self.filter_to, 1)
        
        self.clear_filters_btn = QPushButton("Clear")
        self.clear_filters_btn.setMaximumWidth(80)
        self.clear_filters_btn.setFixedHeight(26)
        self.clear_filters_btn.clicked.connect(self.clear_filters)
        filter_row.addWidget(self.clear_filters_btn)
        
        top_layout.addLayout(filter_row)
        
        top_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        root.addWidget(top_card)

        # Middle area: Form & Create Request (with scroll area)
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_widget = QWidget()
        scroll_layout = QVBoxLayout()
        scroll_layout.setContentsMargins(0, 0, 0, 0)
        scroll_layout.setSpacing(0)

        form_card = QGroupBox("Create Request")
        form_layout = QGridLayout()
        form_layout.setContentsMargins(8, 8, 8, 8)
        form_layout.setSpacing(6)
        form_card.setLayout(form_layout)

        # Item type dropdown + Add Custom
        self.item_type_combo = QComboBox()
        self.item_type_combo.addItems(self.base_items)
        self.item_type_combo.currentTextChanged.connect(self.on_item_change)
        self.item_type_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self.add_custom_btn = QPushButton("Add Custom Type")
        self.add_custom_btn.clicked.connect(self.add_custom_type)

        form_layout.addWidget(QLabel("Item Type:"), 0, 0)
        form_layout.addWidget(self.item_type_combo, 0, 1)
        form_layout.addWidget(self.add_custom_btn, 0, 2)

        # Model
        self.model_input = QLineEdit()
        self.model_input.setPlaceholderText("Model / Part name (e.g., Intel i5-12400)")
        self.model_input.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        form_layout.addWidget(QLabel("Model Name:"), 1, 0)
        form_layout.addWidget(self.model_input, 1, 1, 1, 2)

        # Quantity
        self.qty_spin = QSpinBox()
        self.qty_spin.setMinimum(1)
        self.qty_spin.setMaximum(10000)
        self.qty_spin.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.qty_spin.valueChanged.connect(self.update_total)
        form_layout.addWidget(QLabel("Quantity:"), 2, 0)
        form_layout.addWidget(self.qty_spin, 2, 1)

        # Unit price
        self.unit_price = QDoubleSpinBox()
        self.unit_price.setDecimals(2)
        self.unit_price.setMaximum(10_000_000.0)
        self.unit_price.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.unit_price.valueChanged.connect(self.update_total)
        form_layout.addWidget(QLabel("Unit Price (৳):"), 2, 2)
        form_layout.addWidget(self.unit_price, 2, 3)

        # Total
        self.total_label = QLabel("৳ 0.00")
        self.total_label.setFont(QFont("Segoe UI", 9, QFont.Bold))
        form_layout.addWidget(QLabel("Total:"), 3, 0)
        form_layout.addWidget(self.total_label, 3, 1)

        # Request Date (formerly Purchase Date)
        self.purchase_date = QDateEdit(QDate.currentDate())
        self.purchase_date.setCalendarPopup(True)
        self.purchase_date.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        form_layout.addWidget(QLabel("Request Date:"), 3, 2)
        form_layout.addWidget(self.purchase_date, 3, 3)
        
        # Set column stretch for form layout
        form_layout.setColumnStretch(1, 1)
        form_layout.setColumnStretch(3, 1)

        # Centered buttons: Create Request & Clear (middle)
        btn_box = QHBoxLayout()
        btn_box.setSpacing(16)
        btn_box.setAlignment(Qt.AlignCenter)
        self.create_request_btn = QPushButton("Create Request")
        self.create_request_btn.clicked.connect(self.create_request)
        self.clear_form_btn = QPushButton("Clear Form")
        self.clear_form_btn.clicked.connect(self.clear_form)
        btn_box.addWidget(self.create_request_btn)
        btn_box.addWidget(self.clear_form_btn)
        form_layout.addLayout(btn_box, 5, 0, 1, 4)

        scroll_layout.addWidget(form_card)
        scroll_layout.addStretch()
        scroll_widget.setLayout(scroll_layout)
        scroll_area.setWidget(scroll_widget)
        scroll_area.setMaximumHeight(250)

        root.addWidget(scroll_area)

        # Bottom: Table + Actions
        table_card = QGroupBox("Requests")
        table_layout = QVBoxLayout()
        table_layout.setContentsMargins(8, 8, 8, 8)
        table_layout.setSpacing(6)
        table_card.setLayout(table_layout)

        # Refresh button (top right of table)
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.setToolTip("Reload requests and refresh view")
        # keep refresh compact so the table can take remaining space
        self.refresh_btn.setFixedHeight(22)
        self.refresh_btn.clicked.connect(self.refresh_table)
        refresh_row = QHBoxLayout()
        refresh_row.addStretch()
        refresh_row.addWidget(self.refresh_btn)
        table_layout.addLayout(refresh_row)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels([
            "Item Type", "Model Name", "Quantity", "Unit Price (৳)",
            "Total (৳)", "Request Date", "Invoice"
        ])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setEditTriggers(self.table.NoEditTriggers)
        self.table.setSelectionBehavior(self.table.SelectRows)
        self.table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        table_layout.addWidget(self.table)

        # action buttons row
        action_row = QHBoxLayout()
        action_row.setSpacing(8)
        self.accept_btn = QPushButton("Accept")
        self.accept_btn.clicked.connect(self.accept_selected)
        self.reject_btn = QPushButton("Reject")
        self.reject_btn.clicked.connect(self.reject_selected)
        self.export_csv_btn = QPushButton("Export CSV")
        self.export_csv_btn.clicked.connect(self.export_csv)
        self.export_excel_btn = QPushButton("Export Excel")
        self.export_excel_btn.clicked.connect(self.export_excel)
        self.export_pdf_btn = QPushButton("Export PDF")
        self.export_pdf_btn.clicked.connect(self.export_pdf)

        action_row.addWidget(self.accept_btn)
        action_row.addWidget(self.reject_btn)
        action_row.addWidget(self.export_csv_btn)
        action_row.addWidget(self.export_excel_btn)
        action_row.addWidget(self.export_pdf_btn)
        action_row.addStretch()
        table_layout.addLayout(action_row)

        root.addWidget(table_card, 1)

        self.setLayout(root)

    # ---------- Logic ----------
    def add_custom_type(self):
        # permission guard for adding a custom type
        if not (
            self._check_permission("create_request.add_custom_type")
            or self._check_permission("inventory.add_custom_type")
        ):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to add custom item types.")
            return

        txt, ok = QInputDialog.getText(self, "Add Custom Item Type", "Enter new item type:")
        if ok and txt.strip():
            new = txt.strip()
            # avoid duplicates
            existing = [self.item_type_combo.itemText(i) for i in range(self.item_type_combo.count())]
            if new in existing:
                QMessageBox.information(self, "Exists", f"'{new}' already exists.")
                self.item_type_combo.setCurrentText(new)
                return
            self.item_type_combo.addItem(new)
            # also add to filter list (keep 'All' at index 0)
            self.filter_type.addItem(new)
            self.item_type_combo.setCurrentText(new)

    # invoice upload removed — requests no longer accept invoice files

    def on_item_change(self, text):
        presets = {
            "Processor": ("Intel Core i5-12400", 1, 18000.00),
            "RAM": ("8GB DDR4", 1, 3500.00),
            "Storage (HDD/SSD)": ("256GB SSD", 1, 4200.00),
            "Graphics Card": ("GTX 1650", 1, 15000.00),
            "Monitor": ("22 inch LED", 1, 12000.00)
        }
        if text in presets:
            model, qty, price = presets[text]
            self.model_input.setText(model)
            self.qty_spin.setValue(qty)
            self.unit_price.setValue(price)
        else:
            # don't overwrite user-typed model
            if not self.model_input.text():
                self.model_input.setPlaceholderText("Model / Part name (e.g., Generic Model)")
        self.update_total()

    def update_total(self):
        total = self.qty_spin.value() * self.unit_price.value()
        self.total_label.setText(f"৳ {total:,.2f}")

    def _check_permission(self, permission_name: str) -> bool:
        """Check if current user has the required permission."""
        try:
            return user_service.check_permission_by_id(self.current_user_id, permission_name)
        except Exception:
            return False

    def create_request(self):
        # Check permission to create requests
        # allow new create_request module or legacy permission keys (backwards compatibility)
        if not (
            self._check_permission("create_request.create_request")
            or self._check_permission("inventory.create_request")
            or self._check_permission("inventory.create")
            or self._check_permission("inventory.add_to_inventory")
        ):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to create requests.")
            return

        item_type = self.item_type_combo.currentText()
        model = self.model_input.text().strip()
        if not model:
            QMessageBox.warning(self, "Missing Model", "Please enter a model name.")
            return
        qty = self.qty_spin.value()
        unit = round(self.unit_price.value(), 2)
        total = round(qty * unit, 2)
        date_str = self.purchase_date.date().toString("yyyy-MM-dd")

        rec = {
            "item_type": item_type,
            "model": model,
            "quantity": qty,
            "unit_price": unit,
            "total": total,
            "purchase_date": date_str,
            "status": "pending"
        }
        # persist to DB if available
        saved = False
        if (self._external_session or self.get_session) and self.InventoryRequest:
            try:
                # either we were given a live session object or we use context manager
                if self._external_session:
                    s = self._external_session
                    req = self.InventoryRequest(
                        lab_id=self.lab_id,
                        requested_by=self.current_user_id,
                        name=model,
                        category=item_type,
                        quantity=qty,
                        unit_price=str(unit),
                        total_price=str(total),
                        purchase_date=date_str,
                        status="pending"
                    )
                    s.add(req)
                    s.commit()
                else:
                    with self.get_session() as s:
                        req = self.InventoryRequest(
                            lab_id=self.lab_id,
                            requested_by=self.current_user_id,
                            name=model,
                            category=item_type,
                            quantity=qty,
                            unit_price=str(unit),
                            total_price=str(total),
                            purchase_date=date_str,
                            status="pending"
                        )
                        s.add(req)
                        s.commit()
                saved = True
            except Exception as e:
                # fallback to in-memory if DB save fails
                saved = False
        if not saved:
            self.requests.append(rec)
        # log add action if we have a saved DB object or recorded a new in-memory item
        try:
            from activity_logger import record_activity
            target = getattr(req, 'id', None) if 'req' in locals() else None
            record_activity(self.current_user_id, "create_request", "CreateRequest", target_id=target, new_data={"name": model, "quantity": qty})
        except Exception:
            pass

        self.refresh_table()
        QMessageBox.information(self, "Request Created", f"Request for {item_type} - {model} created successfully.")
        self.clear_form(keep_defaults=True)

    def clear_form(self, keep_defaults=False):
        if not keep_defaults:
            self.item_type_combo.setCurrentIndex(0)
            self.model_input.clear()
            self.qty_spin.setValue(1)
            self.unit_price.setValue(0.0)
            self.purchase_date.setDate(QDate.currentDate())
        else:
            # keep item type; clear invoice & model if empty
            if not self.model_input.text():
                self.model_input.clear()
        self.update_total()

    def accept_selected(self):
        # Check permission to accept requests
        # accept either specific or broader management permissions
        if not (
            self._check_permission("create_request.accept_request")
            or self._check_permission("create_request.manage_requests")
            or self._check_permission("inventory.accept_request")
            or self._check_permission("inventory.manage_requests")
            or self._check_permission("inventory.delete")
        ):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to accept requests.")
            return

        sel = self.table.selectionModel().selectedRows()
        if not sel:
            QMessageBox.information(self, "No selection", "Please select row(s) to accept.")
            return
        rows = sorted([s.row() for s in sel], reverse=True)
        for r in rows:
            item_type = self.table.item(r, 0).text()
            model = self.table.item(r, 1).text()
            date = self.table.item(r, 5).text()
            # try update in DB first if we can identify a matching request
            updated = False
            if (self._external_session or self.get_session) and self.InventoryRequest:
                try:
                    if self._external_session:
                        s = self._external_session
                        q = s.query(self.InventoryRequest).filter(
                            self.InventoryRequest.name == model,
                            self.InventoryRequest.category == item_type,
                        )
                        candidates = q.all()
                        for c in candidates:
                            pd = None
                            try:
                                pd = c.purchase_date
                            except Exception:
                                pd = None
                            if pd == date:
                                c.status = "accepted"
                                s.commit()
                                try:
                                    from activity_logger import record_activity
                                    record_activity(self.current_user_id, "accept_request", "CreateRequest", target_id=getattr(c, 'id', None), old_data=getattr(c, 'name', None))
                                except Exception:
                                    pass
                                # try to create an InventoryItem from this accepted request
                                try:
                                    from models import InventoryItem
                                except Exception:
                                    InventoryItem = None
                                if InventoryItem is not None:
                                    try:
                                        qty_val = int(getattr(c, 'quantity', 0) or 0)
                                    except Exception:
                                        qty_val = 0
                                    try:
                                        unit_raw = getattr(c, 'unit_price', 0)
                                        unit_val = float(unit_raw) if unit_raw is not None else 0.0
                                    except Exception:
                                        unit_val = 0.0
                                    total_val = round(qty_val * unit_val, 2)
                                    accept_date = datetime.now().strftime("%Y-%m-%d")
                                    try:
                                        # try to find existing inventory row to merge quantities
                                        existing = s.query(InventoryItem).filter(
                                            InventoryItem.lab_id == self.lab_id,
                                            InventoryItem.name == model,
                                            InventoryItem.category == item_type,
                                        ).first()
                                        if existing:
                                            try:
                                                prev = int(getattr(existing, 'quantity', 0) or 0)
                                            except Exception:
                                                prev = 0
                                            existing.quantity = prev + qty_val
                                            try:
                                                cd = getattr(existing, 'custom_data', {}) or {}
                                                cd_total = float(cd.get('total', 0) or 0) + total_val
                                                cd['total'] = round(cd_total, 2)
                                                cd['unit_price'] = unit_val
                                                cd['purchase_date'] = accept_date
                                                existing.custom_data = cd
                                            except Exception:
                                                pass
                                            s.add(existing)
                                            s.commit()
                                        else:
                                            item = InventoryItem(
                                                lab_id=self.lab_id,
                                                name=model,
                                                category=item_type,
                                                quantity=qty_val,
                                                desc=f"Accepted request on {accept_date}",
                                                custom_data={
                                                    "unit_price": unit_val,
                                                    "total": total_val,
                                                    "purchase_date": accept_date,
                                                },
                                            )
                                            s.add(item)
                                            s.commit()
                                            # Log the new inventory item creation
                                            try:
                                                from activity_logger import record_activity
                                                record_activity(self.current_user_id, "add_inventory_item", "Inventory", target_id=getattr(item, 'id', None), new_data={"name": model, "quantity": qty_val, "category": item_type, "from_request": True})
                                            except Exception:
                                                pass
                                        if existing:
                                            # existing item was merged, log the update
                                            try:
                                                from activity_logger import record_activity
                                                record_activity(self.current_user_id, "update_inventory_item", "Inventory", target_id=getattr(existing, 'id', None), new_data={"name": model, "quantity_added": qty_val, "new_quantity": existing.quantity})
                                            except Exception:
                                                pass
                                        # remove the request row from DB now that it's been accepted/merged
                                        try:
                                            s.delete(c)
                                            s.commit()
                                        except Exception:
                                            # if delete fails, at least keep the status as accepted
                                            try:
                                                c.status = 'accepted'
                                                s.add(c)
                                                s.commit()
                                            except Exception:
                                                pass
                                    except Exception:
                                        pass
                                updated = True
                                break
                    else:
                        with self.get_session() as s:
                            q = s.query(self.InventoryRequest).filter(
                                self.InventoryRequest.name == model,
                                self.InventoryRequest.category == item_type,
                            )
                            candidates = q.all()
                            for c in candidates:
                                pd = None
                                try:
                                    pd = c.purchase_date
                                except Exception:
                                    pd = None
                                if pd == date:
                                    c.status = "accepted"
                                    s.commit()
                                    # try to create an InventoryItem from this accepted request
                                    try:
                                        from models import InventoryItem
                                    except Exception:
                                        InventoryItem = None
                                    try:
                                        # log the accept action
                                        from activity_logger import record_activity
                                        record_activity(self.current_user_id, "accept_request", "CreateRequest", target_id=getattr(c, 'id', None), old_data=getattr(c, 'name', None))
                                    except Exception:
                                        pass
                                    if InventoryItem is not None:
                                        try:
                                            qty_val = int(getattr(c, 'quantity', 0) or 0)
                                        except Exception:
                                            qty_val = 0
                                        try:
                                            unit_raw = getattr(c, 'unit_price', 0)
                                            unit_val = float(unit_raw) if unit_raw is not None else 0.0
                                        except Exception:
                                            unit_val = 0.0
                                        total_val = round(qty_val * unit_val, 2)
                                        accept_date = datetime.now().strftime("%Y-%m-%d")
                                        try:
                                            # try to find existing inventory row to merge quantities
                                            existing = s.query(InventoryItem).filter(
                                                InventoryItem.lab_id == self.lab_id,
                                                InventoryItem.name == model,
                                                InventoryItem.category == item_type,
                                            ).first()
                                            if existing:
                                                try:
                                                    prev = int(getattr(existing, 'quantity', 0) or 0)
                                                except Exception:
                                                    prev = 0
                                                existing.quantity = prev + qty_val
                                                try:
                                                    cd = getattr(existing, 'custom_data', {}) or {}
                                                    cd_total = float(cd.get('total', 0) or 0) + total_val
                                                    cd['total'] = round(cd_total, 2)
                                                    cd['unit_price'] = unit_val
                                                    cd['purchase_date'] = accept_date
                                                    existing.custom_data = cd
                                                except Exception:
                                                    pass
                                                s.add(existing)
                                                s.commit()
                                            else:
                                                item = InventoryItem(
                                                    lab_id=self.lab_id,
                                                    name=model,
                                                    category=item_type,
                                                    quantity=qty_val,
                                                    desc=f"Accepted request on {accept_date}",
                                                    custom_data={
                                                        "unit_price": unit_val,
                                                        "total": total_val,
                                                        "purchase_date": accept_date,
                                                    },
                                                )
                                                s.add(item)
                                                s.commit()
                                            # remove the request row from DB now that it's been accepted/merged
                                            try:
                                                s.delete(c)
                                                s.commit()
                                            except Exception:
                                                try:
                                                    c.status = 'accepted'
                                                    s.add(c)
                                                    s.commit()
                                                except Exception:
                                                    pass
                                        except Exception:
                                            pass
                                    updated = True
                                    break
                except Exception:
                    updated = False
            if not updated:
                # update first matching in in-memory requests
                for i, rec in enumerate(self.requests):
                    if rec["item_type"] == item_type and rec["model"] == model and rec["purchase_date"] == date:
                        # mark locally accepted and try to persist/merge into DB inventory
                        self.requests[i]["status"] = "accepted"
                        try:
                            from models import InventoryItem
                        except Exception:
                            InventoryItem = None
                        try:
                            qty_val = int(self.requests[i].get("quantity", 0) or 0)
                        except Exception:
                            qty_val = 0
                        try:
                            unit_val = float(self.requests[i].get("unit_price", 0) or 0.0)
                        except Exception:
                            unit_val = 0.0
                        total_val = round(qty_val * unit_val, 2)
                        accept_date = datetime.now().strftime("%Y-%m-%d")
                        persisted = False
                        if InventoryItem is not None and (self._external_session or self.get_session):
                            try:
                                if self._external_session:
                                    s = self._external_session
                                    existing = s.query(InventoryItem).filter(
                                        InventoryItem.lab_id == self.lab_id,
                                        InventoryItem.name == model,
                                        InventoryItem.category == item_type,
                                    ).first()
                                    if existing:
                                        try:
                                            prev = int(getattr(existing, 'quantity', 0) or 0)
                                        except Exception:
                                            prev = 0
                                        existing.quantity = prev + qty_val
                                        try:
                                            cd = getattr(existing, 'custom_data', {}) or {}
                                            cd_total = float(cd.get('total', 0) or 0) + total_val
                                            cd['total'] = round(cd_total, 2)
                                            cd['unit_price'] = unit_val
                                            cd['purchase_date'] = accept_date
                                            existing.custom_data = cd
                                        except Exception:
                                            pass
                                        s.add(existing)
                                        s.commit()
                                    else:
                                        item = InventoryItem(
                                            lab_id=self.lab_id,
                                            name=model,
                                            category=item_type,
                                            quantity=qty_val,
                                            desc=f"Accepted request on {accept_date}",
                                            custom_data={
                                                "unit_price": unit_val,
                                                "total": total_val,
                                                "purchase_date": accept_date,
                                            },
                                        )
                                        s.add(item)
                                        s.commit()
                                        # Log the new inventory item creation
                                        try:
                                            from activity_logger import record_activity
                                            record_activity(self.current_user_id, "add_inventory_item", "Inventory", target_id=getattr(item, 'id', None), new_data={"name": model, "quantity": qty_val, "category": item_type, "from_request": True})
                                        except Exception:
                                            pass
                                    if existing:
                                        # existing item was merged, log the update
                                        try:
                                            from activity_logger import record_activity
                                            record_activity(self.current_user_id, "update_inventory_item", "Inventory", target_id=getattr(existing, 'id', None), new_data={"name": model, "quantity_added": qty_val, "new_quantity": existing.quantity})
                                        except Exception:
                                            pass
                                    # try delete local request from DB if any copy exists (best effort)
                                    try:
                                        q = s.query(self.InventoryRequest).filter(
                                            self.InventoryRequest.name == model,
                                            self.InventoryRequest.category == item_type,
                                        )
                                        for c in q.all():
                                            pd = None
                                            try:
                                                pd = c.purchase_date
                                            except Exception:
                                                pd = None
                                            if pd == date:
                                                try:
                                                    s.delete(c)
                                                    s.commit()
                                                except Exception:
                                                    try:
                                                        c.status = 'accepted'
                                                        s.add(c)
                                                        s.commit()
                                                    except Exception:
                                                        pass
                                    except Exception:
                                        pass
                                    persisted = True
                                else:
                                    with self.get_session() as s:
                                        existing = s.query(InventoryItem).filter(
                                            InventoryItem.lab_id == self.lab_id,
                                            InventoryItem.name == model,
                                            InventoryItem.category == item_type,
                                        ).first()
                                        if existing:
                                            try:
                                                prev = int(getattr(existing, 'quantity', 0) or 0)
                                            except Exception:
                                                prev = 0
                                            existing.quantity = prev + qty_val
                                            try:
                                                cd = getattr(existing, 'custom_data', {}) or {}
                                                cd_total = float(cd.get('total', 0) or 0) + total_val
                                                cd['total'] = round(cd_total, 2)
                                                cd['unit_price'] = unit_val
                                                cd['purchase_date'] = accept_date
                                                existing.custom_data = cd
                                            except Exception:
                                                pass
                                            s.add(existing)
                                            s.commit()
                                        else:
                                            item = InventoryItem(
                                                lab_id=self.lab_id,
                                                name=model,
                                                category=item_type,
                                                quantity=qty_val,
                                                desc=f"Accepted request on {accept_date}",
                                                custom_data={
                                                    "unit_price": unit_val,
                                                    "total": total_val,
                                                    "purchase_date": accept_date,
                                                },
                                            )
                                            s.add(item)
                                            s.commit()
                                            # Log the new inventory item creation
                                            try:
                                                from activity_logger import record_activity
                                                record_activity(self.current_user_id, "add_inventory_item", "Inventory", target_id=getattr(item, 'id', None), new_data={"name": model, "quantity": qty_val, "category": item_type, "from_request": True})
                                            except Exception:
                                                pass
                                        if existing:
                                            # existing item was merged, log the update
                                            try:
                                                from activity_logger import record_activity
                                                record_activity(self.current_user_id, "update_inventory_item", "Inventory", target_id=getattr(existing, 'id', None), new_data={"name": model, "quantity_added": qty_val, "new_quantity": existing.quantity})
                                            except Exception:
                                                pass
                                        # delete matching requests from DB if found
                                        try:
                                            q = s.query(self.InventoryRequest).filter(
                                                self.InventoryRequest.name == model,
                                                self.InventoryRequest.category == item_type,
                                            )
                                            for c in q.all():
                                                pd = None
                                                try:
                                                    pd = c.purchase_date
                                                except Exception:
                                                    pd = None
                                                if pd == date:
                                                    try:
                                                        s.delete(c)
                                                        s.commit()
                                                    except Exception:
                                                        try:
                                                            c.status = 'accepted'
                                                            s.add(c)
                                                            s.commit()
                                                        except Exception:
                                                            pass
                                        except Exception:
                                            pass
                                        persisted = True
                            except Exception:
                                persisted = False
                        # remove the local in-memory request entry (request accepted)
                        try:
                            self.requests.pop(i)
                        except Exception:
                            # fallback: mark as accepted and keep
                            self.requests[i]["status"] = "accepted"
                        break
            self.table.removeRow(r)
        QMessageBox.information(self, "Accepted", "Selected requests accepted.")

    def reject_selected(self):
        # Check permission to reject requests
        # accept either specific or broader management permissions
        if not (
            self._check_permission("create_request.reject_request")
            or self._check_permission("create_request.manage_requests")
            or self._check_permission("inventory.reject_request")
            or self._check_permission("inventory.manage_requests")
            or self._check_permission("inventory.delete")
        ):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to reject requests.")
            return

        sel = self.table.selectionModel().selectedRows()
        if not sel:
            QMessageBox.information(self, "No selection", "Please select row(s) to reject.")
            return
        rows = sorted([s.row() for s in sel], reverse=True)
        for r in rows:
            item_type = self.table.item(r, 0).text()
            model = self.table.item(r, 1).text()
            date = self.table.item(r, 5).text()
            # try update in DB first if we can identify a matching request
            updated = False
            if (self._external_session or self.get_session) and self.InventoryRequest:
                try:
                    if self._external_session:
                        s = self._external_session
                        q = s.query(self.InventoryRequest).filter(
                            self.InventoryRequest.name == model,
                            self.InventoryRequest.category == item_type,
                        )
                        candidates = q.all()
                        for c in candidates:
                            pd = None
                            try:
                                pd = c.purchase_date
                            except Exception:
                                pd = None
                            if pd == date:
                                c.status = "rejected"
                                s.commit()
                                try:
                                    from activity_logger import record_activity
                                    record_activity(self.current_user_id, "reject_request", "CreateRequest", target_id=getattr(c, 'id', None), old_data=getattr(c, 'name', None))
                                except Exception:
                                    pass
                                updated = True
                                break
                    else:
                        with self.get_session() as s:
                            q = s.query(self.InventoryRequest).filter(
                                self.InventoryRequest.name == model,
                                self.InventoryRequest.category == item_type,
                            )
                            candidates = q.all()
                            for c in candidates:
                                pd = None
                                try:
                                    pd = c.purchase_date
                                except Exception:
                                    pd = None
                                if pd == date:
                                    c.status = "rejected"
                                    s.commit()
                                    try:
                                        from activity_logger import record_activity
                                        record_activity(self.current_user_id, "reject_request", "CreateRequest", target_id=getattr(c, 'id', None), old_data=getattr(c, 'name', None))
                                    except Exception:
                                        pass
                                    updated = True
                                    break
                except Exception:
                    updated = False
            if not updated:
                # update first matching in in-memory requests
                for i, rec in enumerate(self.requests):
                    if rec["item_type"] == item_type and rec["model"] == model and rec["purchase_date"] == date:
                        self.requests[i]["status"] = "rejected"
                        break
            self.table.removeRow(r)
        QMessageBox.information(self, "Rejected", "Selected requests rejected.")

    # ---------- Export ----------
    def export_csv(self):
        # Check permission to export CSV
        if not (
            self._check_permission("create_request.export_csv")
            or self._check_permission("inventory.export_csv")
        ):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to export requests as CSV.")
            return

        # ensure we have a current view (reload DB-backed records)
        self._ensure_loaded()
        if not self.requests:
            QMessageBox.information(self, "Empty", "No requests to export.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export CSV", f"requests_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
                                              "CSV Files (*.csv)")
        if not path:
            return
        try:
            # export filtered view
            df = pd.DataFrame(self.get_filtered_requests())
            df.to_csv(path, index=False, encoding="utf-8-sig")
            QMessageBox.information(self, "Exported", f"CSV exported to:\n{path}")
            # Log the export activity
            try:
                activity_logger.record_activity(self.current_user_id, "export_csv", "CreateRequest", 
                                              target_id=self.lab_id, new_data={"format": "CSV", "file": path})
            except Exception:
                pass
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to export CSV:\n{e}")

    def export_excel(self):
        # Check permission to export Excel
        if not (
            self._check_permission("create_request.export_excel")
            or self._check_permission("inventory.export_excel")
        ):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to export requests as Excel.")
            return

        self._ensure_loaded()
        if not self.requests:
            QMessageBox.information(self, "Empty", "No requests to export.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export Excel", f"requests_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx",
                                              "Excel Files (*.xlsx)")
        if not path:
            return
        try:
            df = pd.DataFrame(self.get_filtered_requests())
            # write to excel
            df.to_excel(path, index=False, engine="openpyxl")
            QMessageBox.information(self, "Exported", f"Excel exported to:\n{path}")
            # Log the export activity
            try:
                activity_logger.record_activity(self.current_user_id, "export_excel", "CreateRequest", 
                                              target_id=self.lab_id, new_data={"format": "Excel", "file": path})
            except Exception:
                pass
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to export Excel:\n{e}\n\nMake sure 'openpyxl' is installed.")

    def export_pdf(self):
        # Check permission to export PDF
        if not (
            self._check_permission("create_request.export_pdf")
            or self._check_permission("inventory.export_pdf")
        ):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to export requests as PDF.")
            return

        self._ensure_loaded()
        filtered = self.get_filtered_requests()
        if not filtered:
            QMessageBox.information(self, "Empty", "No requests to export.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export PDF", f"requests_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf",
                                              "PDF Files (*.pdf)")
        if not path:
            return
        try:
            c = canvas.Canvas(path, pagesize=A4)
            w, h = A4
            y = h - 60
            c.setFont("Helvetica-Bold", 16)
            c.drawString(40, y, "Requests Report")
            c.setFont("Helvetica", 10)
            y -= 30
            header = "Type | Model | Qty | Unit | Total | Date"
            c.drawString(40, y, header)
            y -= 18
            for rec in filtered:
                line = f"{rec['item_type']} | {rec['model']} | {rec['quantity']} | {rec['unit_price']:.2f} | {rec['total']:.2f} | {rec['purchase_date']}"
                c.drawString(40, y, line)
                y -= 16
                if y < 60:
                    c.showPage()
                    y = h - 60
                    c.setFont("Helvetica", 10)
            c.save()
            QMessageBox.information(self, "Saved", f"PDF saved to:\n{path}")
            # Log the export activity
            try:
                activity_logger.record_activity(self.current_user_id, "export_pdf", "CreateRequest", 
                                              target_id=self.lab_id, new_data={"format": "PDF", "file": path})
            except Exception:
                pass
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to export PDF:\n{e}")

    # ---------- Filtering & Table ----------
    def get_filtered_requests(self):
        """Return a list of request records after applying search + filter + date-range"""
        q = self.search_input.text().strip().lower()
        ftype = self.filter_type.currentText()
        df = self.filter_from.date().toString("yyyy-MM-dd")
        dt = self.filter_to.date().toString("yyyy-MM-dd")
        out = []
        for rec in self.requests:
            # type filter
            if ftype != "All" and rec["item_type"] != ftype:
                continue
            # date filter
            if rec["purchase_date"] < df or rec["purchase_date"] > dt:
                continue
            # search text
            if q:
                if q not in rec["model"].lower() and q not in rec["item_type"].lower():
                    continue
            out.append(rec)
        return out

    # ---------- DB helpers ----------
    def _ensure_loaded(self):
        """Load requests from DB if DB available, otherwise do nothing."""
        if (self._external_session or self.get_session) and self.InventoryRequest:
            try:
                loaded = []
                if self._external_session:
                    s = self._external_session
                    reqs = s.query(self.InventoryRequest).order_by(self.InventoryRequest.created_at.desc()).all()
                else:
                    with self.get_session() as s:
                        reqs = s.query(self.InventoryRequest).order_by(self.InventoryRequest.created_at.desc()).all()
                for req in reqs:
                    # Only load requests with 'pending' status; skip accepted/rejected
                    if req.status == "pending":
                        inv = {
                            "item_type": req.category or "",
                            "model": req.name or "",
                            "quantity": int(req.quantity or 0),
                            "unit_price": float(req.unit_price or 0) if isinstance(req.unit_price, str) else float(req.unit_price or 0),
                            "total": float(req.total_price or 0) if isinstance(req.total_price, str) else float(req.total_price or 0),
                            "purchase_date": req.purchase_date or "",
                            "invoice": req.invoice or "",
                            "status": req.status or "pending"
                        }
                        loaded.append(inv)
                self.requests = loaded
            except Exception:
                # ignore DB load failures and keep existing in-memory list
                pass

    def apply_filters(self):
        self.refresh_table()

    def clear_filters(self):
        self.search_input.clear()
        self.filter_type.setCurrentIndex(0)
        self.filter_from.setDate(QDate.currentDate().addMonths(-1))
        self.filter_to.setDate(QDate.currentDate())
        self.apply_filters()

    def refresh_table(self):
        # make sure DB-backed requests are loaded before refreshing UI
        try:
            self._ensure_loaded()
        except Exception:
            pass
        filtered = self.get_filtered_requests()
        self.table.setRowCount(0)
        for rec in filtered:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(rec["item_type"]))
            self.table.setItem(row, 1, QTableWidgetItem(rec["model"]))
            self.table.setItem(row, 2, QTableWidgetItem(str(rec["quantity"])))
            self.table.setItem(row, 3, QTableWidgetItem(f"{rec['unit_price']:.2f}"))
            self.table.setItem(row, 4, QTableWidgetItem(f"{rec['total']:.2f}"))
            self.table.setItem(row, 5, QTableWidgetItem(rec["purchase_date"]))
            inv_display = Path(rec["invoice"]).name if rec["invoice"] else ""
            item = QTableWidgetItem(inv_display)
            item.setToolTip(rec["invoice"] or "")
            self.table.setItem(row, 6, item)

    # ---------- Styles ----------
    def apply_styles(self):
        self.setStyleSheet("""
            QWidget {
                background: qlineargradient(x1:0,y1:0,x2:1,y2:1,
                            stop:0 #f3f9ff, stop:1 #ffffff);
                font-family: 'Segoe UI';
                font-size: 9pt;
            }

            QGroupBox {
                background: rgba(255,255,255,0.95);
                border: 1px solid #cfe6ff;
                border-radius: 10px;
                padding: 10px;
                margin-top: 8px;
            }
            
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 3px 0 3px;
            }

            QLabel { 
                color: #1b365d; 
                font-weight: 600;
                min-width: 60px;
            }

            QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit {
                padding: 4px;
                border-radius: 6px;
                border: 1px solid #d7eaff;
                background: white;
                min-height: 24px;
            }

            QLineEdit:focus, QComboBox:focus, QSpinBox:focus,
            QDoubleSpinBox:focus, QDateEdit:focus {
                border: 1px solid #4c9bff;
            }

            QTableWidget {
                border: 1px solid #d7eaff;
                border-radius: 6px;
                gridline-color: #e8f1ff;
            }
            
            QHeaderView::section {
                background-color: #e8f1ff;
                padding: 6px;
                border: 1px solid #d7eaff;
                font-weight: bold;
                color: #1b365d;
            }

            /* ------------------ SIMPLE BUTTONS ------------------ */
            QPushButton {
                padding: 4px 8px;
                border-radius: 4px;
                background-color: white;
                border: 1px solid #999;
                color: black;
                font-weight: 500;
                min-height: 22px;
            }
            QPushButton:hover {
                background-color: #f0f0f0;
            }
            QPushButton:pressed {
                background-color: #e0e0e0;
            }

            /* Reject Button – Danger Red */
            QPushButton#reject_btn {
                background-color: white;
                border: 1px solid #999;
                color: black;
            }
            QPushButton#reject_btn:hover {
                background-color: #f0f0f0;
            }
            QPushButton#reject_btn:pressed {
                background-color: #e0e0e0;
            }

        """)


def main():
    app = QApplication(sys.argv)
    win = CreateRequestApp()
    win.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
