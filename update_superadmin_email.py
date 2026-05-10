"""
One-time script to update the existing Super Admin email in the database
to iotprofessional01@gmail.com
"""
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import app, db, User

with app.app_context():
    # Find existing super admin
    sa = User.query.filter_by(role='super_admin').first()
    if sa:
        old_email = sa.email
        sa.email = 'iotprofessional01@gmail.com'
        db.session.commit()
        print(f"[OK] Super Admin email updated: '{old_email}' -> 'iotprofessional01@gmail.com'")
    else:
        print("[INFO] No super admin found — will be created with new email when app starts.")
