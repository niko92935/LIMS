from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QLabel, QPushButton, QVBoxLayout, QHBoxLayout,
    QFrame, QProgressBar, QSizePolicy, QGraphicsDropShadowEffect, QMessageBox
)
from PyQt5.QtCore import Qt, QPropertyAnimation, QEasingCurve, QTimer, QEvent, QObject
from PyQt5.QtGui import QFont, QColor, QPainter, QPen, QBrush, QFontMetrics

# ---------- Database imports ----------
from sqlalchemy import func, inspect
from db_session import engine, SessionLocal, get_session
from models import Lab, Device, InventoryItem, User, ActivityLog  # your SQLAlchemy models
from db_helper import DBHelper, DB_FILE
from inventory import LabInventoryApp
from PyQt5.QtWidgets import QFrame, QVBoxLayout, QLabel
from labs_overview import LabTableWindow
# ---------- Setup database ----------
# Use the central engine/session so all modules share the same SQLite file
Session = SessionLocal

# Ensure tables exist before querying them.
# Try to use models.Base.metadata.create_all(engine) if Base is defined,
# otherwise fallback to creating each model's table individually (checkfirst=True).
try:
    # Prefer an explicit Base if present in models.py
    from models import Base  # type: ignore
    Base.metadata.create_all(engine)
except Exception:
    try:
        # Fallback: create tables from each model's __table__
        for m in (Lab, Device, InventoryItem, User, ActivityLog):
            if hasattr(m, "__table__"):
                m.__table__.create(bind=engine, checkfirst=True)
    except Exception as e:
        print("Warning: failed to create tables automatically:", e)

class DashboardDesign(QMainWindow):
    def __init__(self, current_user: User | None = None, current_user_id: int | None = None):
        super().__init__()
        # Keep a SQLAlchemy session for the dashboard UI
        self.session = Session()
        # Accept a current_user (SQLAlchemy User) from the login flow; if provided
        # re-query it on this dashboard's session so relationship loading works.
        # Accept either a User instance or a user id. Prefer re-querying by id
        # inside the Dashboard's session to ensure objects are attached to the
        # correct session and lazy-loading of relationships (roles/permissions)
        self.current_user = None
        try:
            uid = current_user_id if current_user_id is not None else (getattr(current_user, "id", None) if current_user is not None else None)
            if uid is not None:
                fresh = self.session.query(User).get(uid)
                if fresh:
                    self.current_user = fresh
            else:
                # if no id was passed, but a full User object without id was given, keep it
                self.current_user = current_user
        except Exception:
            # if re-query fails, leave current_user as-is (best-effort)
            pass
        self.setWindowTitle("LIMS Dashboard")
        self.resize(1300, 800)
        self.sidebar_expanded = True
        self.init_ui()
        self.apply_styles()
        # protect dynamic loading so app doesn't crash on missing schema
        try:
            self.load_status_cards()
            self.load_activity_log()
        except Exception as e:
            print("Warning: could not load status/activity (schema may be missing):", e)

        # auto-refresh status cards periodically
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setInterval(5000)  # 5 seconds
        self.refresh_timer.timeout.connect(self.load_status_cards)
        self.refresh_timer.start()

    # -------- Responsive scaling helper --------
    def apply_responsive_dashboard_scaling(self):
        """Scale card fonts, dots, and spacing based on screen size for responsive display."""
        try:
            screen = QApplication.primaryScreen()
            geo = screen.availableGeometry()
            # reference base size (typical laptop)
            base_w, base_h = 1366, 768
            scale_w = geo.width() / base_w
            scale_h = geo.height() / base_h
            scale = min(max(min(scale_w, scale_h), 0.75), 1.5)

            # scale font sizes - reduced base sizes for more compact cards
            value_size = int(round(16 * scale))
            label_size = int(round(9 * scale))
            dot_size = int(round(14 * scale))

            # apply to all status cards
            if hasattr(self, "status_cards"):
                for item in self.status_cards:
                    try:
                        card, val, label, ic, lbl = item
                        # Value font (the number)
                        val.setFont(QFont("Arial", max(12, value_size), QFont.Bold))
                        # Label font (the text)
                        lbl.setFont(QFont("Arial", max(8, label_size)))
                        # Dot icon size
                        ic.setFont(QFont("Arial", max(10, dot_size)))
                    except Exception:
                        pass
        except Exception:
            pass

    def init_ui(self):
        central = QFrame()
        main_layout = QHBoxLayout(central)
        main_layout.setContentsMargins(0,0,0,0)
        main_layout.setSpacing(0)

        # ---------------- Sidebar ----------------
        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(200)
        sb_layout = QVBoxLayout(self.sidebar)
        sb_layout.setContentsMargins(5,10,5,10)
        sb_layout.setSpacing(10)

        self.toggle_btn = QPushButton("☰")
        self.toggle_btn.setFixedSize(40,40)
        self.toggle_btn.clicked.connect(self.toggle_sidebar)
        sb_layout.addWidget(self.toggle_btn, alignment=Qt.AlignHCenter)
        sb_layout.addSpacing(10)

        self.sb_title = QLabel("LIMS")
        self.sb_title.setFont(QFont("Arial", 18, QFont.Bold))
        self.sb_title.setAlignment(Qt.AlignCenter)
        self.sb_title.setStyleSheet("color:white;")
        sb_layout.addWidget(self.sb_title)
        sb_layout.addSpacing(20)

        # Sidebar buttons
        self.buttons = []
        self.btn_texts = []
        btn_info = [
            ("🏠","Dashboard"),
            ("🔬","Labs"),
            ("📦","Inventory"),
            ("📋","Create Request"),
            ("📝","Activity Log"),
            ("⚙️","Settings"),
            ("👥","User Management")
        ]
        for icon, text in btn_info:
            btn = QPushButton(f"{icon}  {text}")
            btn.setObjectName("sidebarBtn")
            btn.setFixedHeight(48)
            btn.setStyleSheet("text-align:left; padding-left:10px;")
            sb_layout.addWidget(btn)
            self.buttons.append(btn)
            self.btn_texts.append(text)
            # make sure the User Management button is wired directly at creation time
            if text == "User Management":
                try:
                    btn.clicked.connect(lambda _, name="User Management": self.open_module(name))
                except Exception:
                    pass

        # connect some sidebar buttons to open modules
        try:
            for btn, txt in zip(self.buttons, self.btn_texts):
                if txt == "Labs":
                    btn.clicked.connect(lambda _, name="Labs": self.open_module(name))
                if txt == "Inventory":
                    btn.clicked.connect(lambda _, name="Inventory": self.open_module(name))
                if txt == "Create Request":
                    btn.clicked.connect(lambda _, name="Create Request": self.open_module(name))
                if txt == "Activity Log":
                    btn.clicked.connect(lambda _, name="Activity Log": self.open_module(name))
                if txt == "Settings":
                    btn.clicked.connect(lambda _, name="Settings": self.open_module(name))
                if txt == "User Management":
                    # hook User Management sidebar button to open the users module
                    btn.clicked.connect(lambda _, name="User Management": self.open_module(name))
        except Exception:
            pass

        sb_layout.addStretch()
        self.logout_btn = QPushButton("🚪  Logout")
        self.logout_btn.setObjectName("sidebarBtn")
        self.logout_btn.setFixedHeight(48)
        sb_layout.addWidget(self.logout_btn)
        # connect logout to the handler
        try:
            self.logout_btn.clicked.connect(self.logout)
        except Exception:
            pass

        # ---------------- Content ----------------
        self.content = QFrame()
        content_layout = QVBoxLayout(self.content)
        content_layout.setContentsMargins(16,16,16,16)
        content_layout.setSpacing(16)

        # Top header
        header = QFrame()
        header.setFixedHeight(60)
        h_layout = QHBoxLayout(header)
        self.page_title = QLabel("Dashboard")
        self.page_title.setFont(QFont("Arial", 16, QFont.Bold))
        h_layout.addWidget(self.page_title)

        # Refresh button for manual update
        refresh_btn = QPushButton("⟳ Refresh")
        refresh_btn.setFixedHeight(32)
        refresh_btn.setFixedWidth(100)
        refresh_btn.clicked.connect(self.load_status_cards)
        h_layout.addWidget(refresh_btn)

        h_layout.addStretch()

        # User info panel
        user_frame = QFrame()
        user_layout = QHBoxLayout(user_frame)
        user_layout.setContentsMargins(0,0,0,0)
        user_icon = QLabel("👤")
        user_icon.setFont(QFont("Arial", 14))

        # Show the logged-in user's name/role if available
        if getattr(self, "current_user", None):
            try:
                uname = self.current_user.full_name or self.current_user.username
            except Exception:
                uname = getattr(self.current_user, "username", "User")
            # find primary role name (if available)
            role_name = None
            try:
                role_name = self.current_user.roles[0].name if self.current_user.roles else None
            except Exception:
                role_name = None
            label_txt = f"{uname}{(' (' + role_name + ')') if role_name else ''}"
        else:
            label_txt = "Admin"

        user_label = QLabel(label_txt)
        user_label.setFont(QFont("Arial", 12))
        user_label.setStyleSheet("color:#374151; font-weight:bold;")
        user_layout.addWidget(user_icon)
        user_layout.addWidget(user_label)
        user_frame.setStyleSheet("background:#E5E7EB; border-radius:12px; padding:4px 8px;")
        h_layout.addWidget(user_frame)
        content_layout.addWidget(header)

        # ---------------- Status Cards ----------------
        self.cards_layout = QHBoxLayout()
        self.cards_layout.setSpacing(12)

        card_colors = [
            "#A7D8FF","#CDB3FF","#FFD98E","#FF9F8E",
            "#8EE6C7","#FFC3DE","#B7B7FF","#FFE08B"
        ]
        self.card_labels = [
            "Total Labs","Total Devices","Active Devices","Damaged Devices",
            "Under Maintenance","Repaired Devices","In Stock","Replaced"
        ]

        self.status_cards = []
        # Small event filter to handle hover enter/leave so we can animate shadow/background
        class _CardHoverFilter(QObject):
            def __init__(self, shadow_effect, parent=None):
                super().__init__(parent)
                self.shadow = shadow_effect

            def eventFilter(self, obj, event):
                if event.type() == QEvent.Enter:
                    # stronger shadow on hover
                    try:
                        self.shadow.setBlurRadius(20)
                        self.shadow.setOffset(0, 6)
                    except Exception:
                        pass
                    try:
                        obj.setStyleSheet(obj.property("_base_style_hover") or "")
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
                        obj.setStyleSheet(obj.property("_base_style") or "")
                    except Exception:
                        pass
                    return False
                return False

        for color, label in zip(card_colors, self.card_labels):
             card = QFrame()
             card.setObjectName("card")
             card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
             card.setMinimumHeight(80)
             card_layout = QVBoxLayout(card)
             card_layout.setContentsMargins(8,8,8,8)
             card_layout.setSpacing(3)
             ic = QLabel("●")
             ic.setObjectName("card_dot")
             ic.setStyleSheet(f"color:{color};")
             ic.setAlignment(Qt.AlignCenter)
             val = QLabel("0")
             val.setObjectName("card_value")
             val.setAlignment(Qt.AlignCenter)
             lbl = QLabel(label)
             lbl.setObjectName("card_label")
             lbl.setStyleSheet("color:#6B7280;")
             lbl.setAlignment(Qt.AlignCenter)
             lbl.setWordWrap(True)
             card_layout.addWidget(ic)
             card_layout.addWidget(val)
             card_layout.addWidget(lbl)
             self.cards_layout.addWidget(card)
             self.status_cards.append((card, val, label, ic, lbl))
             # Make cards clickable
             card.mousePressEvent = lambda e, name=label: self.open_module(name)
             # add subtle shadow effect and hover behavior
             try:
                shadow = QGraphicsDropShadowEffect(card)
                shadow.setBlurRadius(8)
                shadow.setOffset(0, 2)
                shadow.setColor(QColor(0, 0, 0, 60))
                card.setGraphicsEffect(shadow)
                # store base style so filter can toggle it (preserve existing style)
                base_style = card.styleSheet() or ""
                hover_style = base_style + f"background: rgba(245,246,255,0.95);"
                card.setProperty("_base_style", base_style)
                card.setProperty("_base_style_hover", hover_style)
                card.setCursor(Qt.PointingHandCursor)
                filt = _CardHoverFilter(shadow, self)
                card.installEventFilter(filt)
             except Exception:
                pass
        content_layout.addLayout(self.cards_layout)

        # ---------------- Main Panels ----------------
        # a frame that will host the currently embedded module (labs, inventory, etc.)
        self.module_container = QFrame()
        self.module_container.setObjectName("module_container")
        module_layout = QHBoxLayout(self.module_container)
        module_layout.setSpacing(12)

        # Replace Activity Log + Donut Chart with embedded Labs Overview (single, larger panel)
        try:
            # create and embed LabTableWindow using the canonical DB file
            from labs_overview import LabTableWindow
            # pass current user id so LabsOverview can attribute actions to the logged-in user
            try:
                uid = self.current_user.id if getattr(self, 'current_user', None) is not None else None
            except Exception:
                uid = None
            self.labs_overview_widget = LabTableWindow(dbfile=DB_FILE, current_user_id=uid)
            # allow adding QMainWindow subclass into layouts by treating it as a widget
            self.labs_overview_widget.setWindowFlags(Qt.Widget)
            module_layout.addWidget(self.labs_overview_widget, 3)
        except Exception as e:
            # fallback UI if LabTableWindow fails to load
            fallback = QFrame()
            fl = QVBoxLayout(fallback)
            fl.addWidget(QLabel("Labs Overview failed to load"))
            fl.addWidget(QLabel(str(e)))
            module_layout.addWidget(fallback, 3)
        content_layout.addWidget(self.module_container, 1)

        main_layout.addWidget(self.sidebar)
        main_layout.addWidget(self.content, 1)
        self.setCentralWidget(central)
        # Apply responsive scaling after UI is set up
        self.apply_responsive_dashboard_scaling()

    # -------- Sidebar Toggle ----------------
    def toggle_sidebar(self):
        new_width = 60 if self.sidebar_expanded else 200
        self.anim = QPropertyAnimation(self.sidebar, b"minimumWidth")
        self.anim.setDuration(250)
        self.anim.setStartValue(self.sidebar.width())
        self.anim.setEndValue(new_width)
        self.anim.setEasingCurve(QEasingCurve.InOutQuart)
        self.anim.start()

        for btn, text in zip(self.buttons, self.btn_texts):
            btn.setText(btn.text()[0:2] if self.sidebar_expanded else f"{btn.text()[0]}  {text}")
        self.logout_btn.setText("🚪" if self.sidebar_expanded else "🚪  Logout")
        self.sidebar_expanded = not self.sidebar_expanded

    def _set_labs_overview_filter(self, status_filter: str):
        """Set the filter in the embedded labs overview widget to the specified status."""
        try:
            if hasattr(self, 'labs_overview_widget') and self.labs_overview_widget:
                if hasattr(self.labs_overview_widget, 'filter_combo'):
                    # Map status names to filter combo values
                    filter_map = {
                        "Total Labs": "All",
                        "Total Devices": "All",
                        "Active Devices": "Active",
                        "Damaged Devices": "Damaged",
                        "Under Maintenance": "Under Maintenance",
                        "Repaired Devices": "Repaired",
                        "Replaced": "Replaced",
                        "In Stock": "All",
                    }
                    filter_value = filter_map.get(status_filter, "All")
                    # Set the filter combo to the mapped value
                    idx = self.labs_overview_widget.filter_combo.findText(filter_value)
                    if idx >= 0:
                        self.labs_overview_widget.filter_combo.setCurrentIndex(idx)
                    # Trigger reload to apply filter
                    self.labs_overview_widget.reload_data()
        except Exception as e:
            print(f"Warning: could not set labs overview filter: {e}")

    # ---------------- Styles ----------------
    def apply_styles(self):
        self.setStyleSheet("""
            QMainWindow { background: #F5F6FA; }
            #sidebar { background: qlineargradient(spread:pad, x1:0, y1:0, x2:1, y2:0, stop:0 #1E293B, stop:1 #0F1724); }
            #panel { background: #FFFFFF; border-radius:12px; padding:12px; border:1px solid #EEF2FF; }
            #card { background: #FFFFFF; border-radius:12px; padding:12px; border:1px solid #EEF2FF; }
            /* hover fallback for systems where eventFilter/graphics effect may not run */
            QFrame#card:hover {
                background: rgba(245,246,255,0.95);
            }
            QPushButton#sidebarBtn {
                text-align:left;
                padding-left:12px;
                color:#E6EEF9;
                background:transparent;
                border:none;
                border-radius:6px;
                font-weight:bold;
                font-size:13px;
            }
            QPushButton#sidebarBtn:hover { background: rgba(255,255,255,0.05); }
            QPushButton#sidebarBtn:pressed { background: rgba(255,255,255,0.1); }
        """)

    # ---------------- Load dynamic status ----------------
    def load_status_cards(self):
        """Use DBHelper to compute counts so dashboard matches lab_page / lab_details data."""
        db = None
        try:
            db = DBHelper()
        except Exception as e:
            print("DBHelper init failed:", e)

        # defensive defaults
        total_labs = 0
        total_devices = 0
        device_status_map = {}

        # Try DBHelper -> get labs and components tree
        if db:
            try:
                labs = db.get_labs_full() or []
                total_labs = len(labs)
                for lab in labs:
                    # get components (tree) for lab if persisted
                    try:
                        lab_id = lab.get("id")
                        comps = db.get_components_tree(lab_id) if lab_id else lab.get("components", [])
                    except Exception:
                        comps = lab.get("components", []) or []

                    # flatten tree
                    stack = list(comps)[:]
                    while stack:
                        node = stack.pop()
                        if not isinstance(node, dict):
                            continue
                        status = (node.get("status") or "").strip()
                        if status:
                            device_status_map[status] = device_status_map.get(status, 0) + 1
                            total_devices += 1
                        # children could be 'children', 'sub_items' or 'sub_details'
                        children = node.get("children") or node.get("sub_items") or node.get("sub_details") or []
                        if children:
                            stack.extend(children)
            except Exception as e:
                print("Error while reading labs/components from DBHelper:", e)

        # Fallback: if DBHelper not available try SQLAlchemy counts for totals
        try:
            if (not db) or total_labs == 0:
                total_labs = int(self.session.query(func.count(Lab.id)).scalar() or 0)
        except Exception:
            pass
        try:
            if (not db) or total_devices == 0:
                # best-effort: count Device rows if model exists
                total_devices = int(self.session.query(func.count(Device.id)).scalar() or total_devices or 0)
        except Exception:
            pass

        # tolerant lookup helpers
        def match_count(mapping, keywords):
            s = 0
            for k, v in mapping.items():
                kl = k.lower()
                if any(kw in kl for kw in keywords):
                    s += v
            return s

        active_count = match_count(device_status_map, ["active", "working", "in use"])
        damaged_count = match_count(device_status_map, ["damage", "damaged"])
        maintenance_count = match_count(device_status_map, ["maintain", "maintenance", "under maintenance"])
        repaired_count = match_count(device_status_map, ["repair", "repaired"])
        replaced_count = match_count(device_status_map, ["replac", "replaced"])

        # In-stock: try InventoryItem SQL model first, else try any inventory-like statuses in components
        in_stock_count = 0
        try:
            in_stock_count = int(self.session.query(func.count(InventoryItem.id)).filter(InventoryItem.status.ilike("%stock%")).scalar() or 0)
        except Exception:
            # fallback to checking component statuses / custom inventory mapping
            in_stock_count = match_count(device_status_map, ["in stock", "available", "in stock"])

        # DEBUG quick print
        print("Status counts from DBHelper:", device_status_map)
        print("Totals => labs:", total_labs, "devices:", total_devices,
              "active:", active_count, "damaged:", damaged_count,
              "maintenance:", maintenance_count, "repaired:", repaired_count,
              "replaced:", replaced_count, "in_stock:", in_stock_count)

        # apply values to UI if widgets exist (guarded)
        try:
            if hasattr(self, "status_cards"):
                mapping = [
                    ("Total Labs", total_labs),
                    ("Total Devices", total_devices),
                    ("Active Devices", active_count),
                    ("Damaged Devices", damaged_count),
                    ("Under Maintenance", maintenance_count),
                    ("Repaired Devices", repaired_count),
                    ("In Stock", in_stock_count),
                    ("Replaced", replaced_count),
                ]
                for i, (_, val) in enumerate(mapping):
                    if i < len(self.status_cards):
                        try:
                            # Extract value label from the tuple (2nd element)
                            card_item = self.status_cards[i]
                            val_label = card_item[1]  # the value QLabel
                            val_label.setText(str(val))
                        except Exception:
                            pass
        except Exception as e:
            print("Failed to set status card labels:", e)

    # ---------------- Load activity log dynamically ----------------
    def load_activity_log(self):
        # activity_panel may not exist in all dashboard layouts (guards)
        if not hasattr(self, 'activity_panel'):
            return
        layout = self.activity_panel.layout()
        # Clear placeholder widgets
        for i in reversed(range(layout.count())):
            w = layout.itemAt(i).widget()
            if w: w.setParent(None)
        layout.addWidget(QLabel("Activity Log Overview"))
        logs = self.session.query(ActivityLog).order_by(ActivityLog.timestamp.desc()).limit(5).all()
        for log in logs:
            row = QFrame()
            row_layout = QHBoxLayout(row)
            row_layout.addWidget(QLabel(f"{log.user.username}: {log.action}"))
            row_layout.addStretch()
            row_layout.addWidget(QLabel(f"Status: {log.status}"))
            layout.addWidget(row)

    def embed_widget(self, widget, title: str | None = None):
        """Embed a QWidget into the main module container area (clears previous)."""
        try:
            layout = self.module_container.layout()
            # remove old widgets
            for i in reversed(range(layout.count())):
                item = layout.takeAt(i)
                w = item.widget()
                if w:
                    w.setParent(None)
        except Exception:
            pass
        try:
            # ensure it's a widget-style window
            widget.setWindowFlags(Qt.Widget)
        except Exception:
            pass
        try:
            self.module_container.layout().addWidget(widget)
        except Exception as e:
            print("Failed to embed widget:", e)
        if title:
            try:
                self.page_title.setText(title)
            except Exception:
                pass

    # ---------------- Open modules ----------------
    def open_module(self, name):
        def _import_class(module_name: str, class_name: str):
            try:
                mod = __import__(module_name, fromlist=[class_name])
                return getattr(mod, class_name)
            except (ImportError, AttributeError) as e:
                print(f"Warning: could not import {class_name} from {module_name}: {e}")
                return None
        
        # For status card clicks on the embedded labs overview, apply the filter without opening new window
        if name in ("Active Devices", "Damaged Devices", "Under Maintenance", "Repaired Devices", "Replaced", "In Stock"):
            self._set_labs_overview_filter(name)
            return
        
        # ====================== INVENTORY PAGE ======================
        # ------------------ INVENTORY MODULE EMBED ------------------
        if name == "Inventory":
            try:
                # if the window already exists and is visible - bring it to front
                if getattr(self, 'inventory_window', None) is not None:
                    try:
                        if hasattr(self.inventory_window, 'isVisible') and self.inventory_window.isVisible():
                            try:
                                self.inventory_window.show()
                                self.inventory_window.raise_()
                                self.inventory_window.activateWindow()
                            except Exception:
                                pass
                            return
                    except Exception:
                        # fallthrough and create a new one if the existing reference is not usable
                        pass

                # open Inventory as a standalone window (not embedded into dashboard)
                from inventory import LabInventoryApp

                uid = getattr(self.current_user, 'id', None) if self.current_user else None
                inv = LabInventoryApp(session=self.session, current_user_id=uid)
                # keep a reference so the window isn't garbage collected
                self.inventory_window = inv
                # set a title and show as a separate top-level window
                try:
                    inv.setWindowTitle("Inventory - LabInventory")
                except Exception:
                    pass
                try:
                    inv.show()
                except Exception:
                    # final fallback: embed if show() fails
                    try:
                        inv.setWindowFlags(Qt.Widget)
                        self.embed_widget(inv)
                    except Exception:
                        print("Failed to open Inventory window")

            except Exception as e:
                print("Failed to open Inventory window:", e)
            return

        # ====================== CREATE REQUEST PAGE ======================
        if name == "Create Request":
            try:
                # if the window already exists and is visible - bring it to front
                if getattr(self, 'create_request_window', None) is not None:
                    try:
                        if hasattr(self.create_request_window, 'isVisible') and self.create_request_window.isVisible():
                            try:
                                self.create_request_window.show()
                                self.create_request_window.raise_()
                                self.create_request_window.activateWindow()
                            except Exception:
                                pass
                            return
                    except Exception:
                        pass

                # open Create Request as a standalone window
                from create_request import CreateRequestApp

                uid = getattr(self.current_user, 'id', None) if self.current_user else None
                req = CreateRequestApp(session=self.session, current_user_id=uid)
                # keep a reference so the window isn't garbage collected
                self.create_request_window = req
                # set a title and show as a separate top-level window
                try:
                    req.setWindowTitle("Create Request - LabInventory")
                except Exception:
                    pass
                try:
                    req.show()
                except Exception:
                    # final fallback: embed if show() fails
                    try:
                        req.setWindowFlags(Qt.Widget)
                        self.embed_widget(req)
                    except Exception:
                        print("Failed to open Create Request window")

            except Exception as e:
                print("Failed to open Create Request window:", e)
            return

        # ====================== USER MANAGEMENT PAGE ======================
        if name == "User Management":
            try:
                # import the UsersPage widget and embed it into the dashboard
                from user_management import UsersPage
                # Attempt to resolve a sensible current_user from the DB (prefer an Admin user)
                # pass the dashboard's current_user into the UsersPage so permissions
                # and actions reflect the logged-in user.
                # prefer to pass only the current_user_id to avoid detached instances
                uid = getattr(self.current_user, 'id', None) if self.current_user else None
                # reuse existing window if one is already open
                if getattr(self, 'user_management_window', None) is not None:
                    try:
                        if hasattr(self.user_management_window, 'isVisible') and self.user_management_window.isVisible():
                            try:
                                self.user_management_window.show()
                                self.user_management_window.raise_()
                                self.user_management_window.activateWindow()
                            except Exception:
                                pass
                            return
                    except Exception:
                        pass

                users_widget = UsersPage(current_user_id=uid)
                # Open User Management as a separate window (top-level) by default.
                # Keep a reference on self so it doesn't get garbage-collected.
                try:
                    users_widget.setWindowTitle("User Management")
                    users_widget.setWindowFlags(Qt.Window)
                    self.user_management_window = users_widget
                    users_widget.show()
                except Exception:
                    # fallback: embed if for some reason we can't show a top-level window
                    users_widget.setWindowFlags(Qt.Widget)
                    self.embed_widget(users_widget, title="User Management")
            except Exception as e:
                # show a dialog so end-users see the error instead of nothing happening
                try:
                    msg = f"Failed to open User Management module:\n{e}"
                    # common cause: missing PyQt5 or other import issues
                    if "No module named" in str(e):
                        msg += "\n\nIt looks like a missing dependency (e.g. PyQt5). Try installing requirements.txt and restart the app."
                    QMessageBox.critical(self, "Error", msg)
                except Exception:
                    pass
                print("Failed to open User Management module:", e)
            return

        # ------------------ ACTIVITY LOG ------------------
        if name == "Activity Log":
            try:
                from activity_log_widget import ActivityLogWindow
                # Open Activity Log as a separate top-level window instead of embedding
                # reuse existing window if present
                if getattr(self, 'activity_log_window', None) is not None:
                    try:
                        if hasattr(self.activity_log_window, 'isVisible') and self.activity_log_window.isVisible():
                            try:
                                self.activity_log_window.show()
                                self.activity_log_window.raise_()
                                self.activity_log_window.activateWindow()
                            except Exception:
                                pass
                            return
                    except Exception:
                        pass

                w = ActivityLogWindow(current_user=self.current_user, current_user_id=(getattr(self.current_user, 'id', None) if getattr(self, 'current_user', None) else None))
                try:
                    w.setWindowTitle("Activity Log")
                    w.setWindowFlags(Qt.Window)
                    self.activity_log_window = w
                    w.show()
                except Exception:
                    # fallback: embed if we can't show a top-level window for some reason
                    w.setWindowFlags(Qt.Widget)
                    self.embed_widget(w, title="Activity Log")
                    self.activity_log_widget = w
            except Exception as e:
                print("Failed to open Activity Log widget:", e)
            return

        # ====================== SETTINGS ======================
        if name == "Settings":
            try:
                import user_service
                
                # Check if user has permission to view settings
                if not user_service.check_permission_by_id(getattr(self.current_user, 'id', None), "settings.view"):
                    QMessageBox.warning(self, "Access Denied", "You don't have permission to access Settings.")
                    return
                
                from PyQt5.QtWidgets import QDialog, QVBoxLayout, QFileDialog
                import shutil
                import os
                import time
                import gc
                
                # Create Settings Dialog
                settings_dialog = QDialog(self)
                settings_dialog.setWindowTitle("Settings")
                settings_dialog.setMinimumSize(400, 200)
                
                dialog_layout = QVBoxLayout()
                
                # Backup Database button
                backup_btn = QPushButton("Backup Database")
                backup_btn.setMinimumHeight(40)
                backup_btn.setStyleSheet("""
                    QPushButton {
                        background-color: #10B981;
                        color: white;
                        font-weight: bold;
                        border-radius: 5px;
                        padding: 8px;
                    }
                    QPushButton:hover {
                        background-color: #059669;
                    }
                """)
                
                def backup_database():
                    # Check permission for backup
                    if not user_service.check_permission_by_id(getattr(self.current_user, 'id', None), "settings.backup_database"):
                        QMessageBox.warning(settings_dialog, "Access Denied", "You don't have permission to backup the database.")
                        return
                    
                    try:
                        from db_session import DB_FILE
                        from datetime import datetime
                        
                        if not os.path.exists(DB_FILE):
                            QMessageBox.warning(settings_dialog, "Error", "Database file not found.")
                            return
                        
                        # Suggest filename with timestamp
                        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                        suggested_name = f"lims_backup_{timestamp}.db"
                        
                        path, _ = QFileDialog.getSaveFileName(
                            settings_dialog,
                            "Backup Database",
                            suggested_name,
                            "Database Files (*.db);;All Files (*)"
                        )
                        
                        if path:
                            shutil.copy2(DB_FILE, path)
                            # Log activity
                            try:
                                import activity_logger
                                activity_logger.record_activity(
                                    getattr(self.current_user, 'id', None),
                                    "backup_database",
                                    "Settings",
                                    new_data={"backup_path": path}
                                )
                            except Exception:
                                pass
                            QMessageBox.information(settings_dialog, "Success", f"Database backed up to:\n{path}")
                    except Exception as e:
                        QMessageBox.critical(settings_dialog, "Error", f"Backup failed: {str(e)}")
                
                backup_btn.clicked.connect(backup_database)
                # Enable button only if user has permission
                backup_btn.setEnabled(user_service.check_permission_by_id(getattr(self.current_user, 'id', None), "settings.backup_database"))
                dialog_layout.addWidget(backup_btn)
                
                # Restore Database button
                restore_btn = QPushButton("Restore Database")
                restore_btn.setMinimumHeight(40)
                restore_btn.setStyleSheet("""
                    QPushButton {
                        background-color: #2196F3;
                        color: white;
                        font-weight: bold;
                        border-radius: 5px;
                        padding: 8px;
                    }
                    QPushButton:hover {
                        background-color: #0b7dda;
                    }
                """)
                
                def restore_database():
                    # Check permission for restore
                    if not user_service.check_permission_by_id(getattr(self.current_user, 'id', None), "settings.restore_database"):
                        QMessageBox.warning(settings_dialog, "Access Denied", "You don't have permission to restore the database.")
                        return
                    
                    try:
                        from db_session import DB_FILE, engine, SessionLocal
                        from PyQt5.QtWidgets import QFileDialog
                        
                        path, _ = QFileDialog.getOpenFileName(
                            settings_dialog,
                            "Restore Database",
                            "",
                            "Database Files (*.db);;All Files (*)"
                        )
                        
                        if path:
                            # Confirm action
                            reply = QMessageBox.question(
                                settings_dialog,
                                "Confirm Restore",
                                "This will replace the current database with the backup.\nCurrent data will be lost.\n\nContinue?",
                                QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No
                            )
                            
                            if reply == QMessageBox.Yes:
                                # Log activity before restart
                                try:
                                    import activity_logger
                                    activity_logger.record_activity(
                                        getattr(self.current_user, 'id', None),
                                        "restore_database",
                                        "Settings",
                                        new_data={"restore_from": path}
                                    )
                                except Exception:
                                    pass
                                
                                # Close all database connections and sessions
                                try:
                                    SessionLocal.remove()
                                except:
                                    pass
                                engine.dispose()
                                gc.collect()
                                time.sleep(0.5)
                                
                                shutil.copy2(path, DB_FILE)
                                QMessageBox.information(settings_dialog, "Success", "Database restored successfully.\n\nThe application will now restart.")
                                # Restart application
                                import sys
                                os.execl(sys.executable, sys.executable, *sys.argv)
                    except Exception as e:
                        QMessageBox.critical(settings_dialog, "Error", f"Restore failed: {str(e)}")
                
                restore_btn.clicked.connect(restore_database)
                # Enable button only if user has permission
                restore_btn.setEnabled(user_service.check_permission_by_id(getattr(self.current_user, 'id', None), "settings.restore_database"))
                dialog_layout.addWidget(restore_btn)
                
                # Reset Full Application button
                reset_btn = QPushButton("Reset Full Application")
                reset_btn.setMinimumHeight(40)
                reset_btn.setStyleSheet("""
                    QPushButton {
                        background-color: #FF5252;
                        color: white;
                        font-weight: bold;
                        border-radius: 5px;
                        padding: 8px;
                    }
                    QPushButton:hover {
                        background-color: #FF1744;
                    }
                """)
                
                def reset_application():
                    # Check permission for reset
                    if not user_service.check_permission_by_id(getattr(self.current_user, 'id', None), "settings.reset_application"):
                        QMessageBox.warning(settings_dialog, "Access Denied", "You don't have permission to reset the application.")
                        return
                    
                    try:
                        from db_session import DB_FILE, engine, SessionLocal
                        
                        # Double confirm for destructive action
                        reply1 = QMessageBox.warning(
                            settings_dialog,
                            "⚠️ WARNING - Reset Application",
                            "This will DELETE ALL DATA and reset the application to factory settings.\n\nThis action cannot be undone!\n\nAre you sure?",
                            QMessageBox.Yes | QMessageBox.No,
                            QMessageBox.No
                        )
                        
                        if reply1 == QMessageBox.Yes:
                            reply2 = QMessageBox.warning(
                                settings_dialog,
                                "⚠️ FINAL CONFIRMATION",
                                "This is your LAST WARNING.\n\nAll data will be permanently deleted.\n\nDo you want to continue?",
                                QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No
                            )
                            
                            if reply2 == QMessageBox.Yes:
                                # Log activity before reset
                                try:
                                    import activity_logger
                                    activity_logger.record_activity(
                                        getattr(self.current_user, 'id', None),
                                        "reset_application",
                                        "Settings",
                                        new_data={"action": "factory_reset"}
                                    )
                                except Exception:
                                    pass
                                
                                # Close all database connections and sessions
                                try:
                                    SessionLocal.remove()
                                except:
                                    pass
                                engine.dispose()
                                gc.collect()
                                time.sleep(0.5)
                                
                                # Delete database file
                                if os.path.exists(DB_FILE):
                                    os.remove(DB_FILE)
                                
                                QMessageBox.information(settings_dialog, "Success", "Application reset successfully.\n\nThe application will now restart.")
                                # Restart application
                                import sys
                                os.execl(sys.executable, sys.executable, *sys.argv)
                    except Exception as e:
                        QMessageBox.critical(settings_dialog, "Error", f"Reset failed: {str(e)}")
                
                reset_btn.clicked.connect(reset_application)
                # Enable button only if user has permission
                reset_btn.setEnabled(user_service.check_permission_by_id(getattr(self.current_user, 'id', None), "settings.reset_application"))
                dialog_layout.addWidget(reset_btn)
                
                # Add stretch to push buttons to top
                dialog_layout.addStretch()
                
                # Close button
                close_btn = QPushButton("Close")
                close_btn.setMinimumHeight(35)
                close_btn.clicked.connect(settings_dialog.accept)
                dialog_layout.addWidget(close_btn)
                
                settings_dialog.setLayout(dialog_layout)
                settings_dialog.exec_()
                
            except Exception as e:
                QMessageBox.critical(self, "Error", f"Failed to open Settings: {str(e)}")
                print("Failed to open Settings:", e)
            return

        # Sidebar action: open Labs page
        if name == "Labs" or name == "Total Labs":
            cls = _import_class("lab_page", "LabsPage")
            if cls:
                # pass self as store if you want shared state later
                # allow one labs window instance only (note: LabOverview is an embedded widget and unaffected)
                if getattr(self, 'labs_window', None) is not None:
                    try:
                        if hasattr(self.labs_window, 'isVisible') and self.labs_window.isVisible():
                            try:
                                self.labs_window.show()
                                self.labs_window.raise_()
                                self.labs_window.activateWindow()
                            except Exception:
                                pass
                            return
                    except Exception:
                        pass

                self.labs_window = cls(store=None, current_user_id=self.current_user.id if self.current_user else None)
                self.labs_window.show()
            else:
                print("Open Labs skipped: LabsPage not available.")
            return

        if name == "Total Devices":
            cls = _import_class("lab_details", "DeviceListWindow")
            if cls:
                # reuse device window if open
                if getattr(self, 'device_window', None) is not None:
                    try:
                        if hasattr(self.device_window, 'isVisible') and self.device_window.isVisible():
                            try:
                                self.device_window.show()
                                self.device_window.raise_()
                                self.device_window.activateWindow()
                            except Exception:
                                pass
                            return
                    except Exception:
                        pass

                self.device_window = cls()
                self.device_window.show()
            else:
                print("Open Devices skipped: DeviceListWindow not available.")
        elif name == "Active Devices":
            cls = _import_class("lab_details", "DeviceListWindow")
            if cls:
                if getattr(self, 'device_window', None) is not None:
                    try:
                        if hasattr(self.device_window, 'isVisible') and self.device_window.isVisible():
                            try:
                                self.device_window.show()
                                self.device_window.raise_()
                                self.device_window.activateWindow()
                            except Exception:
                                pass
                            return
                    except Exception:
                        pass

                self.device_window = cls(status="Active")
                self.device_window.show()
            else:
                print("Open Devices (Active) skipped: DeviceListWindow not available.")
        elif name == "Damaged Devices":
            cls = _import_class("lab_details", "DeviceListWindow")
            if cls:
                if getattr(self, 'device_window', None) is not None:
                    try:
                        if hasattr(self.device_window, 'isVisible') and self.device_window.isVisible():
                            try:
                                self.device_window.show()
                                self.device_window.raise_()
                                self.device_window.activateWindow()
                            except Exception:
                                pass
                            return
                    except Exception:
                        pass

                self.device_window = cls(status="Damaged")
                self.device_window.show()
            else:
                print("Open Devices (Damaged) skipped: DeviceListWindow not available.")
        elif name == "Repaired Devices":
            cls = _import_class("lab_details", "DeviceListWindow")
            if cls:
                if getattr(self, 'device_window', None) is not None:
                    try:
                        if hasattr(self.device_window, 'isVisible') and self.device_window.isVisible():
                            try:
                                self.device_window.show()
                                self.device_window.raise_()
                                self.device_window.activateWindow()
                            except Exception:
                                pass
                            return
                    except Exception:
                        pass

                self.device_window = cls(status="Repaired")
                self.device_window.show()
            else:
                print("Open Devices (Repaired) skipped: DeviceListWindow not available.")
        elif name == "Under Maintenance":
            cls = _import_class("lab_details", "DeviceListWindow")
            if cls:
                if getattr(self, 'device_window', None) is not None:
                    try:
                        if hasattr(self.device_window, 'isVisible') and self.device_window.isVisible():
                            try:
                                self.device_window.show()
                                self.device_window.raise_()
                                self.device_window.activateWindow()
                            except Exception:
                                pass
                            return
                    except Exception:
                        pass

                self.device_window = cls(status="Maintenance")
                self.device_window.show()
            else:
                print("Open Devices (Maintenance) skipped: DeviceListWindow not available.")
        elif name == "Replaced":
            cls = _import_class("lab_details", "DeviceListWindow")
            if cls:
                if getattr(self, 'device_window', None) is not None:
                    try:
                        if hasattr(self.device_window, 'isVisible') and self.device_window.isVisible():
                            try:
                                self.device_window.show()
                                self.device_window.raise_()
                                self.device_window.activateWindow()
                            except Exception:
                                pass
                            return
                    except Exception:
                        pass

                self.device_window = cls(status="Replaced")
                self.device_window.show()
            else:
                print("Open Devices (Replaced) skipped: DeviceListWindow not available.")
        elif name == "In Stock":
            try:
                # Use the same inventory window as the Inventory sidebar action
                from inventory import LabInventoryApp

                uid = getattr(self.current_user, 'id', None) if self.current_user else None
                inv = LabInventoryApp(session=self.session, current_user_id=uid)
                self.inventory_window = inv
                try:
                    inv.setWindowTitle("Inventory - LabInventory")
                except Exception:
                    pass
                try:
                    inv.show()
                except Exception:
                    try:
                        inv.setWindowFlags(Qt.Widget)
                        self.embed_widget(inv)
                    except Exception:
                        print("Failed to open Inventory window for In Stock card")
            except Exception as e:
                print("Failed to open Inventory window for In Stock card:", e)

    # call update when window is shown
    def showEvent(self, event):
        super().showEvent(event)
        try:
            self.load_status_cards()
            self.load_activity_log()
        except Exception:
            pass

    def logout(self):
        """Logout the current user: close dashboard and show the LoginWindow.

        This keeps the app running so the user may login again. We close child
        windows and the dashboard DB session safely before showing the login.
        """
        # If any module windows are currently open, prevent logout / dashboard close
        open_children = []
        for child in ("user_management_window", "inventory_window", "activity_log_window", "labs_window", "device_window"):
            w = getattr(self, child, None)
            try:
                if w and hasattr(w, 'isVisible') and w.isVisible():
                    open_children.append(child)
            except Exception:
                pass

        if open_children:
            # ask user to close module windows first
            try:
                from PyQt5.QtWidgets import QMessageBox
                msg = QMessageBox(self)
                msg.setIcon(QMessageBox.Warning)
                msg.setWindowTitle("Close Open Windows")
                msg.setText("Please close open module windows before logging out / closing the dashboard.")
                msg.setInformativeText('Open windows: ' + ', '.join(open_children))
                msg.setStandardButtons(QMessageBox.Ok)
                msg.exec_()
            except Exception:
                print("Please close open module windows before logging out / closing the dashboard.")
            return

        # show login window (import here to avoid circular import on module load)
        try:
            from login_window import LoginWindow
            # keep reference so object is not garbage-collected
            self.login_window = LoginWindow()
            self.login_window.show()
        except Exception as e:
            print("Failed to open Login Window during logout:", e)

        # close session used by dashboard
        try:
            if hasattr(self, 'refresh_timer') and self.refresh_timer:
                self.refresh_timer.stop()
        except Exception:
            pass
        try:
            if hasattr(self, 'session') and self.session:
                try:
                    self.session.close()
                except Exception:
                    pass
        except Exception:
            pass

        # finally close the dashboard window
        try:
            self.close()
        except Exception:
            pass

    def closeEvent(self, event):
        """Prevent closing dashboard if any module windows are still open.

        This ensures users can't accidentally close the dashboard while detached
        module windows (Inventory / Users / Activity / Devices / Labs) remain open.
        """
        open_children = []
        for child in ("user_management_window", "inventory_window", "activity_log_window", "labs_window", "device_window"):
            w = getattr(self, child, None)
            try:
                if w and hasattr(w, 'isVisible') and w.isVisible():
                    open_children.append(child)
            except Exception:
                pass

        if open_children:
            try:
                from PyQt5.QtWidgets import QMessageBox
                msg = QMessageBox(self)
                msg.setIcon(QMessageBox.Warning)
                msg.setWindowTitle("Close Open Windows")
                msg.setText("Please close open module windows before closing the dashboard.")
                msg.setInformativeText('Open windows: ' + ', '.join(open_children))
                msg.setStandardButtons(QMessageBox.Ok)
                msg.exec_()
            except Exception:
                print("Please close open module windows before closing the dashboard.")
            event.ignore()
            return

        super().closeEvent(event)

# ---------------- Run Application ----------------
if __name__ == "__main__":
    import sys
    app = QApplication(sys.argv)
    window = DashboardDesign()
    window.show()
    sys.exit(app.exec_())

# expose MainWindow for compatibility with login_window.py
MainWindow = DashboardDesign
