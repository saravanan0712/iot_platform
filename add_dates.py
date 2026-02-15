import sqlite3
import os

# Define the database path
db_path = r'e:\antigravity\antigravity\iot_platform\instance\iot_platform.db'

print(f"Connecting to database at: {db_path}")

try:
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    # Check existing columns to avoid duplicate column errors
    cursor.execute("PRAGMA table_info(repositories)")
    columns = [row[1] for row in cursor.fetchall()]
    
    if 'start_date' not in columns:
        print("Adding 'start_date' column...")
        cursor.execute("ALTER TABLE repositories ADD COLUMN start_date DATETIME")
    else:
        print("'start_date' column already exists.")

    if 'end_date' not in columns:
        print("Adding 'end_date' column...")
        cursor.execute("ALTER TABLE repositories ADD COLUMN end_date DATETIME")
    else:
        print("'end_date' column already exists.")

    conn.commit()
    print("Migration successful.")

except sqlite3.Error as e:
    print(f"An error occurred: {e}")
finally:
    if conn:
        conn.close()
