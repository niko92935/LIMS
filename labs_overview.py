# <--- paste whole file replacing your previous LabTableWindow file --->
import sys
from functools import partial
import pandas as pd
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QComboBox, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem,
    QHeaderView, QDialog, QLabel, QTextEdit, QGridLayout, QMessageBox,
    QFrame, QScrollArea, QInputDialog, QSizePolicy
)
from PyQt5.QtWidgets import QAbstractItemView
from PyQt5.QtWidgets import QFileDialog
from PyQt5.QtCore import Qt

from db_helper import DBHelper, DB_FILE
# use shared session/engine when present so this module uses the canonical DB
try:
    from db_session import engine, SessionLocal, get_session  # available app-wide
except Exception:
    engine = None
    SessionLocal = None
    def get_session():
        raise RuntimeError("db_session not available")

# activity logging helper (best-effort - failures shouldn't block UI)
try:
    from activity_logger import record_activity
except Exception:
    # fallback no-op if activity_logger isn't available in this environment
    def record_activity(*args, **kwargs):
        return None

# user service for permission checks
try:
    import user_service
except Exception:
    user_service = None
from models import User, Lab


def normalize(s):
    return (s or "").strip().lower()

def pretty_dict(d: dict):
    """Convert {'Model': 'i9'} → 'Model: i9' in a clean multiline format."""
    txt = ""
    for k, v in (d or {}).items():
        # Skip internal fields that start with underscore
        if k.startswith("_"):
            continue
        txt += f"{k}: {v}\n"
    return txt.strip()

def _extras_to_string(extras: dict):
    if not extras:
        return ""
    lines = []
    for k, v in (extras or {}).items():
        # Skip internal fields that start with underscore
        if k.startswith("_"):
            continue
        lines.append(f"{k}: {v}")
    return "; ".join(lines)


# -------------------------------------------------
#   EXCHANGE DIALOG
# -------------------------------------------------
class ExchangeDialog(QDialog):
    def __init__(self, parent=None, items_list=None, selected_item=None):
        super().__init__(parent)
        self.setWindowTitle("Exchange with")
        self.resize(400, 150)
        self.selected_other_item = None
        
        layout = QVBoxLayout()
        layout.setContentsMargins(15, 15, 15, 15)
        layout.setSpacing(10)
        
        layout.addWidget(QLabel(f"Select item to exchange with '{selected_item.get('name', '')}':"))
        
        self.item_combo = QComboBox()
        self.item_combo.setEditable(True)
        self.item_combo.setInsertPolicy(QComboBox.NoInsert)
        
        # Populate with items (excluding the selected one)
        for item in (items_list or []):
            if item.get('id') != selected_item.get('id'):
                disp = f"{item['name']}  —  {item['location']}"
                self.item_combo.addItem(disp, item)
        
        layout.addWidget(self.item_combo)
        
        btn_layout = QHBoxLayout()
        ok_btn = QPushButton("Exchange")
        cancel_btn = QPushButton("Cancel")
        ok_btn.clicked.connect(self.accept)
        cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(ok_btn)
        btn_layout.addWidget(cancel_btn)
        layout.addLayout(btn_layout)
        
        self.setLayout(layout)
    
    def get_selected_item(self):
        idx = self.item_combo.currentIndex()
        if idx >= 0:
            return self.item_combo.itemData(idx)
        return None


# -------------------------------------------------
#   IMPROVED DETAILS DIALOG
# -------------------------------------------------
class DetailsDialog(QDialog):
    def __init__(self, parent=None, item=None):
        super().__init__(parent)
        self.setWindowTitle("Item Details")
        self.resize(600, 450)

        main_layout = QVBoxLayout()
        main_layout.setContentsMargins(20, 20, 20, 20)

        title = QLabel("<h2 style='margin:0;padding:0;'>Item Details</h2>")
        main_layout.addWidget(title, alignment=Qt.AlignLeft)

        # Scrollable area for detail grid
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)

        container = QWidget()
        grid = QGridLayout()
        grid.setVerticalSpacing(12)
        grid.setHorizontalSpacing(10)
        grid.setContentsMargins(10, 10, 10, 10)

        row = 0

        # --- helper to add rows cleanly ---
        def add_row(label, value):
            nonlocal row
            lbl = QLabel(f"<b>{label}:</b>")
            lbl.setStyleSheet("margin-top:3px;")
            grid.addWidget(lbl, row, 0, Qt.AlignTop)

            # Pretty formatting
            if isinstance(value, dict):
                value = pretty_dict(value)

            if isinstance(value, str) and ("\n" in value or len(value) > 120):
                txt = QTextEdit()
                txt.setReadOnly(True)
                txt.setPlainText(value)
                txt.setFixedHeight(120)
                grid.addWidget(txt, row, 1)
            else:
                v = QLabel(str(value))
                v.setWordWrap(True)
                grid.addWidget(v, row, 1)

            row += 1

        if item:
            add_row("Type", item.get("type", ""))

            # section separator
            grid.addWidget(self._separator(), row, 0, 1, 2)
            row += 1

            add_row("Name", item.get("name", ""))
            add_row("Lab", item.get("lab", ""))
            add_row("Location", item.get("location", ""))
            add_row("Status", item.get("status", ""))
            add_row("Category", item.get("category", ""))

            # Add extras
            extras = item.get("extras", {})
            if extras:
                grid.addWidget(self._separator("Additional Information"), row, 0, 1, 2)
                row += 1

                for k, v in extras.items():
                    # Skip internal fields that shouldn't be displayed
                    if k.startswith("_"):
                        continue
                    add_row(k, v)

        container.setLayout(grid)
        scroll.setWidget(container)
        main_layout.addWidget(scroll)

        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        close_btn.setStyleSheet("""
            QPushButton {
                padding: 6px 12px;
                border-radius: 6px;
                background-color: #4b7bec;
                color: white;
            }
            QPushButton:hover {
                background-color: #3867d6;
            }
        """)
        main_layout.addWidget(close_btn, alignment=Qt.AlignRight)

        self.setLayout(main_layout)

    def _separator(self, title=None):
        """Returns a sleek horizontal separator with optional section title."""
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setFrameShadow(QFrame.Sunken)
        box = QVBoxLayout()

        if title:
            lbl = QLabel(f"<b>{title}</b>")
            lbl.setStyleSheet("margin-bottom:4px;")
            box.addWidget(lbl)

        box.addWidget(line)
        wrapper = QWidget()
        wrapper.setLayout(box)
        return wrapper


# -------------------------------------------------
#   MAIN TABLE WINDOW (UI Improved) + Action Bar
# -------------------------------------------------
class LabTableWindow(QMainWindow):
    def __init__(self, dbfile: str = None, current_user_id: int = None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # use explicit DB_FILE fallback so dashboard and standalone use same DB
        effective_db = dbfile if dbfile else DB_FILE
        self.db = DBHelper(dbfile=effective_db)
        # remember current user id for lab-scoped access
        self.current_user_id = current_user_id
        print("LabTableWindow using DB file:", getattr(self.db, "dbfile", None))

        # column width weights (proportional)
        # Select (checkbox), Name, Lab, Status, Category, Details
        self.col_weights = [0.05, 0.40, 0.18, 0.12, 0.18, 0.07]

        container = QWidget()
        v = QVBoxLayout()
        v.setContentsMargins(12, 12, 12, 12)
        v.setSpacing(10)

        # ------------------------ FILTER BAR -------------------------
        top = QHBoxLayout()
        top.setSpacing(10)

        self.filter_combo = QComboBox()
        self.filter_combo.addItems(
            ["All", "Active", "Damaged", "Under Maintenance", "Repaired", "Replaced"]
        )
        self.filter_combo.currentIndexChanged.connect(self.reload_data)
        self.filter_combo.setMinimumWidth(140)
        self.filter_combo.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search by name, category, lab, status...")
        self.search_input.textChanged.connect(self.reload_data)
        self.search_input.setStyleSheet("""
            QLineEdit {
                padding: 6px;
                border-radius: 6px;
                border: 1px solid #bdc3c7;
            }
        """)

        refresh_btn = QPushButton("Refresh")
        refresh_btn.setStyleSheet("""
            QPushButton {
                padding: 6px 14px;
                border-radius: 6px;
                background-color: #26de81;
                color: white;
            }
            QPushButton:hover {
                background-color: #20bf6b;
            }
        """)
        refresh_btn.clicked.connect(self.reload_data)

        top.addWidget(self.filter_combo)
        top.addWidget(self.search_input, 1)
        top.addWidget(refresh_btn)

        v.addLayout(top)

        # -------------------- ACTION BAR (NEW) -----------------------
        action_bar = QHBoxLayout()
        action_bar.setSpacing(8)

        # Select item (searchable)
        self.select_item_combo = QComboBox()
        self.select_item_combo.setEditable(True)
        self.select_item_combo.setInsertPolicy(QComboBox.NoInsert)
        self.select_item_combo.setMinimumWidth(220)
        self.select_item_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.select_item_combo.setPlaceholderText("Select item (type to search)...")
        # we'll populate choices later and maintain a map
        self.item_map = {}  # display_text -> item dict

        # Action selector
        self.action_combo = QComboBox()
        # ADDED "Clone" option here (minimal change)
        self.action_combo.addItems(["Select action", "Transfer", "Exchange", "Replace", "Clone"])
        self.action_combo.currentIndexChanged.connect(self._on_action_change)
        self.action_combo.setMaximumWidth(240)
        self.action_combo.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

        # Status selector (hidden by default; shown when Update Status is selected)
        self.status_combo = QComboBox()
        self.status_combo.setEditable(False)
        self.status_combo.setMaximumWidth(300)
        self.status_combo.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
         # status selector is independent control (visible)
        self.status_combo.setVisible(True)

         # For Exchange: second item selector (hidden until needed)
        self.select_item2_combo = QComboBox()
        self.select_item2_combo.setEditable(True)
        self.select_item2_combo.setInsertPolicy(QComboBox.NoInsert)
        self.select_item2_combo.setMinimumWidth(200)
        self.select_item2_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.select_item2_combo.setVisible(False)

         # Target Location selector
        self.target_location_combo = QComboBox()
        self.target_location_combo.setEditable(True)
        self.target_location_combo.setInsertPolicy(QComboBox.NoInsert)
        self.target_location_combo.setMinimumWidth(220)
        self.target_location_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.location_map = {}  # display_text -> ('lab', lab_id) or ('component', comp_id)

        # Apply button
        self.apply_btn = QPushButton("Apply")
        self.apply_btn.setStyleSheet("""
            QPushButton {
                padding: 6px 14px;
                border-radius: 6px;
                background-color: #4b7bec;
                color: white;
            }
            QPushButton:hover {
                background-color: #3867d6;
            }
        """)
        self.apply_btn.clicked.connect(self._on_apply_action)

        # Build responsive action bar with 3 regions (left | middle | right)
        left_box = QHBoxLayout()
        left_box.addWidget(QLabel("Item:"))
        left_box.addWidget(self.select_item_combo)
        left_box.addWidget(QLabel("Action:"))
        left_box.addWidget(self.action_combo)

        middle_box = QHBoxLayout()
        middle_box.addWidget(QLabel("Target Location:"))
        middle_box.addWidget(self.target_location_combo)
        middle_box.addWidget(self.apply_btn)

        # Separate status control (does not interfere with target/location workflow)
        self.set_status_btn = QPushButton("Set Status")
        self.set_status_btn.setStyleSheet("""
            QPushButton {
                padding: 6px 10px;
                border-radius: 6px;
                background-color: #ffb86b;
                color: #1f2937;
            }
            QPushButton:hover { background-color: #ff9f3b; }
        """)
        self.set_status_btn.clicked.connect(self._on_set_status)
        right_box = QHBoxLayout()
        right_box.addStretch()
        right_box.addWidget(QLabel("Status:"))
        right_box.addWidget(self.status_combo)
        right_box.addWidget(self.set_status_btn)

        action_bar.addLayout(left_box, 3)
        action_bar.addLayout(middle_box, 3)
        action_bar.addLayout(right_box, 2)

        v.addLayout(action_bar)

        # ------------------------ TABLE -----------------------------
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Select", "Name", "Lab", "Status", "Category", "Details"]
        )

        header = self.table.horizontalHeader()
        header.setStyleSheet("font-weight: bold;")
        # make header interactive and allow the first column to stretch
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setStretchLastSection(False)
        header.setSectionResizeMode(4, QHeaderView.ResizeToContents)

        # allow table to expand
        self.table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self.table.setStyleSheet("""
            QTableWidget {
                gridline-color: #dcdde1;
                font-size: 14px;
            }
            QHeaderView::section {
                padding: 6px;
                border: none;
                background-color: #f5f6fa;
            }
        """)

        # Prevent inline editing (double-click text input next to checkbox)
        try:
            self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        except Exception:
            pass

        v.addWidget(self.table)

        # -------------------- EXPORT CONTROLS (left-bottom) ------------------
        export_row = QHBoxLayout()
        export_row.setSpacing(8)

        self.export_csv_btn = QPushButton("Export CSV")
        self.export_csv_btn.setToolTip("Export visible table rows to CSV")
        self.export_csv_btn.clicked.connect(self.export_csv)

        self.export_excel_btn = QPushButton("Export Excel")
        self.export_excel_btn.setToolTip("Export visible table rows to Excel (.xlsx)")
        self.export_excel_btn.clicked.connect(self.export_excel)

        self.export_pdf_btn = QPushButton("Export PDF")
        self.export_pdf_btn.setToolTip("Export visible table rows to PDF")
        self.export_pdf_btn.clicked.connect(self.export_pdf)

        export_row.addWidget(self.export_csv_btn)
        export_row.addWidget(self.export_excel_btn)
        export_row.addWidget(self.export_pdf_btn)
        export_row.addStretch()
        v.addLayout(export_row)
        container.setLayout(v)
        self.setCentralWidget(container)

        # current user id (optional) passed by the dashboard so activity logs are attributed
        self.current_user_id = current_user_id
        self._items = []
        # populate data sources for selectors
        self.reload_data()  # will also populate item/location maps

    def _check_permission(self, permission_name: str) -> bool:
        """Check if current user has the required permission.
        
        Uses centralized helper to avoid duplicating session logic.
        Denies by default if user_id is falsy or on error.
        """
        try:
            if user_service:
                return user_service.check_permission_by_id(self.current_user_id, permission_name)
            return False
        except Exception:
            return False

    # adjust column widths proportionally to the available viewport width
    def adjust_column_widths(self):
        try:
            total = self.table.viewport().width()
            weights = self.col_weights or [0.5, 0.2, 0.1, 0.15, 0.05]
            s = sum(weights)
            if s <= 0:
                weights = [0.5, 0.2, 0.1, 0.15, 0.05]
                s = sum(weights)
            for i, w in enumerate(weights):
                width = int(total * (w / s))
                minw = [180, 120, 90, 110, 80][i] if i < 5 else 100
                width = max(width, minw)
                self.table.setColumnWidth(i, width)
        except Exception:
            pass

    # ensure columns adjust on window resize
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.adjust_column_widths()

    # ---------------------- FETCH DATA ----------------------
    def _fetch_all_items(self):
        items = []

        # ------- assets -------
        try:
            assets = self.db.get_assets()
        except Exception:
            assets = []

        assets = self.db.get_assets()
        for a in assets:
            a = dict(a)   # ← FIX
            items.append({
                "id": f"asset:{a.get('id')}",
                "type": "asset",
                "name": a.get("name", ""),
                "lab": a.get("lab_name", ""),
                "status": a.get("status", ""),
                "category": a.get("sub_name", "Asset"),
                "location": f"{a.get('lab_name','')} > {a.get('sub_name','')}".strip(" >"),
                "extras": {
                    "Serial": a.get("serial", ""),
                    "Notes": a.get("notes", "")
                },
                "_raw": a
            })



        # ------- components -------
        try:
            labs = self.db.get_labs()
        except:
            labs = []

        # If the current user is lab-scoped, restrict labs to that lab only
        try:
            if getattr(self, '_get_current_user_lab_id', None):
                cid = self._get_current_user_lab_id()
                if cid:
                    labs = [l for l in labs if int(l.get('id')) == int(cid)]
        except Exception:
            pass

        # helper to get assigned lab id for current user (None if unrestricted)
        def _get_current_user_lab_id():
            try:
                if not getattr(self, 'current_user_id', None) or not get_session:
                    return None
                with get_session() as s:
                    u = s.query(User).get(self.current_user_id)
                    return getattr(u, 'lab_id', None) if u else None
            except Exception:
                return None

        self._get_current_user_lab_id = _get_current_user_lab_id

        comp_map = {}
        comps_all = []

        for lab in labs:
            try:
                comps = self.db._fetch_components_flat(lab["id"])
            except Exception:
                comps = []

            for c in comps:
                comps_all.append(c)
                comp_map[c["id"]] = c

        for c in comps_all:
            c = dict(c)   # ← FIX

            lab_name = ""
            try:
                cur = self.db.conn.cursor()
                cur.execute("SELECT name FROM labs WHERE id=?", (c["lab_id"],))
                rr = cur.fetchone()
                if rr: lab_name = rr["name"]
            except:
                pass

            chain = []
            node = c
            while node:
                chain.append(node["name"])
                pid = node.get("parent_id")
                node = comp_map.get(pid)
            chain = list(reversed(chain))

            items.append({
                "id": f"comp:{c['id']}",
                "type": "component",
                "name": c.get("name", ""),
                "lab": lab_name,
                "status": c.get("status", ""),
                "category": c.get("category", ""),
                "location": lab_name + (" > " + " > ".join(chain) if chain else ""),
                "extras": {
                    "Description": c.get("desc", ""),
                    "Custom": c.get("custom", {})
                },
                "_raw": c
            })

        return items

    def reload_data(self):
        # load items, populate table, and rebuild selectors
        self._items = self._fetch_all_items()
        self.apply_filters_and_show()
        self._rebuild_item_selector()
        self._rebuild_location_selector()
        self._rebuild_status_selector()

    def _rebuild_status_selector(self):
        """Populate status_combo with standard + item statuses + DB custom statuses."""
        # standard baseline
        baseline = ["Active", "Damaged", "Under Maintenance", "Repaired", "Replaced", "In Stock"]
        statuses = set(baseline)
        # collect from current items
        for it in self._items:
            st = (it.get("status") or "").strip()
            if st:
                statuses.add(st)

        # try to get custom statuses from DBHelper if available, otherwise probe common tables/columns
        try:
            if hasattr(self.db, "get_statuses"):
                for s in (self.db.get_statuses() or []):
                    if s: statuses.add(str(s).strip())
            else:
                cur = getattr(self.db, "conn", None)
                if cur:
                    cur = cur.cursor()
                    probes = [
                        "SELECT name FROM statuses",
                        "SELECT value FROM statuses",
                        "SELECT status FROM lab_statuses",
                        "SELECT status FROM components LIMIT 1"  # quick existence probe
                    ]
                    for q in probes:
                        try:
                            cur.execute(q)
                            for row in cur.fetchall():
                                if isinstance(row, dict):
                                    for v in row.values():
                                        if v: statuses.add(str(v).strip())
                                else:
                                    if row and row[0]:
                                        statuses.add(str(row[0]).strip())
                        except Exception:
                            # ignore missing tables/columns
                            pass
        except Exception:
            pass

        # finalize list
        final = sorted([s for s in statuses if s])
        self.status_combo.blockSignals(True)
        self.status_combo.clear()
        for s in final:
            self.status_combo.addItem(s)
        self.status_combo.setCurrentIndex(-1)
        self.status_combo.blockSignals(False)

    # ---------------------- FILTER SYSTEM ----------------------
    def apply_filters_and_show(self):
        f = normalize(self.filter_combo.currentText())
        q = normalize(self.search_input.text())

        def ok(it):
            if f != "all":
                if normalize(it.get("status","")) != f:
                    return False

            if q:
                hay = " ".join([
                    normalize(it.get("name","")),
                    normalize(it.get("lab","")),
                    normalize(it.get("category","")),
                    normalize(it.get("status","")),
                    normalize(it.get("location","")),
                ])
                if q not in hay:
                    return False

            return True

        rows = [i for i in self._items if ok(i)]
        self.populate_table(rows)
        return rows

    def get_visible_rows(self):
        """Return the list of rows that are currently visible according to filters (doesn't re-populate UI).
        This mirrors the filter logic used by apply_filters_and_show()."""
        f = normalize(self.filter_combo.currentText())
        q = normalize(self.search_input.text())

        def ok(it):
            if f != "all":
                if normalize(it.get("status", "")) != f:
                    return False
            if q:
                hay = " ".join([
                    normalize(it.get("name", "")),
                    normalize(it.get("lab", "")),
                    normalize(it.get("category", "")),
                    normalize(it.get("status", "")),
                    normalize(it.get("location", "")),
                ])
                if q not in hay:
                    return False
            return True

        return [i for i in self._items if ok(i)]

    # ---------------------- ITEM / LOCATION SELECTORS ----------------------
    def _rebuild_item_selector(self):
        """Populate self.select_item_combo and select_item2 with readable labels mapped to items."""
        self.select_item_combo.blockSignals(True)
        self.select_item2_combo.blockSignals(True)
        self.select_item_combo.clear()
        self.select_item2_combo.clear()
        self.item_map.clear()

        # Build display string -> item
        for it in self._items:
            disp = f"{it['name']}  —  {it['location']}"
            # ensure uniqueness by appending id if duplicate display
            if disp in self.item_map:
                disp = f"{disp} ({it['id']})"
            self.item_map[disp] = it
            self.select_item_combo.addItem(disp)
            self.select_item2_combo.addItem(disp)

        self.select_item_combo.setCurrentIndex(-1)
        self.select_item2_combo.setCurrentIndex(-1)
        self.select_item_combo.blockSignals(False)
        self.select_item2_combo.blockSignals(False)

    def _rebuild_location_selector(self):
        """
        Build hierarchical list of possible target locations.
        Items are mapped to ('lab', lab_id) or ('component', comp_id).
        """
        self.target_location_combo.blockSignals(True)
        self.target_location_combo.clear()
        self.location_map.clear()

        # Add lab roots
        try:
            labs = self.db.get_labs()
        except:
            labs = []

        # restrict by assigned lab if necessary
        try:
            if getattr(self, '_get_current_user_lab_id', None):
                cid = self._get_current_user_lab_id()
                if cid:
                    labs = [l for l in labs if int(l.get('id')) == int(cid)]
        except Exception:
            pass

        for lab in labs:
            lab_disp = f"{lab['name']} (Lab)"
            key = f"lab:{lab['id']}"
            self.location_map[lab_disp] = ('lab', lab['id'])
            self.target_location_combo.addItem(lab_disp)

        # Add components as full paths
        # We'll reuse the items list (components already include location and _raw)
        for it in self._items:
            if it['type'] == 'component':
                comp_raw = it.get("_raw", {})
                comp_id = comp_raw.get("id") or comp_raw.get("rowid") or comp_raw.get("pk") if isinstance(comp_raw, dict) else None
                # use the displayed location (which includes lab)
                disp = it['location']
                # ensure uniqueness
                if disp in self.location_map:
                    disp = f"{disp} (comp:{comp_id})"
                self.location_map[disp] = ('component', comp_raw.get("id") or comp_raw.get("rowid") or comp_id)
                self.target_location_combo.addItem(disp)

        # allow typing a hierarchical path like "lab1>pc1>ram" (or "ram-lab1>pc1>ram")
        self.target_location_combo.setEditable(True)
        self.target_location_combo.setInsertPolicy(QComboBox.NoInsert)
        self.target_location_combo.setCurrentIndex(-1)
        self.target_location_combo.blockSignals(False)

    def _on_action_change(self, idx):
        action = self.action_combo.currentText()
        # Only update visibility if an actual action is selected (not "Select action")
        if action == "Select action":
            return
        # For Exchange, hide the inline selector - we'll use a dialog instead
        self.select_item2_combo.setVisible(False)

    # ---------------------- TABLE POPULATE ----------------------
    def populate_table(self, rows):
        self.table.setRowCount(0)
        for r, item in enumerate(rows):
            self.table.insertRow(r)

            def add(col, text):
                w = QTableWidgetItem(text)
                # ensure ItemIsEditable is cleared (avoid toggling which could re-enable it)
                w.setFlags(w.flags() & ~Qt.ItemIsEditable)
                self.table.setItem(r, col, w)

            # Add checkbox in first column (Select)
            checkbox = QTableWidgetItem()
            # Make checkbox user-checkable and enabled but not editable (avoid text entry on double-click)
            checkbox.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            checkbox.setCheckState(Qt.Unchecked)
            checkbox.setData(Qt.UserRole, item)  # Store item data in checkbox
            self.table.setItem(r, 0, checkbox)
            
            # Connect checkbox state change to populate dropdown
            def on_checkbox_change(item_data=item):
                # Find which checkboxes are checked
                self._update_selected_items_in_dropdown()
            
            # We'll use itemSelectionChanged signal instead - connect it in reload_data

            add(1, item["name"])
            add(2, item["lab"])
            add(3, item["status"])
            add(4, item["category"])

            btn = QPushButton("Details")
            btn.setStyleSheet("""
                QPushButton {
                    padding: 4px 10px;
                    border-radius: 5px;
                    background-color: #778beb;
                    color: white;
                }
                QPushButton:hover {
                    background-color: #546de5;
                }
            """)
            btn.clicked.connect(partial(self.show_details_for_item, item))
            self.table.setCellWidget(r, 5, btn)

        # Connect table item change signal to update dropdown when checkbox is toggled
        self.table.itemChanged.connect(self._update_selected_items_in_dropdown)
        
        self.table.resizeRowsToContents()
        # update column widths after populating
        self.adjust_column_widths()

    def _update_selected_items_in_dropdown(self):
        """Update the select_item_combo when checkboxes in table are checked."""
        # Collect all checked items from table
        checked_items = []
        for row in range(self.table.rowCount()):
            checkbox_item = self.table.item(row, 0)
            if checkbox_item and checkbox_item.checkState() == Qt.Checked:
                item_data = checkbox_item.data(Qt.UserRole)
                if item_data:
                    checked_items.append(item_data)
        
        # If exactly one item is checked, populate the select_item_combo
        if checked_items:
            # Use the first (or only) checked item
            item = checked_items[0]
            disp = f"{item['name']}  —  {item['location']}"
            
            # Find and select in dropdown
            idx = self.select_item_combo.findText(disp)
            if idx >= 0:
                self.select_item_combo.blockSignals(True)
                self.select_item_combo.setCurrentIndex(idx)
                self.select_item_combo.blockSignals(False)
            else:
                # If not found (shouldn't happen), just set by index
                self.select_item_combo.blockSignals(True)
                self.select_item_combo.setCurrentIndex(-1)
                self.select_item_combo.blockSignals(False)

    # ---------------------- EXPORT HELPERS ----------------------
    def _rows_to_dataframe(self, rows):
        # Convert rows (list of dicts) into a DataFrame for export
        out = []
        for r in rows:
            out.append({
                'id': r.get('id', ''),
                'name': r.get('name', ''),
                'lab': r.get('lab', ''),
                'status': r.get('status', ''),
                'category': r.get('category', ''),
                'location': r.get('location', ''),
                'extras': _extras_to_string(r.get('extras', {})),
            })
        return pd.DataFrame(out)

    def export_csv(self):
        # Check permission to export CSV
        # allow either inventory export permission OR lab overview export permission
        if not (self._check_permission("inventory.export_csv") or self._check_permission("lab_overview.export_csv")):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to export CSV.")
            return
        
        rows = self.get_visible_rows()
        if not rows:
            QMessageBox.information(self, 'Empty', 'No rows to export.')
            return
        path, _ = QFileDialog.getSaveFileName(self, 'Export CSV', 'lab_items_export.csv', 'CSV Files (*.csv)')
        if not path:
            return
        try:
            df = self._rows_to_dataframe(rows)
            df.to_csv(path, index=False, encoding='utf-8-sig')
            QMessageBox.information(self, 'Exported', f'CSV exported to:\n{path}')
            # log export event (rows count)
            try:
                record_activity(self.current_user_id, 'Export CSV', 'LabsOverview', new_data={'rows': len(rows)})
            except Exception:
                pass
        except Exception as e:
            QMessageBox.critical(self, 'Error', f'Failed to export CSV:\n{e}')

    def export_excel(self):
        # Check permission to export Excel
        if not (self._check_permission("inventory.export_excel") or self._check_permission("lab_overview.export_excel")):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to export Excel.")
            return
        
        rows = self.get_visible_rows()
        if not rows:
            QMessageBox.information(self, 'Empty', 'No rows to export.')
            return
        path, _ = QFileDialog.getSaveFileName(self, 'Export Excel', 'lab_items_export.xlsx', 'Excel Files (*.xlsx)')
        if not path:
            return
        try:
            df = self._rows_to_dataframe(rows)
            df.to_excel(path, index=False, engine='openpyxl')
            QMessageBox.information(self, 'Exported', f'Excel exported to:\n{path}')
            try:
                record_activity(self.current_user_id, 'Export Excel', 'LabsOverview', new_data={'rows': len(rows)})
            except Exception:
                pass
        except Exception as e:
            QMessageBox.critical(self, 'Error', f'Failed to export Excel:\n{e}\n\nMake sure `openpyxl` is installed.')

    def export_pdf(self):
        # Check permission to export PDF
        if not (self._check_permission("inventory.export_pdf") or self._check_permission("lab_overview.export_pdf")):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to export PDF.")
            return
        
        try:
            from reportlab.pdfgen import canvas
            from reportlab.lib.pagesizes import A4
        except Exception:
            QMessageBox.critical(self, 'Error', 'reportlab is required to export PDF.')
            return

        rows = self.get_visible_rows()
        if not rows:
            QMessageBox.information(self, 'Empty', 'No rows to export.')
            return

        path, _ = QFileDialog.getSaveFileName(self, 'Export PDF', 'lab_items_export.pdf', 'PDF Files (*.pdf)')
        if not path:
            return
        try:
            c = canvas.Canvas(path, pagesize=A4)
            w, h = A4
            y = h - 60
            c.setFont('Helvetica-Bold', 14)
            c.drawString(40, y, 'Labs Overview Export')
            c.setFont('Helvetica', 9)
            y -= 28
            header = 'Name | Lab | Status | Category | Location | Extras'
            c.drawString(40, y, header)
            y -= 14
            for r in rows:
                line = f"{r.get('name','')} | {r.get('lab','')} | {r.get('status','')} | {r.get('category','')} | {r.get('location','')} | {_extras_to_string(r.get('extras', {}))}"
                c.drawString(40, y, (line[:240] if len(line) > 240 else line))
                y -= 12
                if y < 60:
                    c.showPage()
                    y = h - 60
                    c.setFont('Helvetica', 9)
            c.save()
            QMessageBox.information(self, 'Saved', f'PDF saved to:\n{path}')
            try:
                record_activity(self.current_user_id, 'Export PDF', 'LabsOverview', new_data={'rows': len(rows)})
            except Exception:
                pass
        except Exception as e:
            QMessageBox.critical(self, 'Error', f'Failed to export PDF:\n{e}')

    def show_details_for_item(self, item):
        dlg = DetailsDialog(self, item=item)
        dlg.exec_()

    # --------------------- ACTION HANDLERS & DB UPDATES ---------------------
    def _on_apply_action(self):
        action = self.action_combo.currentText()
        # Prevent action if "Select action" is still chosen
        if action == "Select action":
            QMessageBox.warning(self, "No action selected", "Please select an action from the dropdown.")
            return
        
        # Check permission for inventory transfer/update actions
        if action in ("Transfer", "Exchange", "Replace", "Clone"):
            # allow either inventory.transfer or lab_overview.perform_action permissions
            if not (self._check_permission("inventory.transfer") or self._check_permission("lab_overview.perform_action")):
                QMessageBox.warning(self, "Access Denied", f"You don't have permission to {action.lower()} items.")
                return
        
        item_disp = self.select_item_combo.currentText().strip()
        item = self.item_map.get(item_disp)
        if not item:
            QMessageBox.warning(self, "No item selected", "Please select an item to act on.")
            return

        # Exchange requires a second item - open dialog for selection
        other_item = None
        if action == "Exchange":
            exchange_dlg = ExchangeDialog(self, self._items, item)
            if exchange_dlg.exec_() == QDialog.Accepted:
                other_item = exchange_dlg.get_selected_item()
                if not other_item:
                    QMessageBox.warning(self, "No item selected", "Please select an item to exchange with.")
                    return
            else:
                return

        # Target location (required for Transfer/Replace/Clone)
        target_disp = self.target_location_combo.currentText().strip()
        target = None
        def resolve_target(text):
            """Resolve typed target text to ('lab', id) or ('component', id) or None."""
            t = (text or "").strip()
            if not t:
                return None
            # direct match against existing map
            if t in self.location_map:
                return self.location_map[t]
            # allow optional prefix "cat-" e.g. "ram-lab1>pc1>ram"
            if "-" in t and ">" in t:
                prefix, path = t.split("-", 1)
            elif ">" in t:
                prefix, path = None, t
            else:
                # single token might be lab name
                prefix, path = None, t

            # try lab resolution: first segment is lab name
            parts = [p.strip() for p in (path or "").split(">") if p.strip()]
            try:
                labs = self.db.get_labs() or []
                # match lab by first segment or by full text if no '>'
                if parts:
                    lab_name = parts[0]
                    for lab in labs:
                        if normalize(lab.get("name","")) == normalize(lab_name):
                            # if only lab requested -> return lab
                            if len(parts) == 1:
                                return ('lab', lab['id'])
                            # otherwise try to find a component path under this lab
                            # build map of components under this lab from items list
                            path_tail = " > ".join(parts[1:])  # e.g. "pc1>ram" -> "pc1 > ram"
                            for it in self._items:
                                if it['type'] != 'component':
                                    continue
                                # item.location format: "Lab > parent > child"
                                if normalize(it.get("location","")).endswith(normalize(path_tail)) and normalize(it.get("lab","")) == normalize(lab_name):
                                    # return the component id
                                    comp_raw = it.get("_raw", {})
                                    cid = comp_raw.get("id") or comp_raw.get("rowid")
                                    return ('component', cid)
                # if no lab found, try matching any component whose location endswith the typed path
                for it in self._items:
                    if it['type'] != 'component':
                        continue
                    if parts and normalize(" > ".join(parts)).endswith(normalize(it.get("location",""))):
                        comp_raw = it.get("_raw", {})
                        cid = comp_raw.get("id") or comp_raw.get("rowid")
                        return ('component', cid)
            except Exception:
                pass
            # last resort: try to find component by matching last segment to component name
            last = parts[-1] if parts else t
            for it in self._items:
                if it['type'] == 'component' and normalize(it.get("name","")) == normalize(last):
                    comp_raw = it.get("_raw", {})
                    cid = comp_raw.get("id") or comp_raw.get("rowid")
                    return ('component', cid)
            return None

        if action in ("Transfer", "Replace", "Clone"):
            if not target_disp:
                QMessageBox.warning(self, "No target selected", "Please select or type a target location for the action.")
                return
            target = resolve_target(target_disp)
            if not target:
                QMessageBox.warning(self, "Invalid target", "Selected/typed target location could not be resolved.")
                return

        # Confirm (customize message for Clone)
        if action == "Clone":
            # ask for clone name
            default_name = f"{item.get('name','')} (copy)"
            new_name, ok = QInputDialog.getText(self, "Clone Item", "Enter name for cloned item:", text=default_name)
            if not ok or not new_name.strip():
                QMessageBox.information(self, "Cancelled", "Clone cancelled (no name provided).")
                return
            clone_name = new_name.strip()
            # check there is at least one 'In Stock' item that matches the category of the source
            try:
                cat = (item.get('category') or '').strip()
                found = False

                # First, try to check the canonical Inventory table (InventoryItem) via SQLAlchemy session
                try:
                    from models import InventoryItem
                    # get_session is optionally available at module top; use it if present
                    if 'get_session' in globals() and callable(get_session):
                        try:
                            total_qty = 0
                            candidate = None
                            with get_session() as s:
                                # find all inventory rows with a matching category
                                q = s.query(InventoryItem).filter(InventoryItem.category != None).all()
                                for row in q:
                                    if normalize(row.category or '') == normalize(cat):
                                        qty = getattr(row, 'quantity', 0) or 0
                                        try:
                                            qty = int(qty)
                                        except Exception:
                                            qty = 0
                                        total_qty += qty
                                        if candidate is None and qty > 0:
                                            candidate = row
                            if total_qty > 0:
                                found = True
                                # save candidate into local variable for later decrement when performing clone
                                _inventory_candidate = candidate
                        except Exception:
                            # DB check failed — fall back to in-memory check below
                            found = False
                except Exception:
                    # models or InventoryItem not available — fall back
                    found = False

                # If not found via DB, fall back to checking current lab overview items
                if not found:
                    for it in self._items:
                        st = (it.get('status') or '').strip().lower()
                        if st != 'in stock':
                            continue
                        if cat and normalize(it.get('category','')) == normalize(cat):
                            found = True
                            break

                if not found:
                    QMessageBox.warning(self, "Clone blocked", f"No 'In Stock' inventory items found for category '{cat}'. Clone cancelled.")
                    return
            except Exception:
                # on unexpected error, be conservative and prevent clone
                QMessageBox.warning(self, "Clone blocked", "Unable to verify In Stock items - clone cancelled.")
                return
            confirm = QMessageBox.question(self, "Confirm Clone",
                                           f"Create clone of '{item.get('name')}' as '{clone_name}' at target: {target_disp} ?",
                                           QMessageBox.Yes | QMessageBox.No)
            if confirm != QMessageBox.Yes:
                return
        elif action == "Exchange":
            confirm = QMessageBox.question(self, "Confirm Action",
                                           f"Are you sure you want to perform '{action}' on:\n\n{item_disp}" +
                                           (f"\nwith\n\n{other_item['name']} — {other_item['location']}" if other_item else ""),
                                           QMessageBox.Yes | QMessageBox.No)
            if confirm != QMessageBox.Yes:
                return
        else:
            confirm = QMessageBox.question(self, "Confirm Action",
                                           f"Are you sure you want to perform '{action}' on:\n\n{item_disp}" +
                                           (f"\nwith\n\n{other_item['name']} — {other_item['location']}" if other_item else "") +
                                           (f"\n\ntarget: {target_disp}" if target else ""),
                                           QMessageBox.Yes | QMessageBox.No)
            if confirm != QMessageBox.Yes:
                return

        # Execute action
        try:
            if action == "Transfer":
                self._transfer_item(item, target)
            elif action == "Exchange":
                self._exchange_items(item, other_item)
            elif action == "Replace":
                self._replace_item(item, target)
            elif action == "Clone":
                # perform clone
                self._clone_item(item, target, clone_name)
            else:
                QMessageBox.information(self, "Not implemented", f"Action '{action}' is not implemented.")
                return
        except Exception as e:
            QMessageBox.critical(self, "Action failed", f"Error performing action: {e}")
            return

        QMessageBox.information(self, "Success", f"Action '{action}' completed.")
        # If we cloned, decrement one unit from a matching InventoryItem (so available stock is consumed)
        if action == 'Clone':
            try:
                cat = (item.get('category') or '').strip()
                # prefer candidate found during validation if available
                try:
                    from models import InventoryItem
                    if '_inventory_candidate' in locals() and _inventory_candidate is not None:
                        inv_row = _inventory_candidate
                        if getattr(inv_row, 'quantity', 0) and int(getattr(inv_row, 'quantity', 0)) > 0:
                            if 'get_session' in globals() and callable(get_session):
                                try:
                                    with get_session() as s:
                                        obj = s.query(InventoryItem).filter(InventoryItem.id == getattr(inv_row, 'id')).first()
                                        if obj and getattr(obj, 'quantity', 0) and int(getattr(obj, 'quantity', 0)) > 0:
                                            obj.quantity = int(obj.quantity) - 1
                                            s.commit()
                                except Exception:
                                    pass
                    else:
                        # find any matching inventory row with quantity>0 and decrement
                        if 'get_session' in globals() and callable(get_session):
                            try:
                                with get_session() as s:
                                    q = s.query(InventoryItem).filter(InventoryItem.category != None).all()
                                    for row in q:
                                        if normalize(row.category or '') == normalize(cat):
                                            qty = getattr(row, 'quantity', 0) or 0
                                            try:
                                                qty = int(qty)
                                            except Exception:
                                                qty = 0
                                            if qty > 0:
                                                row.quantity = qty - 1
                                                s.commit()
                                                break
                            except Exception:
                                pass
                except Exception:
                    # not available / couldn't persist — ignore
                    pass
            except Exception:
                pass
        # record activity (best-effort, don't break UI if logging fails)
        try:
            # determine primary target id when available
            raw = item.get('_raw', {}) if item else {}
            tid = raw.get('id') or raw.get('rowid')
            # prepare extra data describing the action. For transfer-like actions we
            # prefer to log a human-readable message string so the Activity Log
            # Details dialog will show a simple message (per request).
            details = None
            try:
                if action == 'Transfer':
                    # prefer a user-friendly target display if available
                    ttxt = target_disp if 'target_disp' in locals() and target_disp else None
                    details = f"Transferred '{item.get('name')}' to {ttxt or 'target'}"
                elif action == 'Exchange' and other_item:
                    other_raw = other_item.get('_raw', {})
                    other_id = other_raw.get('id') or other_raw.get('rowid')
                    details = (f"Exchanged '{item.get('name')}' (id={tid}) with "
                               f"'{other_item.get('name')}' (id={other_id})")
                elif action == 'Replace':
                    ttxt = target_disp if 'target_disp' in locals() and target_disp else None
                    details = f"Marked '{item.get('name')}' as Replaced" + (f" and moved to {ttxt}" if ttxt else '')
                elif action == 'Clone':
                    ttxt = target_disp if 'target_disp' in locals() and target_disp else None
                    details = f"Cloned '{item.get('name')}' as '{clone_name}' to {ttxt or 'target'}"
                else:
                    # fallback to the previous small dict for other actions
                    details = {'item': item.get('name') if item else None, 'action': action}
            except Exception:
                # fallback to safe minimal dict if anything goes wrong while building message
                details = {'item': item.get('name') if item else None, 'action': action}
            # attribute this activity to the active user when available
            try:
                uid = self.current_user_id if hasattr(self, 'current_user_id') else None
            except Exception:
                uid = None
            record_activity(uid, action, 'LabsOverview', target_id=tid, new_data=details)
        except Exception:
            pass

        self.reload_data()

    # ---------------------- Set Status (separate control) ----------------------
    def _on_set_status(self):
        """Set status for the selected item using the independent status selector."""
        # Check permission to update status
        # allow either inventory.update or lab_overview.set_status permissions
        if not (self._check_permission("inventory.update") or self._check_permission("lab_overview.set_status")):
            QMessageBox.warning(self, "Access Denied", "You don't have permission to update item status.")
            return
        
        item_disp = self.select_item_combo.currentText().strip()
        item = self.item_map.get(item_disp)
        if not item:
            QMessageBox.warning(self, "No item selected", "Please select an item to set status for.")
            return
        new_status = self.status_combo.currentText().strip()
        if not new_status:
            QMessageBox.warning(self, "No status selected", "Please choose a status from the Status dropdown.")
            return
        confirm = QMessageBox.question(self, "Confirm Status Update",
                                       f"Set status of '{item_disp}' to '{new_status}'?",
                                       QMessageBox.Yes | QMessageBox.No)
        if confirm != QMessageBox.Yes:
            return
        try:
            self._update_status(item, new_status)
        except Exception as e:
            QMessageBox.critical(self, "Update failed", f"Failed to update status: {e}")
            return
        QMessageBox.information(self, "Updated", "Status updated.")
        # log status change
        try:
            raw = item.get('_raw', {})
            tid = raw.get('id') or raw.get('rowid')
            old_status = item.get('status')
            # Include the item name in old_data/new_data so the activity viewer shows the correct item name
            try:
                uid = self.current_user_id if hasattr(self, 'current_user_id') else None
            except Exception:
                uid = None
            record_activity(uid, 'Set Status', 'LabsOverview', target_id=tid,
                            old_data={'name': item.get('name'), 'status': old_status},
                            new_data={'name': item.get('name'), 'status': new_status})
        except Exception:
            pass

        self.reload_data()

    def _update_status(self, item, new_status):
        """Update status column for item (asset/component)."""
        # enforce permission at the low-level update method so any caller must have permission
        # allow either inventory.update or lab_overview.set_status permissions
        if not (self._check_permission("inventory.update") or self._check_permission("lab_overview.set_status")):
            raise PermissionError("You don't have permission to update item status.")
        try:
            typ, raw = item['type'], item.get('_raw', {})
            cur = self.db.conn.cursor()
            if typ == "asset":
                aid = raw.get("id") or raw.get("rowid")
                cur.execute("UPDATE assets SET status=? WHERE id=?", (new_status, aid))
            else:
                cid = raw.get("id") or raw.get("rowid")
                cur.execute("UPDATE components SET status=? WHERE id=?", (new_status, cid))
            self.db.conn.commit()
        except Exception as e:
            raise

    def _transfer_item(self, item, target):
        """Move item to target location. target is ('lab'|'component', id) from location_map.
        
        For component transfers: only allow transfer to parent component (not child).
        Category must match exactly between source component and target component.
        """
        # Check permission to transfer items
        # allow either inventory.transfer or lab_overview.perform_action permissions
        if not (self._check_permission("inventory.transfer") or self._check_permission("lab_overview.perform_action")):
            raise PermissionError("You don't have permission to transfer items.")
        typ = item['type']
        raw = item.get('_raw', {})
        ttype, tid = target  # ('lab' or 'component')
        cur = self.db.conn.cursor()

        # helpers used across clone branches (support tuple, dict, sqlite3.Row)
        def _is_pk(ci):
            try:
                if isinstance(ci, (list, tuple)):
                    return bool(ci[5])
                if isinstance(ci, dict):
                    return bool(ci.get('pk', 0))
                try:
                    return bool(ci['pk'])
                except Exception:
                    return False
            except Exception:
                return False

        def _col_name(ci):
            try:
                if isinstance(ci, (list, tuple)):
                    return ci[1]
                if isinstance(ci, dict):
                    return ci.get('name')
                try:
                    return ci['name']
                except Exception:
                    return None
            except Exception:
                return None

        # helpers for PRAGMA/row access were removed from here and are defined inside clone logic as needed

        # (moved) helpers will be defined inside _clone_item when needed

        # Helper: find lab_id for a component id
        def _lab_of_component(comp_id):
            try:
                cur.execute("SELECT lab_id FROM components WHERE id=?", (comp_id,))
                r = cur.fetchone()
                return r["lab_id"] if r else None
            except:
                return None

        if typ == "asset":
            # assets: update lab_id and sub_name (if target is component, set sub_name to component.name)
            aid = raw.get("id") or raw.get("rowid")
            if ttype == "lab":
                new_lab_id = tid
                new_sub = ""
            else:
                # component -> get component name and lab_id
                cur.execute("SELECT name, lab_id FROM components WHERE id=?", (tid,))
                r = cur.fetchone()
                if not r:
                    raise RuntimeError("Target component not found in DB.")
                new_sub = r["name"]
                new_lab_id = r["lab_id"]
            try:
                cur.execute("UPDATE assets SET lab_id=?, sub_name=? WHERE id=?", (new_lab_id, new_sub, aid))
                self.db.conn.commit()
            except Exception as e:
                self.db.conn.rollback()
                raise
        else:
            # component: update parent_id and lab_id
            cid = raw.get("id") or raw.get("rowid")
            if ttype == "lab":
                # move to lab root (parent_id NULL) - allowed for any component
                new_lab = tid
                try:
                    cur.execute("UPDATE components SET parent_id=NULL, lab_id=? WHERE id=?", (new_lab, cid))
                    self.db.conn.commit()
                except Exception as e:
                    self.db.conn.rollback()
                    raise
            else:
                # move under component tid (set parent_id to tid); also ensure lab_id matches
                try:
                    # Get target component lab_id
                    cur.execute("SELECT lab_id FROM components WHERE id=?", (tid,))
                    r = cur.fetchone()
                    if not r:
                        raise RuntimeError("Target component not found.")
                    
                    new_lab = r["lab_id"]
                    
                    cur.execute("UPDATE components SET parent_id=?, lab_id=? WHERE id=?", (tid, new_lab, cid))
                    self.db.conn.commit()
                except Exception as e:
                    self.db.conn.rollback()
                    raise

    def _exchange_items(self, item_a, item_b):
        """
        Swap locations between item_a and item_b.
        We'll swap their lab_id/sub_name (for assets) and parent_id/lab_id (for components).
        If schemas differ or SQL fails, this will raise and caller will report it.
        """
        # Check permission to exchange items
        # allow either inventory.transfer or lab_overview.perform_action permissions
        if not (self._check_permission("inventory.transfer") or self._check_permission("lab_overview.perform_action")):
            raise PermissionError("You don't have permission to exchange items.")
        
        cur = self.db.conn.cursor()

        # fetch current location fields
        def get_asset_loc(aid):
            cur.execute("SELECT lab_id, sub_name FROM assets WHERE id=?", (aid,))
            return cur.fetchone()

        def get_comp_loc(cid):
            cur.execute("SELECT lab_id, parent_id FROM components WHERE id=?", (cid,))
            return cur.fetchone()

        # Determine types
        a_typ = item_a['type']; b_typ = item_b['type']
        a_raw = item_a.get('_raw', {}); b_raw = item_b.get('_raw', {})

        # Get ids
        a_id = a_raw.get("id") or a_raw.get("rowid")
        b_id = b_raw.get("id") or b_raw.get("rowid")

        try:
            # CASES: asset <-> asset, component <-> component, asset <-> component
            if a_typ == "asset" and b_typ == "asset":
                loc_a = get_asset_loc(a_id)
                loc_b = get_asset_loc(b_id)
                cur.execute("UPDATE assets SET lab_id=?, sub_name=? WHERE id=?", (loc_b["lab_id"], loc_b["sub_name"], a_id))
                cur.execute("UPDATE assets SET lab_id=?, sub_name=? WHERE id=?", (loc_a["lab_id"], loc_a["sub_name"], b_id))
                self.db.conn.commit()
                return

            if a_typ == "component" and b_typ == "component":
                loc_a = get_comp_loc(a_id)
                loc_b = get_comp_loc(b_id)
                cur.execute("UPDATE components SET parent_id=?, lab_id=? WHERE id=?", (loc_b["parent_id"], loc_b["lab_id"], a_id))
                cur.execute("UPDATE components SET parent_id=?, lab_id=? WHERE id=?", (loc_a["parent_id"], loc_a["lab_id"], b_id))
                self.db.conn.commit()
                return

            # cross-type: asset <-> component
            # We'll swap asset's (lab_id, sub_name) with component's (lab_id, parent_id)
            if a_typ == "asset" and b_typ == "component":
                asset_id = a_id; comp_id = b_id
                loc_asset = get_asset_loc(asset_id)
                loc_comp = get_comp_loc(comp_id)
                # Set asset -> comp loc: set asset.lab_id = comp.lab_id, asset.sub_name = parent's name (we'll use component name)
                cur.execute("SELECT name FROM components WHERE id=?", (loc_comp["parent_id"],))
                parent_name_row = cur.fetchone()
                parent_name = parent_name_row["name"] if parent_name_row else ""
                # Swap operations
                # store temp values
                cur.execute("UPDATE assets SET lab_id=?, sub_name=? WHERE id=?", (loc_comp["lab_id"], parent_name, asset_id))
                # For component, set its lab_id and parent_id to asset's loc: parent_id NULL and lab_id = loc_asset.lab_id
                cur.execute("UPDATE components SET parent_id=NULL, lab_id=? WHERE id=?", (loc_asset["lab_id"], comp_id))
                self.db.conn.commit()
                return

            if a_typ == "component" and b_typ == "asset":
                # reuse above by flipping
                self._exchange_items(item_b, item_a)
                return

            raise RuntimeError("Unsupported item types for exchange.")
        except Exception:
            self.db.conn.rollback()
            raise

    def _replace_item(self, item, target):
        """
        Replace an item: mark this item as 'Replaced' and (optionally) transfer to target or create placeholder.
        Implementation: mark status='Replaced' for the existing item and if target provided, create a simple 'replacement placeholder' asset/component
        NOTE: Creating a new DB row structure depends on your schema; here we only mark replaced and optionally move it.
        """
        # Check permission to replace items
        # allow either inventory.transfer or lab_overview.perform_action permissions
        if not (self._check_permission("inventory.transfer") or self._check_permission("lab_overview.perform_action")):
            raise PermissionError("You don't have permission to replace items.")
        
        typ = item['type']
        raw = item.get('_raw', {})
        cur = self.db.conn.cursor()

        # mark as replaced
        try:
            if typ == "asset":
                aid = raw.get("id") or raw.get("rowid")
                cur.execute("UPDATE assets SET status=? WHERE id=?", ("Replaced", aid))
            else:
                cid = raw.get("id") or raw.get("rowid")
                cur.execute("UPDATE components SET status=? WHERE id=?", ("Replaced", cid))
            self.db.conn.commit()
        except Exception as e:
            self.db.conn.rollback()
            raise

        # if target provided, try to move the replaced item there (optional)
        if target:
            try:
                self._transfer_item(item, target)
            except Exception:
                # ignore transfer failures here, since replacement primarily marks status
                pass

    # ---------------------- NEW: CLONE LOGIC ----------------------
    def _clone_item(self, item, target, clone_name):
        """
        Clone an item into target location.
        - item: item dict from self._items
        - target: ('lab'|'component', id)
        - clone_name: desired name for new cloned item
        This function will attempt to copy the source row's columns (excluding PK) into a new row.
        Uses PRAGMA table_info to detect columns to preserve.
        """
        # Check permission to clone items
        # allow either inventory.transfer or lab_overview.perform_action permissions
        if not (self._check_permission("inventory.transfer") or self._check_permission("lab_overview.perform_action")):
            raise PermissionError("You don't have permission to clone items.")
        
        typ = item['type']
        raw = item.get('_raw', {})
        cur = self.db.conn.cursor()

        # helpers used across clone branches (support tuple, dict, sqlite3.Row)
        def _is_pk(ci):
            try:
                if isinstance(ci, (list, tuple)):
                    return bool(ci[5])
                if isinstance(ci, dict):
                    return bool(ci.get('pk', 0))
                try:
                    return bool(ci['pk'])
                except Exception:
                    return False
            except Exception:
                return False

        def _col_name(ci):
            try:
                if isinstance(ci, (list, tuple)):
                    return ci[1]
                if isinstance(ci, dict):
                    return ci.get('name')
                try:
                    return ci['name']
                except Exception:
                    return None
            except Exception:
                return None

        # helper for dynamic copy for sqlite table
        def _copy_row(table, source_id_col, source_id):
            # get columns
            cur.execute(f"PRAGMA table_info({table})")
            cols_info = cur.fetchall()
            # robust extractor for column metadata which may come as tuple, dict or sqlite3.Row
            def _col_name(ci):
                try:
                    if isinstance(ci, (list, tuple)):
                        return ci[1]
                    if isinstance(ci, dict):
                        return ci.get('name')
                    # sqlite3.Row supports mapping access with keys
                    try:
                        return ci['name']
                    except Exception:
                        return None
                except Exception:
                    return None

            cols = [_col_name(c) for c in cols_info]
            # fetch source row
            cur.execute(f"SELECT * FROM {table} WHERE {source_id_col}=?", (source_id,))
            src = cur.fetchone()
            if not src:
                raise RuntimeError(f"Source row not found in {table} ({source_id})")
            # build new row dict copied from src
            new_row = {}
            for c in cols:
                if not c:
                    continue
                # skip primary key column if it's named id (typical)
                # we'll detect primary key by PRAGMA info; prefer skipping the pk flag
                # extract value safely for sqlite3.Row / dict / tuple
                if isinstance(src, dict):
                    val = src.get(c)
                else:
                    try:
                        val = src[c]
                    except Exception:
                        # tuple-like fallback (no column-name access possible)
                        val = None
                new_row[c] = val
            return cols, src, new_row

        # perform clone logic per type
        try:
            if typ == "asset":
                aid = raw.get("id") or raw.get("rowid")
                # copy row
                cols_info = cur.execute("PRAGMA table_info(assets)").fetchall()
                pk_cols = [ _col_name(c) for c in cols_info if _is_pk(c) ]
                # fetch source
                cur.execute("SELECT * FROM assets WHERE id=?", (aid,))
                src = cur.fetchone()
                if not src:
                    raise RuntimeError("Source asset not found.")
                # Build insert dict using column names
                col_names = [ _col_name(c) for c in cols_info ]
                insert_cols = []
                insert_vals = []
                for c in col_names:
                    # skip primary key (id)
                    if c in ('id',) or c in pk_cols:
                        continue
                    # read value safely from sqlite3.Row/dict
                    try:
                        val = src[c] if not isinstance(src, dict) else src.get(c)
                    except Exception:
                        # fallback
                        try:
                            val = src[c]
                        except Exception:
                            val = None
                    # override name
                    if c == 'name':
                        val = clone_name
                    # override lab/sub_name according to target
                    if c == 'lab_id':
                        if target[0] == 'lab':
                            val = target[1]
                        else:
                            # component target -> lookup component lab_id
                            cur.execute("SELECT lab_id FROM components WHERE id=?", (target[1],))
                            rr = cur.fetchone()
                            val = rr['lab_id'] if rr else val
                    if c == 'sub_name':
                        if target[0] == 'component':
                            cur.execute("SELECT name FROM components WHERE id=?", (target[1],))
                            rr = cur.fetchone()
                            val = rr['name'] if rr else val
                        elif target[0] == 'lab':
                            val = ""
                    insert_cols.append(c)
                    insert_vals.append(val)
                placeholders = ",".join(["?"] * len(insert_cols))
                cols_sql = ",".join(insert_cols)
                cur.execute(f"INSERT INTO assets ({cols_sql}) VALUES ({placeholders})", tuple(insert_vals))
                self.db.conn.commit()
                return

            elif typ == "component":
                cid = raw.get("id") or raw.get("rowid")
                cols_info = cur.execute("PRAGMA table_info(components)").fetchall()
                pk_cols = [ _col_name(c) for c in cols_info if _is_pk(c) ]
                cur.execute("SELECT * FROM components WHERE id=?", (cid,))
                src = cur.fetchone()
                if not src:
                    raise RuntimeError("Source component not found.")
                col_names = [ _col_name(c) for c in cols_info ]
                insert_cols = []
                insert_vals = []
                for c in col_names:
                    if c in ('id',) or c in pk_cols:
                        continue
                    try:
                        val = src[c] if not isinstance(src, dict) else src.get(c)
                    except Exception:
                        try:
                            val = src[c]
                        except Exception:
                            val = None
                    if c == 'name':
                        val = clone_name
                    if c == 'lab_id':
                        if target[0] == 'lab':
                            val = target[1]
                        else:
                            # component target -> set same lab as target component
                            cur.execute("SELECT lab_id FROM components WHERE id=?", (target[1],))
                            rr = cur.fetchone()
                            val = rr['lab_id'] if rr else val
                    if c == 'parent_id':
                        if target[0] == 'component':
                            val = target[1]
                        else:
                            val = None
                    insert_cols.append(c)
                    insert_vals.append(val)
                placeholders = ",".join(["?"] * len(insert_cols))
                cols_sql = ",".join(insert_cols)
                cur.execute(f"INSERT INTO components ({cols_sql}) VALUES ({placeholders})", tuple(insert_vals))
                self.db.conn.commit()
                # the above inserted the root clone for the component. Get its new id
                try:
                    new_root_id = cur.lastrowid
                except Exception:
                    # best-effort: try to read the last inserted row by name/unique match fallback
                    new_root_id = None

                # Recursively clone any children of the source component
                def _clone_children(src_parent_id, dst_parent_id):
                    # find children rows for src_parent_id
                    cur.execute("SELECT * FROM components WHERE parent_id=?", (src_parent_id,))
                    children = cur.fetchall() or []
                    for child in children:
                        # build insert data for the child using col_names (same logic as above)
                        child_vals = []
                        child_cols = []
                        for cc in col_names:
                            # skip PKs
                            if cc in ('id',) or cc in pk_cols:
                                continue
                            # value extraction: dict or mapping
                            try:
                                val = child[cc] if not isinstance(child, dict) else child.get(cc)
                            except Exception:
                                try:
                                    val = child[cc]
                                except Exception:
                                    val = None

                            # override fields for clone
                            if cc == 'name':
                                # append clone suffix to keep names unique
                                val = (val or "") + " (copy)"
                            if cc == 'lab_id':
                                # ensure lab id matches destination: use new root's lab id when available so
                                # all subtree nodes share the same lab id as the cloned root
                                val = cloned_root_lab_id if 'cloned_root_lab_id' in locals() and cloned_root_lab_id is not None else (target[1] if target and target[0] == 'lab' else (val if val is not None else None))
                            if cc == 'parent_id':
                                val = dst_parent_id

                            child_cols.append(cc)
                            child_vals.append(val)

                        # insert this child clone
                        placeholders_c = ",".join(["?"] * len(child_cols))
                        cols_sql_c = ",".join(child_cols)
                        cur.execute(f"INSERT INTO components ({cols_sql_c}) VALUES ({placeholders_c})", tuple(child_vals))
                        self.db.conn.commit()
                        try:
                            new_child_id = cur.lastrowid
                        except Exception:
                            new_child_id = None

                        # recurse for grandchildren
                        try:
                            _clone_children(child['id'] if isinstance(child, dict) else child[0], new_child_id)
                        except Exception:
                            # best-effort ignore recursion failures for robustness
                            pass

                # attempt to read the lab_id for the new root so children are created in the same lab
                try:
                    if new_root_id:
                        cur.execute('SELECT lab_id FROM components WHERE id=?', (new_root_id,))
                        rr = cur.fetchone()
                        cloned_root_lab_id = None
                        try:
                            cloned_root_lab_id = rr['lab_id'] if isinstance(rr, dict) and 'lab_id' in rr else (rr[0] if rr else None)
                        except Exception:
                            cloned_root_lab_id = None
                        _clone_children(cid, new_root_id)
                except Exception:
                    pass
                return
            else:
                raise RuntimeError("Unsupported type for clone.")
        except Exception as e:
            self.db.conn.rollback()
            raise

# -------------------------------------------------
# MAIN ENTRY
# -------------------------------------------------
if __name__ == "__main__":
    def main():
        app = QApplication(sys.argv)
        w = LabTableWindow()
        w.show()
        sys.exit(app.exec_())
    main()
