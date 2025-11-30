from datetime import datetime, timezone
import csv
import io
from typing import Optional

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QComboBox, QPushButton,
    QTableWidget, QTableWidgetItem, QHeaderView, QDateTimeEdit, QFileDialog, QMessageBox
)
from PyQt5.QtCore import Qt, QDateTime

from activity_logger import fetch_activity_logs
from PyQt5.QtWidgets import QDialog, QVBoxLayout, QTextEdit, QDialogButtonBox
import user_service
from db_session import get_session
from models import User


class ActivityLogWindow(QWidget):
    """A simple activity log viewer with filters and CSV/Excel/PDF export.

    Columns: User, Action, Entity, Target, Date & Time
    """
    def __init__(self, parent=None, current_user: User = None, current_user_id: int = None):
        super().__init__(parent)
        # prefer stable id to avoid detached instances in signals
        self.current_user = None
        self.current_user_id = None
        if current_user_id is not None:
            self.current_user_id = current_user_id
        elif current_user is not None and getattr(current_user, 'id', None) is not None:
            self.current_user_id = current_user.id
        self.setWindowTitle("Activity Log")
        self.resize(1000, 700)

        self.build_ui()
        self.refresh_modules()
        self.load_logs()
        # Apply permission-based UI restrictions after initial load
        try:
            self._apply_permissions()
        except Exception:
            pass

    def build_ui(self):
        root = QVBoxLayout()

        # filters
        frow = QHBoxLayout()
        frow.addWidget(QLabel("Search:"))
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search action / module...")
        self.search_input.returnPressed.connect(self.load_logs)
        frow.addWidget(self.search_input)

        frow.addWidget(QLabel("Module:"))
        self.module_filter = QComboBox()
        self.module_filter.addItem("All")
        self.module_filter.currentIndexChanged.connect(self.load_logs)
        frow.addWidget(self.module_filter)

        frow.addWidget(QLabel("From:"))
        self.from_date = QDateTimeEdit(QDateTime.currentDateTime().addDays(-30))
        self.from_date.setCalendarPopup(True)
        self.from_date.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
        frow.addWidget(self.from_date)

        frow.addWidget(QLabel("To:"))
        self.to_date = QDateTimeEdit(QDateTime.currentDateTime())
        self.to_date.setCalendarPopup(True)
        self.to_date.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
        frow.addWidget(self.to_date)

        self.filter_btn = QPushButton("Apply")
        self.filter_btn.clicked.connect(self.load_logs)
        frow.addWidget(self.filter_btn)

        root.addLayout(frow)

        # table (User, Action, Module, Entity, Details, Date & Time)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["User", "Action", "Module", "Entity", "Details", "Date & Time"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setEditTriggers(self.table.NoEditTriggers)
        self.table.setSelectionBehavior(self.table.SelectRows)
        root.addWidget(self.table)

        # action buttons
        ar = QHBoxLayout()
        # add refresh and clear controls (left side)
        self.refresh_btn = QPushButton("Refresh")
        # connect to refresh handler (use direct calls to avoid attribute lookup issues)
        self.refresh_btn.clicked.connect(lambda: (self.refresh_modules(), self.load_logs()))
        ar.addWidget(self.refresh_btn)

        self.clear_btn = QPushButton("Clear Logs")
        # connect to central clear handler (permission checked there). Use getattr fallback
        self.clear_btn.clicked.connect(lambda: getattr(self, '_on_clear_clicked', lambda: None)())
        ar.addWidget(self.clear_btn)

        self.export_csv_btn = QPushButton("Export CSV")
        self.export_csv_btn.clicked.connect(lambda: self.export_csv())
        self.export_excel_btn = QPushButton("Export Excel")
        self.export_excel_btn.clicked.connect(lambda: self.export_excel())
        self.export_pdf_btn = QPushButton("Export PDF")
        self.export_pdf_btn.clicked.connect(lambda: self.export_pdf())
        ar.addWidget(self.export_csv_btn)
        ar.addWidget(self.export_excel_btn)
        ar.addWidget(self.export_pdf_btn)
        ar.addStretch()
        root.addLayout(ar)

        self.setLayout(root)

    def refresh_modules(self):
        # Discover existing module names (light-weight fetch)
        rows = fetch_activity_logs(limit=1000)
        mods = {r.module_name for r in rows if r.module_name}
        self.module_filter.clear()
        self.module_filter.addItem("All")
        for m in sorted(mods):
            self.module_filter.addItem(m)

    def _get_current_user(self, session):
        if getattr(self, 'current_user_id', None) is None:
            return None
        return session.query(User).get(self.current_user_id)

    def _has_permission(self, perm_name: str) -> bool:
        """Check permission using a fresh session; admin role bypasses missing permissions."""
        try:
            # If no current_user_id was provided, keep legacy behavior: allow access
            if getattr(self, 'current_user_id', None) is None:
                return True

            with get_session() as s:
                user = self._get_current_user(s)
                if not user:
                    return False
                # quick admin bypass (role name 'Admin')
                try:
                    for role in getattr(user, 'roles', []) or []:
                        if getattr(role, 'name', '').lower() == 'admin':
                            return True
                except Exception:
                    pass
                return user_service.check_permission(user, perm_name)
        except Exception:
            return False

    def _apply_permissions(self):
        # determine capabilities
        can_view = self._has_permission('activity_log.view')
        can_clear = self._has_permission('activity_log.delete')
        can_export_csv = self._has_permission('activity_log.export_csv')
        can_export_excel = self._has_permission('activity_log.export_excel')
        can_export_pdf = self._has_permission('activity_log.export_pdf')

        # enable/disable controls
        self.search_input.setEnabled(can_view)
        self.module_filter.setEnabled(can_view)
        self.from_date.setEnabled(can_view)
        self.to_date.setEnabled(can_view)
        self.filter_btn.setEnabled(can_view)
        self.table.setEnabled(can_view)
        self.refresh_btn.setEnabled(can_view)
        self.clear_btn.setEnabled(can_clear)
        self.export_csv_btn.setEnabled(can_export_csv)
        self.export_excel_btn.setEnabled(can_export_excel)
        self.export_pdf_btn.setEnabled(can_export_pdf)

    def _get_user_display(self, r):
        """Return a display string for the acting user: 'admin' if admin, else full_name/username, or 'System'."""
        try:
            user = getattr(r, 'user', None)
            if user:
                # explicit role column or many-to-many roles
                try:
                    if getattr(user, 'role', None) == 'admin':
                        return 'admin'
                except Exception:
                    pass
                try:
                    for role in getattr(user, 'roles', []) or []:
                        if getattr(role, 'name', '').lower() == 'admin':
                            return 'admin'
                except Exception:
                    pass
                return user.full_name or user.username or str(user.id)
            # no user relationship: fall back to id or System
            if getattr(r, 'user_id', None):
                return str(r.user_id)
        except Exception:
            pass
        return 'System'

    def _resolve_entity_name(self, r):
        """Try to resolve a human-readable entity name for the module/target_id.

        This is a best-effort resolver: prioritizes historical data (old_data/new_data)
        to show the name as it was at the time of the action, then falls back to 
        current database lookup, and finally module#id format.
        """
        tid = getattr(r, 'target_id', None)
        mname = (r.module_name or '')
        
        # Priority 1: If old_data is a string, it's the item name (for delete actions)
        old_data = getattr(r, 'old_data', None)
        if isinstance(old_data, str) and old_data:
            return old_data
        
        # Priority 2: If new_data is a dict with 'name', use it (create/update actions)
        new_data = getattr(r, 'new_data', None)
        if isinstance(new_data, dict) and new_data.get('name'):
            return new_data.get('name')
        
        # Priority 3: If old_data is a dict with 'name', use it (update showing old state)
        if isinstance(old_data, dict) and old_data.get('name'):
            return old_data.get('name')
        
        if tid is None:
            return mname

        try:
            from db_session import get_session
            from models import InventoryItem, Device, Lab, Asset, Component
        except Exception:
            return f"{mname}#{tid}"

        key = mname.lower()
        Model = None
        if 'inventory' in key:
            Model = InventoryItem
        elif 'device' in key:
            Model = Device
        elif 'lab' in key:
            Model = Lab
        elif 'asset' in key:
            Model = Asset
        elif 'component' in key:
            Model = Component

        if Model is None:
            return f"{mname}#{tid}"

        try:
            with get_session() as s:
                try:
                    obj = s.get(Model, tid)
                except Exception:
                    obj = s.query(Model).get(tid)
                if not obj:
                    return f"{mname}#{tid}"
                return getattr(obj, 'name', getattr(obj, 'full_name', getattr(obj, 'username', str(tid))))
        except Exception:
            return f"{mname}#{tid}"

    def _fetch(self):
        # enforce view permission
        try:
            if not self._has_permission('activity_log.view'):
                return []
        except Exception:
            # fail closed
            return []
        search = self.search_input.text().strip() or None
        module = self.module_filter.currentText()
        modules = None if module == "All" else [module]
        # use full datetime range from the QDateTimeEdit controls
        try:
            start_dt = self.from_date.dateTime().toPyDateTime()
            end_dt = self.to_date.dateTime().toPyDateTime()
        except Exception:
            # fall back to date-only behaviour
            start = self.from_date.date().toPyDate()
            end = self.to_date.date().toPyDate()
            start_dt = datetime.combine(start, datetime.min.time())
            end_dt = datetime.combine(end, datetime.max.time())
        return fetch_activity_logs(search=search, modules=modules, start_ts=start_dt, end_ts=end_dt, limit=2000)

    def load_logs(self):
        rows = self._fetch()
        self.table.setRowCount(0)
        for r in rows:
            row = self.table.rowCount()
            self.table.insertRow(row)
            user = self._get_user_display(r)
            self.table.setItem(row, 0, QTableWidgetItem(user))
            self.table.setItem(row, 1, QTableWidgetItem(str(r.action_type or "")))
            self.table.setItem(row, 2, QTableWidgetItem(str(r.module_name or "")))
            entity = self._resolve_entity_name(r)
            self.table.setItem(row, 3, QTableWidgetItem(str(entity)))

            # Details button (shows old/new data diff)
            try:
                btn = QPushButton("Details")
                btn.setProperty("row_id", row)
                btn.clicked.connect(lambda _, rec=r: self.show_details(rec))
                self.table.setCellWidget(row, 4, btn)
            except Exception:
                # fallback to empty cell
                self.table.setItem(row, 4, QTableWidgetItem(""))

            ts = r.timestamp
            try:
                # Stored timestamps are UTC (naive). Convert to local timezone for display.
                if ts is not None:
                    if getattr(ts, 'tzinfo', None) is None:
                        ts = ts.replace(tzinfo=timezone.utc).astimezone()
                    else:
                        ts = ts.astimezone()
                txt = ts.strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                txt = str(ts)
            self.table.setItem(row, 5, QTableWidgetItem(txt))

    # ---------- Exports ----------
    def _gather_rows_for_export(self):
        rows = []
        for r in self._fetch():
            user = self._get_user_display(r)
            ts = r.timestamp
            try:
                # convert UTC -> local for exported timestamps as well
                if ts is not None:
                    if getattr(ts, 'tzinfo', None) is None:
                        ts = ts.replace(tzinfo=timezone.utc).astimezone()
                    else:
                        ts = ts.astimezone()
                txt = ts.strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                txt = str(ts)
            rows.append({
                "User": user,
                "Action": r.action_type,
                "Module": r.module_name,
                "Entity": self._resolve_entity_name(r),
                "DateTime": txt,
            })
        return rows

    # ---------- Exports at ActivityLogWindow level ----------
    def export_csv(self):
        if not self._has_permission('activity_log.export_csv'):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to export activity logs (CSV).")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export CSV", "activity_log.csv", "CSV Files (*.csv)")
        if not path:
            return
        try:
            data = self._gather_rows_for_export()
            with open(path, "w", newline='', encoding='utf-8') as fh:
                writer = csv.DictWriter(fh, fieldnames=["User", "Action", "Module", "Entity", "DateTime"])
                writer.writeheader()
                for row in data:
                    writer.writerow(row)
            QMessageBox.information(self, "Exported", f"Wrote {len(data)} rows to {path}")
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to write CSV: {e}")

    def export_excel(self):
        if not self._has_permission('activity_log.export_excel'):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to export activity logs (Excel).")
            return
        try:
            import pandas as pd
        except Exception:
            QMessageBox.warning(self, "Missing dependency", "pandas is required for Excel export. Install pandas and openpyxl to enable this feature.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export Excel", "activity_log.xlsx", "Excel Files (*.xlsx)")
        if not path:
            return
        try:
            data = self._gather_rows_for_export()
            df = pd.DataFrame(data)
            df.to_excel(path, index=False)
            QMessageBox.information(self, "Exported", f"Wrote {len(data)} rows to {path}")
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to write Excel file: {e}")

    def export_pdf(self):
        if not self._has_permission('activity_log.export_pdf'):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to export activity logs (PDF).")
            return
        try:
            from reportlab.lib.pagesizes import A4
            from reportlab.pdfgen import canvas
        except Exception:
            QMessageBox.warning(self, "Missing dependency", "reportlab is required for PDF export.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export PDF", "activity_log.pdf", "PDF Files (*.pdf)")
        if not path:
            return
        try:
            rows = self._gather_rows_for_export()
            c = canvas.Canvas(path, pagesize=A4)
            w, h = A4
            c.setFont("Helvetica", 10)
            y = h - 40
            # header
            c.drawString(40, y, "Activity Log")
            y -= 20
            headers = ["User", "Action", "Module", "Entity", "DateTime"]
            col_x = [40, 140, 240, 340, 480]
            for x, hname in zip(col_x, headers):
                c.drawString(x, y, hname)
            y -= 14
            for r in rows:
                if y < 60:
                    c.showPage()
                    c.setFont("Helvetica", 10)
                    y = h - 40
                c.drawString(col_x[0], y, str(r["User"]))
                c.drawString(col_x[1], y, str(r["Action"]))
                c.drawString(col_x[2], y, str(r["Module"]))
                c.drawString(col_x[3], y, str(r["Entity"]))
                c.drawString(col_x[4], y, str(r["DateTime"]))
                y -= 12
            c.save()
            QMessageBox.information(self, "Exported", f"Wrote {len(rows)} rows to {path}")
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to write PDF: {e}")

    def show_details(self, record):
        """Open a dialog showing a human-readable diff between old_data and new_data."""
        dlg = DetailsDialog(record, parent=self)
        dlg.exec_()


class DetailsDialog(QDialog):
    def __init__(self, record, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Activity Details")
        self.setMinimumSize(480, 300)
        layout = QVBoxLayout(self)

        txt = self._format_record(record)
        te = QTextEdit()
        te.setReadOnly(True)
        te.setPlainText(txt)
        layout.addWidget(te)

        btns = QDialogButtonBox(QDialogButtonBox.Close)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def _format_record(self, r):
        parts = []
        parts.append(f"Action: {getattr(r, 'action_type', '')}")
        parts.append(f"Module: {getattr(r, 'module_name', '')}")
        parts.append(f"Target ID: {getattr(r, 'target_id', '')}")
        parts.append("")

        old = getattr(r, 'old_data', None)
        new = getattr(r, 'new_data', None)

        if old is None and new is None:
            parts.append("No details available.")
            return "\n".join(parts)

        # If both are simple strings, show them
        if isinstance(old, str) and (new is None or isinstance(new, str)):
            parts.append("Old: " + (old or ''))
            if new is not None:
                parts.append("New: " + (new or ''))
            return "\n".join(parts)

        # If dicts, compute changed keys
        if isinstance(old, dict) or isinstance(new, dict):
            old_dict = old if isinstance(old, dict) else {}
            new_dict = new if isinstance(new, dict) else {}
            keys = sorted(set(list(old_dict.keys()) + list(new_dict.keys())))
            changes = []
            for k in keys:
                ov = old_dict.get(k, '<missing>')
                nv = new_dict.get(k, '<missing>')
                if ov != nv:
                    changes.append(f"{k}:\n    Old: {ov}\n    New: {nv}\n")
            if changes:
                parts.append("Changes:")
                parts.extend(changes)
            else:
                parts.append("No field-level changes detected.")
            return "\n".join(parts)

        # Fallback: show raw repr
        parts.append("Old: " + repr(old))
        parts.append("New: " + repr(new))
        return "\n".join(parts)

    def export_csv(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export CSV", "activity_log.csv", "CSV Files (*.csv)")
        if not path:
            return
        try:
            data = self._gather_rows_for_export()
            with open(path, "w", newline='', encoding='utf-8') as fh:
                writer = csv.DictWriter(fh, fieldnames=["User", "Action", "Module", "Entity", "DateTime"])
                writer.writeheader()
                for row in data:
                    writer.writerow(row)
            QMessageBox.information(self, "Exported", f"Wrote {len(data)} rows to {path}")
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to write CSV: {e}")

    def export_excel(self):
        try:
            import pandas as pd
        except Exception:
            QMessageBox.warning(self, "Missing dependency", "pandas is required for Excel export. Install pandas and openpyxl to enable this feature.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export Excel", "activity_log.xlsx", "Excel Files (*.xlsx)")
        if not path:
            return
        try:
            data = self._gather_rows_for_export()
            df = pd.DataFrame(data)
            df.to_excel(path, index=False)
            QMessageBox.information(self, "Exported", f"Wrote {len(data)} rows to {path}")
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to write Excel file: {e}")

    def export_pdf(self):
        # lightweight, use reportlab if available
        try:
            from reportlab.lib.pagesizes import A4
            from reportlab.pdfgen import canvas
        except Exception:
            QMessageBox.warning(self, "Missing dependency", "reportlab is required for PDF export.")
            return

        path, _ = QFileDialog.getSaveFileName(self, "Export PDF", "activity_log.pdf", "PDF Files (*.pdf)")
        if not path:
            return
        try:
            rows = self._gather_rows_for_export()
            c = canvas.Canvas(path, pagesize=A4)
            w, h = A4
            c.setFont("Helvetica", 10)
            y = h - 40
            # header
            c.drawString(40, y, "Activity Log")
            y -= 20
            headers = ["User", "Action", "Module", "Entity", "DateTime"]
            col_x = [40, 140, 240, 340, 480]
            for x, hname in zip(col_x, headers):
                c.drawString(x, y, hname)
            y -= 14
            for r in rows:
                if y < 60:
                    c.showPage()
                    c.setFont("Helvetica", 10)
                    y = h - 40
                c.drawString(col_x[0], y, str(r["User"]))
                c.drawString(col_x[1], y, str(r["Action"]))
                c.drawString(col_x[2], y, str(r["Module"]))
                c.drawString(col_x[3], y, str(r["Entity"]))
                c.drawString(col_x[4], y, str(r["DateTime"]))
                y -= 12
            c.save()
            QMessageBox.information(self, "Exported", f"Wrote {len(rows)} rows to {path}")
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to write PDF: {e}")

    # ---------- Refresh / Clear ----------
    def _on_refresh_clicked(self):
        # reload available modules and logs
        try:
            self.refresh_modules()
        except Exception:
            pass
        try:
            self.load_logs()
        except Exception:
            pass

    def _on_clear_clicked(self):
        # Ask confirmation and clear logs matching current filter (module & date range)
        # check permission before doing anything
        try:
            if not self._has_permission('activity_log.delete'):
                QMessageBox.warning(self, "Access Denied", "You don't have permission to clear activity logs.")
                return
        except Exception:
            QMessageBox.warning(self, "Access Denied", "You don't have permission to clear activity logs.")
            return
        mod = self.module_filter.currentText()
        modules = None if mod == "All" else [mod]
        # compute before timestamp (end date) - remove logs up to the end date selected
        try:
            end_dt = self.to_date.dateTime().toPyDateTime()
        except Exception:
            start = self.from_date.date().toPyDate()
            end = self.to_date.date().toPyDate()
            from datetime import datetime
            end_dt = datetime.combine(end, datetime.max.time())

        msg = "This will permanently delete activity log entries"
        if modules:
            msg += f" for module: {modules[0]}"
        msg += f" up to {end_dt.strftime('%Y-%m-%d %H:%M:%S')}.\n\nAre you sure?"

        reply = QMessageBox.question(self, "Confirm Clear Logs", msg, QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply != QMessageBox.Yes:
            return

        try:
            from activity_logger import clear_activity_logs
            deleted = clear_activity_logs(modules=modules, before_ts=end_dt)
            QMessageBox.information(self, "Cleared", f"Deleted {deleted} activity log rows.")
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to clear logs: {e}")
            return

        # refresh UI
        try:
            self.refresh_modules()
        except Exception:
            pass
        try:
            self.load_logs()
        except Exception:
            pass
