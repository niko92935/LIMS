import sys
from PyQt5.QtWidgets import (QMainWindow, QLabel, QLineEdit, QPushButton,
                             QCheckBox, QDesktopWidget, QMessageBox, QApplication,
                             QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QSizePolicy)
from PyQt5.QtGui import QFont, QIcon, QFontMetrics
from PyQt5.QtCore import Qt
from db_helper import DBHelper
from dashboard import MainWindow
from models import User, Role, UserRole
import user_service
try:
    # use centralized session for authentication queries
    from db_session import get_session, engine, SessionLocal
except Exception:
    get_session = None
    engine = None
    SessionLocal = None
try:
    from activity_logger import record_activity
except Exception:
    def record_activity(*args, **kwargs):
        return None



class LoginWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Login Page")
        # start with a reasonable default size but allow resizing so layouts can adapt
        self.resize(420, 320)
        self.setWindowIcon(QIcon("D:/LabInventoryDesktop/gui/5238442.png"))

        # Create widgets
        self.label_user = QLabel("Username:")
        self.label_title = QLabel("Welcome! Please Login")
        self.text_user = QLineEdit()
        self.label_pass = QLabel("Password:")
        self.text_pass = QLineEdit()
        self.show_pass = QCheckBox("Show Password")
        self.button_login = QPushButton("Login")

        # build the responsive UI
        self.initUI()
        # allow the window to be resized so layouts can adjust on different displays
        self.setMinimumSize(360, 260)
        self.center()

    def initUI(self):
        # Use layouts instead of absolute geometry so UI adapts to different screen sizes
        central = QWidget()
        self.setCentralWidget(central)

        main_layout = QVBoxLayout()
        main_layout.setContentsMargins(20, 12, 20, 12)
        main_layout.setSpacing(8)

        # Title
        self.label_title.setAlignment(Qt.AlignCenter)
        self.label_title.setStyleSheet("color: darkblue;")
        main_layout.addWidget(self.label_title)

        # Form grid for labels and fields
        form_grid = QGridLayout()
        form_grid.setHorizontalSpacing(12)
        form_grid.setVerticalSpacing(8)

        form_grid.addWidget(self.label_user, 0, 0, Qt.AlignRight)
        form_grid.addWidget(self.text_user, 0, 1)
        form_grid.addWidget(self.label_pass, 1, 0, Qt.AlignRight)
        form_grid.addWidget(self.text_pass, 1, 1)
        form_grid.addWidget(self.show_pass, 2, 1, Qt.AlignLeft)

        # Make the input column expand
        self.text_user.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.text_pass.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self.text_user.setPlaceholderText("Enter username")
        self.text_user.setStyleSheet("padding-left: 6px; border-radius: 5px; border: 1px solid gray;")

        self.text_pass.setPlaceholderText("Enter password")
        self.text_pass.setEchoMode(QLineEdit.Password)
        self.text_pass.setStyleSheet("padding-left: 6px; border-radius: 5px; border: 1px solid gray;")

        main_layout.addLayout(form_grid)

        # Button row
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.button_login.setFixedHeight(36)
        self.button_login.setMinimumWidth(100)
        self.button_login.clicked.connect(self.check_login)
        self.button_login.setStyleSheet(
            "background-color: darkblue; color: white; font-weight: bold; border-radius: 8px; padding: 6px 12px;"
        )
        btn_row.addWidget(self.button_login)
        btn_row.addStretch(1)

        main_layout.addLayout(btn_row)

        central.setLayout(main_layout)

        # Tab order
        self.setTabOrder(self.text_user, self.text_pass)
        self.setTabOrder(self.text_pass, self.show_pass)
        self.setTabOrder(self.show_pass, self.button_login)

        # Connect signals
        self.show_pass.stateChanged.connect(self.toggle_password)

        # Apply basic responsive font scaling based on primary screen DPI/size
        self.apply_responsive_scaling()

    def apply_responsive_scaling(self):
        try:
            screen = QApplication.primaryScreen()
            geo = screen.availableGeometry()
            # base reference size (typical laptop)
            base_w, base_h = 1366, 768
            scale_w = geo.width() / base_w
            scale_h = geo.height() / base_h
            scale = min(max(min(scale_w, scale_h), 0.85), 1.4)

            # scale fonts; choose smaller base sizes so title doesn't wrap
            title_size = int(round(12 * scale))
            label_size = int(round(9 * scale))

            # apply fonts
            self.label_title.setFont(QFont("Arial", max(11, title_size), QFont.Bold))
            self.label_user.setFont(QFont("Arial", max(9, label_size)))
            self.label_pass.setFont(QFont("Arial", max(9, label_size)))

            # prevent the title from wrapping; elide with an ellipsis if too long for the current width
            self.label_title.setWordWrap(False)
            try:
                fm = QFontMetrics(self.label_title.font())
                avail = max(60, self.width() - 60)
                elided = fm.elidedText(self.label_title.text(), Qt.ElideRight, avail)
                self.label_title.setText(elided)
            except Exception:
                pass

        except Exception:
            # fall back silently if anything goes wrong
            pass

    def center(self):
        """Center the window on the screen"""
        qr = self.frameGeometry()
        cp = QDesktopWidget().availableGeometry().center()
        qr.moveCenter(cp)
        self.move(qr.topLeft())

    def goto_password(self):
        self.text_pass.setFocus()

    def toggle_password(self):
        """Show or hide password"""
        if self.show_pass.isChecked():
            self.text_pass.setEchoMode(QLineEdit.Normal)
        else:
            self.text_pass.setEchoMode(QLineEdit.Password)

    def check_login(self):
        username = self.text_user.text()
        password = self.text_pass.text()

        # Use the DBHelper imported at module top (avoid local imports inside the function)
        db = DBHelper()
        result = db.check_user(username, password)

        if result:
            # result is sqlite3.Row (supports mapping access); fall back to tuple index if needed
            try:
                role = result["role"]
            except Exception:
                try:
                    role = result[0]
                except Exception:
                    role = "User"
            # Try to resolve a SQLAlchemy User object (so permissions and UI can use it)
            orm_user = None
            if get_session:
                try:
                    with get_session() as s:
                        # ensure canonical roles/permissions exist in the ORM tables
                        try:
                            user_service.seed_default_roles_and_permissions(s)
                            s.commit()
                        except Exception:
                            # non-fatal if seeding fails
                            s.rollback()

                        # normalize role name and resolve
                        role_name = role.strip() if isinstance(role, str) else None
                        # find or create ORM user and ensure role association
                        orm_user = s.query(User).filter_by(username=username).first()
                        if not orm_user:
                            orm_user = User(username=username)
                            s.add(orm_user)
                            s.flush()

                        if role_name:
                            # normalize typical role names to Title case for matching
                            role_lookup = role_name.title()
                            role_obj = s.query(Role).filter_by(name=role_lookup).first()
                            if not role_obj:
                                role_obj = Role(name=role_lookup, description=f"Imported role: {role_lookup}")
                                s.add(role_obj)
                                s.flush()
                            # ensure user-role association exists
                            if not s.query(UserRole).filter_by(user_id=orm_user.id, role_id=role_obj.id).first():
                                s.add(UserRole(user_id=orm_user.id, role_id=role_obj.id))

                        s.commit()
                        orm_user = s.query(User).get(orm_user.id)
                except Exception:
                    orm_user = None

            # Pass only the user id to the dashboard to avoid passing a detached ORM
            # instance (which causes lazy-loading errors when session is closed).
            if orm_user and getattr(orm_user, 'id', None):
                # deny login if the ORM user is marked inactive
                try:
                    if getattr(orm_user, 'is_active', True) is False:
                        # record failed login due to disabled account
                        try:
                            record_activity(getattr(orm_user, 'id', None), 'login_failed', 'Auth', new_data={'username': username, 'reason': 'disabled'})
                        except Exception:
                            pass
                        QMessageBox.warning(self, "Login Disabled", "This account has been disabled. Contact an administrator.")
                        return
                except Exception:
                    pass
                self.dashboard = MainWindow(current_user_id=orm_user.id)
            else:
                self.dashboard = MainWindow()
            # record successful login
            try:
                uid = None
                try:
                    uid = int(result['id'])
                except Exception:
                    uid = getattr(orm_user, 'id', None)
                record_activity(uid, 'login', 'Auth', target_id=uid, new_data={'username': username, 'status': 'success', 'method': 'db' if result else 'orm'})
            except Exception:
                pass
            self.dashboard.show()

            # Close login window
            self.close()
        else:
            # DBHelper didn't authenticate — try ORM users (bcrypt) so newly created
            # users via the admin UI can log in.
            orm_user = None
            if get_session:
                try:
                    with get_session() as s:
                        orm_user = s.query(User).filter_by(username=username).first()
                        if orm_user and orm_user.password_hash and user_service.verify_password(password, orm_user.password_hash):
                            # successful ORM auth
                            # ensure roles/permissions seeded
                            try:
                                user_service.seed_default_roles_and_permissions(s)
                                s.commit()
                            except Exception:
                                s.rollback()

                            # ensure role associations exist if ORM user has role string
                            if getattr(orm_user, 'role', None) and not orm_user.roles:
                                role_name = orm_user.role.title()
                                role_obj = s.query(Role).filter_by(name=role_name).first()
                                if not role_obj:
                                    role_obj = Role(name=role_name, description=f"Imported role: {role_name}")
                                    s.add(role_obj)
                                    s.flush()
                                if not s.query(UserRole).filter_by(user_id=orm_user.id, role_id=role_obj.id).first():
                                    s.add(UserRole(user_id=orm_user.id, role_id=role_obj.id))
                                s.commit()
                            # set role for login banner
                            try:
                                role = orm_user.roles[0].name if orm_user.roles else (orm_user.role or "User")
                            except Exception:
                                role = orm_user.role or "User"
                            # deny login if the user is inactive
                            try:
                                if getattr(orm_user, 'is_active', True) is False:
                                    try:
                                        record_activity(orm_user.id, 'login_failed', 'Auth', new_data={'username': username, 'reason': 'disabled'})
                                    except Exception:
                                        pass
                                    QMessageBox.warning(self, "Login Disabled", "This account has been disabled. Contact an administrator.")
                                    return
                            except Exception:
                                pass
                            # pass the ORM user id to the dashboard
                            self.dashboard = MainWindow(current_user_id=orm_user.id)
                            # record successful ORM login
                            try:
                                record_activity(orm_user.id, 'login', 'Auth', target_id=orm_user.id, new_data={'username': username, 'status': 'success', 'method': 'orm'})
                            except Exception:
                                pass
                            self.dashboard.show()
                            self.close()
                            return
                except Exception:
                    orm_user = None

            # log failed login attempt with reason if available
            try:
                reason = 'user not found'
                # if an orm_user exists but password verify failed -> wrong password
                with_session_user = None
                try:
                    with get_session() as s:
                        with_session_user = s.query(User).filter_by(username=username).first()
                except Exception:
                    with_session_user = orm_user

                if with_session_user:
                    reason = 'wrong password'
                record_activity(None, 'login_failed', 'Auth', new_data={'username': username, 'reason': reason})
            except Exception:
                pass

            QMessageBox.warning(self, "Login Failed", "Invalid username or password")


    def keyPressEvent(self, event):
        
        if event.key() == Qt.Key_Return or event.key() == Qt.Key_Enter:

            # If focus is on username field → go to password
            if self.text_user.hasFocus():
                self.text_pass.setFocus()
            
            # If focus is on password → try login
            elif self.text_pass.hasFocus():
                self.check_login()

            # If focus is on checkbox → toggle
            elif self.show_pass.hasFocus():
                if self.show_pass.isChecked():
                    self.show_pass.setChecked(False)
                else:
                    self.show_pass.setChecked(True)
            # If focus is on login button → login
            elif self.button_login.hasFocus():
                self.check_login()


def main():
    app = QApplication(sys.argv)
    window = LoginWindow()
    window.show()
    sys.exit(app.exec_())

if __name__ == "__main__":
    main()
