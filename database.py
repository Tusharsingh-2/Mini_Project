import hashlib
import os
import sqlite3
import time

DB_PATH = os.environ.get('DATABASE_PATH') or os.path.join(os.path.dirname(__file__), 'vastav.db')

SCHEMA = '''
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS otp_codes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL,
    code TEXT NOT NULL,
    purpose TEXT NOT NULL,
    expires_at INTEGER NOT NULL,
    used INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    media_id TEXT NOT NULL,
    user_id INTEGER,
    user_name TEXT NOT NULL,
    user_email TEXT,
    rating REAL NOT NULL, -- 1 to 5 stars
    headline TEXT,
    review_text TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS media_cache (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    year TEXT, type TEXT, genre TEXT, language TEXT,
    poster TEXT, banner TEXT, plot TEXT, director TEXT, actors TEXT,
    api_rating REAL, raw_json TEXT, category TEXT, updated_at INTEGER,
    runtime INTEGER
);
'''

def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn

def _run(sql, params=(), fetch=None):
    conn = get_db()
    try:
        cur = conn.execute(sql, params)
        conn.commit()
        if fetch == 'one':
            row = cur.fetchone()
            return dict(row) if row else None
        if fetch == 'all':
            return [dict(r) for r in cur.fetchall()]
        return cur.lastrowid
    finally:
        conn.close()

def init_db():
    conn = get_db()
    conn.executescript(SCHEMA)
    if 'runtime' not in {r['name'] for r in conn.execute("PRAGMA table_info(media_cache)")}:
        conn.execute("ALTER TABLE media_cache ADD COLUMN runtime INTEGER")
    conn.commit()
    conn.close()

def _email(email):
    return email.strip().lower()

def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode('utf-8')).hexdigest()

def create_user(name, email, password):
    email = _email(email)
    uid = _run("INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?)",
               (name, email, hash_password(password)))
    return {"id": uid, "name": name, "email": email}

def get_user_by_email(email):
    return _run("SELECT * FROM users WHERE LOWER(email) = ?", (_email(email),), 'one')

def verify_user_credentials(email, password):
    user = get_user_by_email(email)
    if user and user['password_hash'] == hash_password(password):
        return {"id": user['id'], "name": user['name'], "email": user['email']}
    return None

def update_user_password(email, new_password):
    _run("UPDATE users SET password_hash = ? WHERE LOWER(email) = ?",
         (hash_password(new_password), _email(email)))

def store_otp(email, code, purpose, expiry_seconds=300):
    email = _email(email)
    _run("UPDATE otp_codes SET used = 1 WHERE email = ? AND purpose = ?", (email, purpose))
    _run("INSERT INTO otp_codes (email, code, purpose, expires_at) VALUES (?, ?, ?, ?)",
         (email, code, purpose, int(time.time()) + expiry_seconds))

def verify_otp(email, code, purpose):
    row = _run("""SELECT id FROM otp_codes
                  WHERE LOWER(email) = ? AND code = ? AND purpose = ? AND used = 0 AND expires_at >= ?
                  ORDER BY id DESC LIMIT 1""",
               (_email(email), code.strip(), purpose, int(time.time())), 'one')
    if not row:
        return False
    _run("UPDATE otp_codes SET used = 1 WHERE id = ?", (row['id'],))
    return True

def add_review(media_id, user_id, user_name, user_email, rating, headline, review_text):
    return _run("""INSERT INTO reviews (media_id, user_id, user_name, user_email, rating, headline, review_text)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (media_id, user_id, user_name, user_email, rating, headline, review_text))

def get_reviews_for_media(media_id):
    return _run("""SELECT id, media_id, user_name, rating, headline, review_text, created_at
                   FROM reviews WHERE media_id = ? ORDER BY id DESC""", (media_id,), 'all')

def get_media_review_stats(media_id):
    row = _run("SELECT COUNT(*) AS count, AVG(rating) AS avg_rating FROM reviews WHERE media_id = ?",
               (media_id,), 'one')
    if row and row['count'] > 0:
        return {"count": row['count'], "avg_rating": round(float(row['avg_rating']), 1)}
    return {"count": 0, "avg_rating": None}
