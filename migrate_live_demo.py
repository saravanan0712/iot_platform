"""
Migration: Add live_demo_url column to repositories table.
Run once after updating app.py with the new column.
"""
import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(__file__), 'instance', 'iot_platform.db')

def migrate():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    cur.execute("PRAGMA table_info(repositories)")
    cols = [row[1] for row in cur.fetchall()]
    print(f"Current columns: {cols}")

    if 'live_demo_url' not in cols:
        cur.execute("ALTER TABLE repositories ADD COLUMN live_demo_url VARCHAR(500)")
        conn.commit()
        print("SUCCESS: live_demo_url column added to repositories table.")
    else:
        print("INFO: live_demo_url column already exists. No changes made.")

    conn.close()

if __name__ == '__main__':
    migrate()
