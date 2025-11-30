import os
import sqlite3
from datetime import datetime
import json

# canonical absolute DB file used by the whole app
DB_FILE = os.path.abspath(os.path.join(os.path.dirname(__file__), "lims.db"))

class DBHelper:
    def __init__(self, dbfile: str = DB_FILE):
        # store effective path, connect and init DB
        self.dbfile = os.path.abspath(dbfile)
        self.conn = sqlite3.connect(self.dbfile, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.init_db()

    def init_db(self):
        c = self.conn.cursor()
        # users, labs, subfields, assets, logs
        c.execute('''
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY, username TEXT UNIQUE, password TEXT, role TEXT
            )
        ''')
        c.execute('''
            CREATE TABLE IF NOT EXISTS labs (
                id INTEGER PRIMARY KEY, name TEXT UNIQUE
            )
        ''')
        # ensure 'meta' column exists for JSON lab data (upgrade path)
        c.execute("PRAGMA table_info('labs')")
        cols = [r[1] for r in c.fetchall()]
        if 'meta' not in cols:
            try:
                c.execute("ALTER TABLE labs ADD COLUMN meta TEXT DEFAULT '{}'")
            except Exception:
                pass

        c.execute('''
            CREATE TABLE IF NOT EXISTS subfields (
                id INTEGER PRIMARY KEY, lab_id INTEGER, name TEXT,
                hardware TEXT, software TEXT, purchase_date TEXT,
                FOREIGN KEY(lab_id) REFERENCES labs(id)
            )
        ''')
        c.execute('''
            CREATE TABLE IF NOT EXISTS assets (
                id INTEGER PRIMARY KEY, subfield_id INTEGER, name TEXT,
                serial TEXT, status TEXT, notes TEXT,
                FOREIGN KEY(subfield_id) REFERENCES subfields(id)
            )
        ''')
        c.execute('''
            CREATE TABLE IF NOT EXISTS logs (
                id INTEGER PRIMARY KEY, asset_id INTEGER, user TEXT,
                action TEXT, from_lab TEXT, to_lab TEXT, timestamp TEXT
            )
        ''')
        c.execute('''
            CREATE TABLE IF NOT EXISTS meta_kv (
                id INTEGER PRIMARY KEY, key TEXT UNIQUE, value TEXT
            )
        ''')
        c.execute('''
            CREATE TABLE IF NOT EXISTS components (
                id INTEGER PRIMARY KEY,
                lab_id INTEGER NOT NULL,
                parent_id INTEGER,            -- nullable for top-level components
                name TEXT,
                category TEXT,
                description TEXT,
                custom TEXT,                  -- JSON for custom fields
                status TEXT,
                FOREIGN KEY(lab_id) REFERENCES labs(id),
                FOREIGN KEY(parent_id) REFERENCES components(id)
            )
        ''')
        self.conn.commit()
        # Ensure an admin user exists
        c.execute("SELECT COUNT(*) FROM users")
        if c.fetchone()[0] == 0:
            c.execute("INSERT INTO users(username,password,role) VALUES (?,?,?)",
                      ('admin','admin', 'Admin'))
            c.execute("INSERT INTO users(username,password,role) VALUES (?,?,?)",
                      ('assistant','assistant','LabAssistant'))
            self.conn.commit()

    # User methods
    def check_user(self, username, password):
        c = self.conn.cursor()
        c.execute("SELECT * FROM users WHERE username=? AND password=?", (username, password))
        return c.fetchone()

    def get_users(self):
        c = self.conn.cursor()
        c.execute("SELECT id,username,role FROM users")
        return c.fetchall()

    def add_user(self, username, password, role):
        c = self.conn.cursor()
        c.execute("INSERT INTO users(username,password,role) VALUES (?,?,?)", (username,password,role))
        self.conn.commit()

    def delete_user(self, user_id):
        c = self.conn.cursor()
        c.execute("DELETE FROM users WHERE id=?", (user_id,))
        self.conn.commit()

    # Basic labs operations (name only)
    def add_lab(self, name):
        c = self.conn.cursor()
        c.execute("INSERT INTO labs(name) VALUES (?)", (name,))
        self.conn.commit()
        return c.lastrowid

    def get_labs(self):
        c = self.conn.cursor()
        c.execute("SELECT * FROM labs")
        return c.fetchall()

    def delete_lab(self, lab_id):
        c = self.conn.cursor()
        # Remove the lab record itself
        c.execute("DELETE FROM labs WHERE id=?", (lab_id,))
        # Remove any components that reference this lab so a newly created lab
        # doesn't accidentally inherit stale component rows if rowids are reused
        # (older versions left components behind).
        try:
            c.execute("DELETE FROM components WHERE lab_id=?", (lab_id,))
        except Exception:
            # Components table may not exist in older DB layouts — ignore errors
            pass
        # cascade: remove subfields/assets/logs as needed
        c.execute("DELETE FROM subfields WHERE lab_id=?", (lab_id,))
        # asset deletion handled by subfields deletion via subfield_id match
        self.conn.commit()

    # JSON-backed full lab storage (meta column holds components, custom fields, desc, etc.)
    def add_lab_full(self, lab_dict):
        c = self.conn.cursor()
        name = lab_dict.get("name", "Unnamed Lab")
        meta = dict(lab_dict)
        meta.pop("id", None)
        meta.pop("name", None)
        meta_json = json.dumps(meta, ensure_ascii=False)
        c.execute("INSERT INTO labs(name, meta) VALUES (?,?)", (name, meta_json))
        self.conn.commit()
        return c.lastrowid

    def get_labs_full(self):
        c = self.conn.cursor()
        c.execute("SELECT * FROM labs")
        rows = c.fetchall()
        out = []
        for r in rows:
            meta = {}
            try:
                meta = json.loads(r["meta"] or "{}")
            except Exception:
                meta = {}
            lab = {"id": r["id"], "name": r["name"]}
            lab.update(meta)
            # ensure shape
            lab.setdefault("components", [])
            lab.setdefault("custom", {})
            out.append(lab)
        return out

    def update_lab_full(self, lab_id, lab_dict):
        c = self.conn.cursor()
        name = lab_dict.get("name", "")
        # Prevent duplicate lab names
        c.execute("SELECT id FROM labs WHERE name=? AND id!=?", (name, lab_id))
        if c.fetchone():
            raise ValueError("Lab name already exists.")
        meta = dict(lab_dict)
        meta.pop("id", None)
        meta.pop("name", None)
        meta_json = json.dumps(meta, ensure_ascii=False)
        c.execute("UPDATE labs SET name=?, meta=? WHERE id=?", (name, meta_json, lab_id))
        self.conn.commit()

    # Subfields
    def add_subfield(self, lab_id, name, hardware, software, purchase_date):
        c = self.conn.cursor()
        c.execute("INSERT INTO subfields(lab_id,name,hardware,software,purchase_date) VALUES (?,?,?,?,?)",
                  (lab_id,name,hardware,software,purchase_date))
        self.conn.commit()
        return c.lastrowid

    def get_subfields(self, lab_id=None):
        c = self.conn.cursor()
        if lab_id:
            c.execute("SELECT s.*, l.name as lab_name FROM subfields s JOIN labs l ON s.lab_id=l.id WHERE lab_id=?", (lab_id,))
        else:
            c.execute("SELECT s.*, l.name as lab_name FROM subfields s JOIN labs l ON s.lab_id=l.id")
        return c.fetchall()

    def delete_subfield(self, sub_id):
        c = self.conn.cursor()
        c.execute("DELETE FROM subfields WHERE id=?", (sub_id,))
        self.conn.commit()

    # Assets
    def add_asset(self, subfield_id, name, serial, status, notes):
        c = self.conn.cursor()
        c.execute("INSERT INTO assets(subfield_id,name,serial,status,notes) VALUES (?,?,?,?,?)",
                  (subfield_id,name,serial,status,notes))
        self.conn.commit()
        return c.lastrowid

    def get_assets(self, subfield_id=None):
        c = self.conn.cursor()
        if subfield_id:
            c.execute("SELECT a.*, s.name as sub_name, l.name as lab_name FROM assets a JOIN subfields s ON a.subfield_id=s.id JOIN labs l ON s.lab_id=l.id WHERE subfield_id=?", (subfield_id,))
        else:
            c.execute("SELECT a.*, s.name as sub_name, l.name as lab_name FROM assets a JOIN subfields s ON a.subfield_id=s.id JOIN labs l ON s.lab_id=l.id")
        return c.fetchall()

    def delete_asset(self, asset_id):
        c = self.conn.cursor()
        c.execute("DELETE FROM assets WHERE id=?", (asset_id,))
        self.conn.commit()

    def update_asset_status(self, asset_id, status, user, from_lab, to_lab=None):
        c = self.conn.cursor()
        c.execute("UPDATE assets SET status=? WHERE id=?", (status, asset_id))
        ts = datetime.now().isoformat(sep=' ', timespec='seconds')
        c.execute("INSERT INTO logs(asset_id,user,action,from_lab,to_lab,timestamp) VALUES (?,?,?,?,?,?)",
                  (asset_id,user,f"Status->{status}",from_lab,to_lab or '',ts))
        self.conn.commit()

    def transfer_asset(self, asset_id, to_subfield_id, user):
        c = self.conn.cursor()
        # find current subfield and labs
        c.execute("SELECT a.subfield_id, s.lab_id FROM assets a JOIN subfields s ON a.subfield_id=s.id WHERE a.id=?", (asset_id,))
        row = c.fetchone()
        if not row:
            return
        from_subfield, from_lab = row['subfield_id'], row['lab_id']
        # update asset
        c.execute("UPDATE assets SET subfield_id=? WHERE id=?", (to_subfield_id, asset_id))
        # get names
        c.execute("SELECT name FROM labs WHERE id=?", (from_lab,))
        from_lab_name = c.fetchone()['name'] if c.fetchone() else ''
        c.execute("SELECT s.lab_id, l.name as name FROM subfields s JOIN labs l ON s.lab_id=l.id WHERE s.id=?", (to_subfield_id,))
        to_row = c.fetchone()
        to_lab_name = to_row['name'] if to_row else ''
        ts = datetime.now().isoformat(sep=' ', timespec='seconds')
        c.execute("INSERT INTO logs(asset_id,user,action,from_lab,to_lab,timestamp) VALUES (?,?,?,?,?,?)",
                  (asset_id,user,'Transfer', from_lab_name, to_lab_name, ts))
        self.conn.commit()

    def get_logs(self):
        c = self.conn.cursor()
        c.execute("SELECT * FROM logs ORDER BY id DESC LIMIT 1000")
        return c.fetchall()

    # Components (recursive)
    def add_component(self, lab_id, parent_id, comp_dict):
        """
        Insert a component node. parent_id may be None. comp_dict may include
        name, category, description, custom (dict), status.
        Returns new component id.
        """
        c = self.conn.cursor()
        name = comp_dict.get("name", "")
        category = comp_dict.get("category", "")
        description = comp_dict.get("desc", "") or comp_dict.get("description", "")
        status = comp_dict.get("status", "Working")
        custom = comp_dict.get("custom", {}) or {}
        custom_json = json.dumps(custom, ensure_ascii=False)
        c.execute(
            "INSERT INTO components(lab_id,parent_id,name,category,description,custom,status) VALUES (?,?,?,?,?,?,?)",
            (lab_id, parent_id, name, category, description, custom_json, status)
        )
        self.conn.commit()
        return c.lastrowid

    def update_component(self, comp_id, comp_dict):
        """
        Update component fields. comp_dict keys: name, category, desc, custom, status, parent_id optional.
        """
        c = self.conn.cursor()
        name = comp_dict.get("name", "")
        category = comp_dict.get("category", "")
        description = comp_dict.get("desc", "") or comp_dict.get("description", "")
        status = comp_dict.get("status", "Working")
        parent_id = comp_dict.get("parent_id", None)
        custom = comp_dict.get("custom", {}) or {}
        custom_json = json.dumps(custom, ensure_ascii=False)
        c.execute(
            "UPDATE components SET parent_id=?, name=?, category=?, description=?, custom=?, status=? WHERE id=?",
            (parent_id, name, category, description, custom_json, status, comp_id)
        )
        self.conn.commit()

    def _fetch_components_flat(self, lab_id):
        c = self.conn.cursor()
        c.execute("SELECT * FROM components WHERE lab_id=? ORDER BY id ASC", (lab_id,))
        rows = c.fetchall()
        out = []
        for r in rows:
            try:
                custom = json.loads(r["custom"] or "{}")
            except Exception:
                custom = {}
            out.append({
                "id": r["id"],
                "lab_id": r["lab_id"],
                "parent_id": r["parent_id"],
                "name": r["name"],
                "category": r["category"],
                "desc": r["description"],
                "custom": custom,
                "status": r["status"]
            })
        return out

    def get_components_tree(self, lab_id):
        """
        Return components as a nested list of dicts (each dict may contain 'children' list).
        """
        flat = self._fetch_components_flat(lab_id)
        nodes = {n["id"]: dict(n, children=[]) for n in flat}
        root_nodes = []
        for n in nodes.values():
            pid = n.get("parent_id")
            if pid and pid in nodes:
                nodes[pid]["children"].append(n)
            else:
                root_nodes.append(n)
        return root_nodes

    def _delete_component_recursive(self, comp_id):
        """
        Delete component and all descendants.
        """
        c = self.conn.cursor()
        # find children
        c.execute("SELECT id FROM components WHERE parent_id=?", (comp_id,))
        rows = c.fetchall()
        for r in rows:
            self._delete_component_recursive(r["id"])
        # delete self
        c.execute("DELETE FROM components WHERE id=?", (comp_id,))
        self.conn.commit()

    def delete_component(self, comp_id):
        self._delete_component_recursive(comp_id)