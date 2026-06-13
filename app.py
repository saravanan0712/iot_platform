
import os
import shutil
import random
import string
import logging
from datetime import datetime, timedelta
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, flash, abort, send_from_directory, current_app, session
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from flask_mail import Mail, Message

# Configuration
class Config:
    SECRET_KEY = os.environ.get('SECRET_KEY') or 'enterprise-secure-key-change-in-production'

    database_url = os.environ.get("DATABASE_URL")

    if database_url and database_url.startswith("postgres://"):
        database_url = database_url.replace("postgres://", "postgresql://", 1)

    SQLALCHEMY_DATABASE_URI = database_url or 'sqlite:///iot_platform.db'

    SQLALCHEMY_TRACK_MODIFICATIONS = False
    UPLOAD_FOLDER = os.path.join(os.getcwd(), 'user_data')
    MAX_CONTENT_LENGTH = 100 * 1024 * 1024  # 100MB Max Upload
    
    # Email Configuration
    # Email Configuration
    MAIL_SERVER = 'smtp.gmail.com'
    MAIL_PORT = 587
    MAIL_USE_TLS = True
    MAIL_USERNAME = os.environ.get('MAIL_USERNAME') or 'iotprofessional01@gmail.com'
    MAIL_PASSWORD = os.environ.get('MAIL_PASSWORD') or 'snbp dxux qole fpgu'
    MAIL_DEFAULT_SENDER = MAIL_USERNAME
    # MAIL_DEBUG = True # Uncomment for debugging

# Initialize Flask App
app = Flask(__name__)
app.config.from_object(Config)

# Initialize Extensions
db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'
login_manager.login_message_category = 'info'
mail = Mail(app)

# Ensure upload directory exists
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

@app.context_processor
def inject_now():
    return {'server_now': datetime.utcnow()}

# --------------------------------------------------------------------------
# DATABASE MODELS
# --------------------------------------------------------------------------

class User(UserMixin, db.Model):
    __tablename__ = 'users'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(20), nullable=False, default='user')  # user, admin, super_admin
    status = db.Column(db.String(20), default='pending')  # pending, approved, rejected
    
    # User Blocking Fields (Super Admin Governance)
    is_blocked = db.Column(db.Boolean, default=False, nullable=False)
    blocked_at = db.Column(db.DateTime, nullable=True)
    blocked_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    
    # Password Reset Fields
    reset_otp = db.Column(db.String(6), nullable=True)
    reset_otp_expiry = db.Column(db.DateTime, nullable=True)
    
    # Relationships
    repositories = db.relationship('Repository', backref='owner', lazy=True)
    
    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

class Repository(db.Model):
    __tablename__ = 'repositories'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text, nullable=False)
    # overview = db.Column(db.Text, nullable=True) # Publicly visible (Deprecated/re-purposed)
    # working = db.Column(db.Text, nullable=True)  # Publicly visible (Deprecated/re-purposed)
    manager_name = db.Column(db.String(100), nullable=False)
    created_by_name = db.Column(db.String(100), nullable=False) # Store name at creation time
    owner_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    
    # Detailed Project Info
    overview = db.Column(db.Text, nullable=True)
    working = db.Column(db.Text, nullable=True)
    live_demo_url = db.Column(db.String(500), nullable=True)  # HTTPS only, validated on save
    
    start_date = db.Column(db.DateTime, nullable=True)
    end_date = db.Column(db.DateTime, nullable=True) # Calculated on approval

    # Timer & Duration Logic
    duration_months = db.Column(db.Integer, default=6) # Default 6 months
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    approved_at = db.Column(db.DateTime, nullable=True) # Timer starts here
    last_updated = db.Column(db.DateTime, default=datetime.utcnow)
    
    status = db.Column(db.String(20), default='pending') # pending, approved, denied
    
    # Relationships
    files = db.relationship('RepoFile', backref='repository', cascade='all, delete-orphan', passive_deletes=True, lazy=True)
    access_grants = db.relationship('SourceAccess', backref='repository', cascade='all, delete-orphan', passive_deletes=True, lazy=True)
    members = db.relationship('ProjectMember', backref='project', cascade='all, delete-orphan', passive_deletes=True, lazy=True)
    access_requests = db.relationship('SourceCodeAccessRequest', backref='repository', cascade='all, delete-orphan', passive_deletes=True, lazy=True)

    @property
    def days_remaining(self):
        if not self.end_date:
            return None
        remaining = (self.end_date - datetime.utcnow()).days
        return remaining

    @property
    def timer_status(self):
        if not self.approved_at or not self.end_date:
            return "Pending Approval"
        
        now = datetime.utcnow()
        if now > self.end_date:
            return "Expired"
        
        days = self.days_remaining
        if days is not None and days <= 7:
            return "Near Expiry"
            
        return "Active"

class RepoFile(db.Model):
    __tablename__ = 'repository_files'
    id = db.Column(db.Integer, primary_key=True)
    repo_id = db.Column(db.Integer, db.ForeignKey('repositories.id'), nullable=False)
    file_path = db.Column(db.String(300), nullable=False)
    filename = db.Column(db.String(150), nullable=False)
    file_type = db.Column(db.String(50))
    section = db.Column(db.String(20), nullable=False) # generic bucket or source_code
    uploaded_at = db.Column(db.DateTime, default=datetime.utcnow)

class SourceAccess(db.Model):
    __tablename__ = 'source_code_access'
    id = db.Column(db.Integer, primary_key=True)
    repo_id = db.Column(db.Integer, db.ForeignKey('repositories.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    granted_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False) # Admin ID
    granted_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Relationships for easy template access
    user = db.relationship('User', foreign_keys=[user_id], backref='source_access_grants')
    granted_by_user = db.relationship('User', foreign_keys=[granted_by])

class ProjectMember(db.Model):
    __tablename__ = 'project_members'
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey('repositories.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    added_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True) # Admin/Owner who added member
    role = db.Column(db.String(20), default='member') # member, lead
    joined_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    user = db.relationship('User', foreign_keys=[user_id], backref='project_memberships')

class SourceCodeAccessRequest(db.Model):
    __tablename__ = 'source_access_requests'
    id = db.Column(db.Integer, primary_key=True)
    repo_id = db.Column(
        db.Integer,
        db.ForeignKey('repositories.id', ondelete='CASCADE'),
        nullable=False
    )
    requester_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    status = db.Column(db.String(20), default='pending')  # pending, approved, rejected
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    message = db.Column(db.Text, nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)

    requester = db.relationship('User', foreign_keys=[requester_id], backref='source_requests')

class RepositoryRequest(db.Model):
    __tablename__ = 'repository_requests'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    repo_name = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text, nullable=False)
    manager_name = db.Column(db.String(100), nullable=False)
    duration_months = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(20), default='pending')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    user = db.relationship('User', backref='repo_requests')

class Notification(db.Model):
    __tablename__ = 'notifications'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    message = db.Column(db.String(500), nullable=False)
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    notification_type = db.Column(db.String(50), nullable=True) # deadline, access_granted, system
    project_id = db.Column(db.Integer, nullable=True)

class PasswordResetOTP(db.Model):
    __tablename__ = 'password_reset_otp'
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), nullable=False)
    otp_hash = db.Column(db.String(256), nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    used = db.Column(db.Boolean, default=False)

# --------------------------------------------------------------------------
# HELPER FUNCTIONS & DECORATORS
# --------------------------------------------------------------------------

def generate_otp():
    return ''.join(random.choices(string.digits, k=6))

def send_otp_email(email, otp):
    msg = Message('Password Reset OTP - IoT Platform', recipients=[email])
    msg.body = f'''Hello,

You have requested to reset your password.
Your OTP is: {otp}

This OTP is valid for 5 minutes. DO NOT share this with anyone.

If you did not request this, please ignore this email.

Regards,
IoT Platform Team
'''
    try:
        mail.send(msg)
        return True
    except Exception as e:
        print(f"Email Error: {e}")
        return False

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role not in ['admin', 'super_admin']:
            abort(403)
        return f(*args, **kwargs)
    return decorated_function

def super_admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role != 'super_admin':
            abort(403)
        return f(*args, **kwargs)
    return decorated_function

@app.context_processor
def inject_now():
    return {'now': datetime.utcnow()}

def send_account_approved_email(user):
    msg = Message('Account Approved - IoT Platform', recipients=[user.email])
    msg.body = f'''Hello {user.name},
Congratulations! Your account has been approved by the Administrator.
You can now log in to the Intelligent IoT Management Platform.

Login here: {url_for('login', _external=True)}

Regards,
IoT Platform Team
'''
    try:
        mail.send(msg)
        return True
    except Exception as e:
        print(f"Email Error: {e}")
        return False

def send_repo_approved_email(user, repo_name):
    msg = Message('Project Approved - IoT Platform', recipients=[user.email])
    msg.body = f'''Hello {user.name},

Good news! Your project request for "{repo_name}" has been APPROVED by the Administrator.
You can now access your repository and start collaborating.

Dashboard: {url_for('user_dashboard', _external=True)}

Regards,
IoT Platform Team
'''
    try:
        mail.send(msg)
        return True
    except Exception as e:
        print(f"Email Error: {e}")
        return False

# --------------------------------------------------------------------------
# AUTH ROUTES
# --------------------------------------------------------------------------

@app.route('/')
def index():
    if current_user.is_authenticated:
        return redirect(url_for('user_dashboard'))
    return redirect(url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('user_dashboard'))
        
    if request.method == 'POST':
        email = request.form.get('email')
        password = request.form.get('password')
        user = User.query.filter_by(email=email).first()
        
        if user and user.check_password(password):
            # Check if account is blocked
            if user.is_blocked:
                flash('Your account has been blocked. Please contact the Super Admin.', 'danger')
                return render_template('auth/login.html')
            if user.status != 'approved' and user.role != 'super_admin':
                flash('Account pending approval or has been rejected.', 'warning')
                return render_template('auth/login.html')
            login_user(user)
            flash(f'Welcome back, {user.name}!', 'success')
            if user.role == 'super_admin':
                return redirect(url_for('super_admin_dashboard'))
            if user.role == 'admin':
                return redirect(url_for('admin_dashboard'))
            return redirect(url_for('user_dashboard'))
        else:
            flash('Invalid email or password.', 'danger')
            
    return render_template('auth/login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('user_dashboard'))
    
    if request.method == 'POST':
        name = request.form.get('name')
        email = request.form.get('email')
        password = request.form.get('password')
        
        if User.query.filter_by(email=email).first():
            flash('Email already registered.', 'warning')
            return redirect(url_for('register'))
            
        user = User(name=name, email=email)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        flash('Your registration request has been submitted and is awaiting administrator approval.', 'success')
        return redirect(url_for('login'))
        
    return render_template('auth/register.html')

@app.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    if current_user.is_authenticated:
        return redirect(url_for('user_dashboard'))
        
    if request.method == 'POST':
        email = request.form.get('email')
        user = User.query.filter_by(email=email).first()
        
        if user:
            # Generate OTP
            otp = generate_otp()
            otp_hash = generate_password_hash(otp)
            expires_at = datetime.utcnow() + timedelta(minutes=5)
            
            # Store in DB
            reset_entry = PasswordResetOTP(email=email, otp_hash=otp_hash, expires_at=expires_at)
            db.session.add(reset_entry)
            db.session.commit()
            
            # Send Email
            if send_otp_email(email, otp):
                flash('OTP sent to your email address.', 'info')
                session['reset_email'] = email # Store email in session for verification step
                return redirect(url_for('verify_otp'))
            else:
                flash('Error sending email. Please try again later.', 'danger')
        else:
            # Security: Don't reveal account existence, but for UX we might say "If account exists..."
            # For this internal enterprise app, explicit is often preferred, but let's be secure-ish.
            flash('If an account exists with that email, an OTP has been sent.', 'info')
            # For testing, we might want to know if it failed. 
            # flash('Email not found.', 'warning') # Uncomment for debugging
            
    return render_template('auth/forgot_password.html')

@app.route('/verify-otp', methods=['GET', 'POST'])
def verify_otp():
    email = session.get('reset_email')
    if not email:
        flash('Session expired. Please start over.', 'warning')
        return redirect(url_for('forgot_password'))
        
    if request.method == 'POST':
        otp_input = request.form.get('otp')
        new_password = request.form.get('new_password')
        
        # Find valid OTP entry
        otp_entry = PasswordResetOTP.query.filter_by(email=email, used=False).order_by(PasswordResetOTP.expires_at.desc()).first()
        
        if otp_entry and check_password_hash(otp_entry.otp_hash, otp_input):
            if datetime.utcnow() > otp_entry.expires_at:
                flash('OTP has expired. Please request a new one.', 'danger')
                return redirect(url_for('forgot_password'))
                
            # valid OTP, update password
            user = User.query.filter_by(email=email).first()
            if user:
                user.set_password(new_password)
                otp_entry.used = True
                db.session.commit()
                flash('Password reset successfully. Please login.', 'success')
                session.pop('reset_email', None)
                return redirect(url_for('login'))
        else:
            flash('Invalid OTP.', 'danger')
            
    return render_template('auth/verify_otp.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    flash('Successfully logged out.', 'info')
    return redirect(url_for('login'))

# --------------------------------------------------------------------------
# DASHBOARD ROUTES
# --------------------------------------------------------------------------

@app.route('/dashboard')
@login_required
def user_dashboard():
    # User Block Check
    if current_user.status == 'blocked': # Check status, not is_blocked property just to be safe with model
        flash('ACCOUNT RESTRICTED: You can only view your existing projects. Contact Super Admin.', 'danger')
        
    # My Managed Repositories (Own)
    my_repos = Repository.query.filter_by(owner_id=current_user.id).all()

    # Build per-project can_delete list for template
    def _can_delete(repo):
        owner = repo.owner
        if current_user.role == 'user':
            return repo.owner_id == current_user.id
        elif current_user.role == 'admin':
            return (repo.owner_id == current_user.id or owner.role == 'user')
        elif current_user.role == 'super_admin':
            return owner.role in ['user', 'admin']
        return False

    my_projects = [{'repo': r, 'can_delete': _can_delete(r)} for r in my_repos]

    # Explore Projects (Others' Approved Projects)
    all_projects = Repository.query.filter(Repository.status=='approved', Repository.owner_id != current_user.id).all()

    return render_template('dashboards/user_dashboard.html',
                         my_projects=my_projects,
                         all_projects=all_projects,
                         blocked=(current_user.status == 'blocked'))

@app.route('/admin/dashboard')
@admin_required
def admin_dashboard():
    # Admin Dashboard - Project Management Focus
    
    # Stats
    pending_requests = User.query.filter_by(status='pending').all()
    project_requests = RepositoryRequest.query.filter_by(status='pending').all()
    all_projects = Repository.query.all()
    total_users = User.query.count()
    
    # User Management Context
    admins = User.query.filter(User.role.in_(['admin', 'super_admin'])).order_by(User.role.desc()).all()
    all_users = User.query.all()
    
    return render_template('dashboards/admin_dashboard.html', 
                           pending_requests=pending_requests,
                           project_requests=project_requests,
                           all_projects=all_projects,
                           admins=admins,
                           all_users=all_users,
                           total_users=total_users)

@app.route('/super-admin/dashboard')
@super_admin_required
def super_admin_dashboard():
    # Super Admin - User & Admin Management
    
    admins = User.query.filter(User.role.in_(['admin', 'super_admin'])).order_by(User.role.desc()).all()
    all_users = User.query.all()
    source_requests = SourceCodeAccessRequest.query.filter_by(status='pending').all()
    all_projects = Repository.query.all()
    
    # All ACTIVE source code access grants (for revoke functionality)
    active_grants = SourceAccess.query.all()
    
    return render_template('dashboards/super_admin_dashboard.html',
                           admins=admins,
                           all_users=all_users,
                           source_requests=source_requests,
                           all_projects=all_projects,
                           active_grants=active_grants)

@app.route('/request-access/<int:repo_id>')
@login_required
def request_source_access(repo_id):
    repo = Repository.query.get_or_404(repo_id)
    
    # Check if already requested
    existing = SourceCodeAccessRequest.query.filter_by(repo_id=repo_id, requester_id=current_user.id, status='pending').first()
    if existing:
        flash('You already have a pending request for this repository.', 'warning')
        return redirect(url_for('user_dashboard'))
        
    # Check if already has access
    access = SourceAccess.query.filter_by(repo_id=repo_id, user_id=current_user.id).first()
    if access:
        flash('You already have access to this source code.', 'info')
        return redirect(url_for('user_dashboard'))

    req = SourceCodeAccessRequest(repo_id=repo_id, requester_id=current_user.id)
    db.session.add(req)
    db.session.commit()
    flash('Source code access request sent to Super Admin.', 'success')
    return redirect(url_for('user_dashboard'))

@app.route('/super-admin/source-request/<int:req_id>/<action>')
@super_admin_required
def handle_source_request(req_id, action):
    req = SourceCodeAccessRequest.query.get_or_404(req_id)
    
    if action == 'approve':
        req.status = 'approved'
        req.reviewed_by = current_user.id
        req.reviewed_at = datetime.utcnow()
        
        # Grant Access
        access = SourceAccess(repo_id=req.repo_id, user_id=req.requester_id, granted_by=current_user.id)
        db.session.add(access)
        
        # Notify (implied)
        flash(f'Access granted to {req.requester.name} for {req.repository.name}.', 'success')
        
    elif action == 'reject':
        req.status = 'rejected'
        req.reviewed_by = current_user.id
        req.reviewed_at = datetime.utcnow()
        flash('Request rejected.', 'warning')
        
    db.session.commit()
    return redirect(url_for('super_admin_dashboard'))

@app.route('/super-admin/revoke-access/<int:grant_id>', methods=['POST'])
@super_admin_required
def revoke_source_access(grant_id):
    """
    Super Admin: Revoke a previously granted source code access.
    Deletes the SourceAccess record so the user loses access immediately.
    Also resets any linked approved request so the user may re-apply.
    """
    grant = SourceAccess.query.get_or_404(grant_id)
    
    # Eager load for flash message before deletion
    user_name = grant.user.name
    repo_name = grant.repository.name
    repo_id   = grant.repo_id
    user_id   = grant.user_id

    # Reset the linked approved request so the user can request again if needed
    linked_req = SourceCodeAccessRequest.query.filter_by(
        repo_id=repo_id,
        requester_id=user_id,
        status='approved'
    ).first()
    if linked_req:
        linked_req.status = 'revoked'  # Mark as revoked (not pending) so history is kept
        
    db.session.delete(grant)
    db.session.commit()
    
    app.logger.info(
        f"[ACCESS REVOKED] Super Admin {current_user.name} revoked "
        f"source code access for {user_name} on repo '{repo_name}' "
        f"at {datetime.utcnow().isoformat()}"
    )
    flash(f'Source code access for "{user_name}" on "{repo_name}" has been revoked.', 'warning')
    return redirect(url_for('super_admin_dashboard'))

# --------------------------------------------------------------------------
# PROJECT MANAGEMENT ROUTES
# --------------------------------------------------------------------------

@app.route('/project/request', methods=['POST'])
@login_required
def request_repo():
    if current_user.status == 'blocked': abort(403)
    
    name = request.form.get('name')
    description = request.form.get('description')
    manager = request.form.get('manager')
    duration = request.form.get('duration', type=int)
    
    req = RepositoryRequest(
        user_id=current_user.id,
        repo_name=name,
        description=description,
        manager_name=manager,
        duration_months=duration
    )
    db.session.add(req)
    db.session.commit()
    flash('Project creation request submitted to Administrator.', 'success')
    return redirect(url_for('user_dashboard'))

@app.route('/admin/repo-request/<int:req_id>/<action>')
@admin_required
def handle_repo_request(req_id, action):
    req = RepositoryRequest.query.get_or_404(req_id)
    
    if action == 'approve':
        # Calculate Dates
        start_date = datetime.utcnow()
        end_date = start_date + timedelta(days=req.duration_months * 30)

        # Create Repository
        repo = Repository(
            name=req.repo_name,
            description=req.description,
            manager_name=req.manager_name,
            created_by_name=req.user.name, # Store name
            owner_id=req.user_id,
            duration_months=req.duration_months,
            status='approved',
            approved_at=start_date,
            start_date=start_date,
            end_date=end_date
        )
        db.session.add(repo)
        
        # Create Folders
        base_path = os.path.join(app.config['UPLOAD_FOLDER'], str(req.user_id), secure_filename(req.repo_name))
        os.makedirs(base_path, exist_ok=True)
            
        req.status = 'approved'
        # send_repo_approved_email(req.user, req.repo_name) # Ensure this function exists or comment out if not
        flash(f'Project "{req.repo_name}" approved and created.', 'success')
        
    elif action == 'reject':
        req.status = 'rejected'
        flash('Project request rejected.', 'info')
        
    elif action == 'remove':
        db.session.delete(req)
        flash('Request removed.', 'warning')
        
    db.session.commit()
    return redirect(url_for('admin_dashboard'))

@app.route('/project/delete/<int:repo_id>', methods=['POST'])
@login_required
def delete_repo(repo_id):
    """
    Secure project deletion endpoint with strict role-based access control.

    RBAC Matrix:
      - User       : Can delete ONLY their own projects.
      - Admin      : Can delete own projects + projects owned by Users.
                     CANNOT delete projects owned by other Admins or Super Admins.
      - Super Admin: Can delete projects owned by Users or Admins.
                     CANNOT delete any Super Admin project (including their own).

    Security:
      - POST-only to prevent CSRF via link-clicking.
      - All attempts (authorized and unauthorized) are logged.
      - Returns HTTP 403 on unauthorized access.
    """
    repo = Repository.query.get_or_404(repo_id)
    owner = repo.owner  # Eager-load owner for role checks

    # -----------------------------------------------------------------------
    # ROLE-BASED DELETION PERMISSION LOGIC
    # -----------------------------------------------------------------------
    is_authorized = False

    if current_user.role == 'user':
        # USER: Can only delete their own projects.
        # Cannot delete projects created by other users, admins, or super admins.
        if repo.owner_id == current_user.id:
            is_authorized = True

    elif current_user.role == 'admin':
        # ADMIN: Can delete own projects and projects owned by regular Users.
        # CANNOT delete projects owned by other Admins or Super Admins.
        if repo.owner_id == current_user.id:
            is_authorized = True
        elif owner.role == 'user':
            is_authorized = True
        # Explicitly denied: owner.role == 'admin' (other admin) or 'super_admin'

    elif current_user.role == 'super_admin':
        # SUPER ADMIN: Can delete projects owned by Users or Admins.
        # CANNOT delete Super Admin projects (system integrity protection).
        if owner.role == 'user':
            is_authorized = True
        elif owner.role == 'admin':
            is_authorized = True
        # Explicitly denied: owner.role == 'super_admin' (including own projects)

    # -----------------------------------------------------------------------
    # AUDIT LOGGING — Log ALL attempts regardless of outcome
    # -----------------------------------------------------------------------
    log_msg = (
        f"[PROJECT DELETION] "
        f"Actor: {current_user.name} (ID={current_user.id}, Role={current_user.role}) | "
        f"Target: Repo ID={repo.id}, Name='{repo.name}', "
        f"Owner: {owner.name} (ID={owner.id}, Role={owner.role}) | "
        f"Authorized: {is_authorized} | "
        f"Timestamp: {datetime.utcnow().isoformat()}"
    )

    if not is_authorized:
        app.logger.warning(f"[ACCESS DENIED] {log_msg}")
        flash('Access Denied: You do not have permission to delete this project.', 'danger')
        abort(403)

    app.logger.info(f"[AUTHORIZED] {log_msg}")

    # -----------------------------------------------------------------------
    # EXECUTE DELETION
    # -----------------------------------------------------------------------
    try:
        repo_name = repo.name  # Capture before deletion
        # Cascade delete handles: RepoFile, SourceAccess, ProjectMember records
        db.session.delete(repo)
        db.session.commit()

        # Optionally clean up uploaded files from disk
        shutil.rmtree(
            os.path.join(app.config['UPLOAD_FOLDER'], str(owner.id), secure_filename(repo_name)),
            ignore_errors=True
        )

        flash(f'Project "{repo_name}" has been permanently deleted.', 'success')
        app.logger.info(f"[DELETION COMPLETE] Repo '{repo_name}' (ID={repo_id}) deleted by {current_user.name}.")

    except Exception as e:
        db.session.rollback()
        app.logger.error(f"[DELETION ERROR] Repo ID={repo_id} | Error: {str(e)}")
        flash(f'Error deleting project: {str(e)}', 'danger')

    if current_user.role in ['admin', 'super_admin']:
        return redirect(url_for('admin_dashboard'))
    return redirect(url_for('user_dashboard'))

@app.route('/project/edit/<int:repo_id>', methods=['GET', 'POST'])
@login_required
def edit_repo(repo_id):
    repo = Repository.query.get_or_404(repo_id)
    
    # Permission Check
    # 1. User can edit OWN project
    # 2. Admin/Super Admin can edit ANY project
    
    is_authorized = False
    if current_user.role in ['admin', 'super_admin']:
        is_authorized = True
    elif repo.owner_id == current_user.id:
        is_authorized = True
        
    if not is_authorized:
        abort(403)
        
    if request.method == 'POST':
        repo.name = request.form.get('name')
        repo.manager_name = request.form.get('manager')
        repo.description = request.form.get('description')

        # --- Live Demo URL Validation (HTTPS only, XSS prevention) ---
        demo_url = request.form.get('live_demo_url', '').strip()
        if demo_url:
            # Must start with https://
            if not demo_url.startswith('https://'):
                flash('Live Demo URL must start with https://', 'danger')
                return render_template('project/edit_project.html', repo=repo)
            # Block XSS patterns
            lower = demo_url.lower()
            if 'javascript:' in lower or '<script' in lower or 'data:' in lower:
                flash('Invalid Live Demo URL — potential security risk detected.', 'danger')
                return render_template('project/edit_project.html', repo=repo)
            repo.live_demo_url = demo_url
        else:
            # Allow clearing the demo URL
            repo.live_demo_url = None

        repo.last_updated = datetime.utcnow()
        db.session.commit()
        flash('Project updated successfully.', 'success')
        return redirect(url_for('view_repo', repo_id=repo.id))
        
    return render_template('project/edit_project.html', repo=repo)

@app.route('/project/<int:repo_id>')
@login_required
def view_repo(repo_id):
    repo = Repository.query.get_or_404(repo_id)
    files = RepoFile.query.filter_by(repo_id=repo_id).all()
    members = ProjectMember.query.filter_by(project_id=repo_id).all()
    owner = repo.owner

    # Permission Checks
    is_owner = (repo.owner_id == current_user.id)
    is_admin = (current_user.role in ['admin', 'super_admin'])
    can_manage = (is_owner or is_admin)

    is_member = bool(ProjectMember.query.filter_by(project_id=repo_id, user_id=current_user.id).first())

    # Source Access Check
    has_source_access = False
    if can_manage:
        has_source_access = True
    elif SourceAccess.query.filter_by(repo_id=repo_id, user_id=current_user.id).first():
        has_source_access = True

    # -----------------------------------------------------------------------
    # DELETE PERMISSION CHECK (mirrors delete_repo RBAC logic)
    # -----------------------------------------------------------------------
    can_delete = False
    if current_user.role == 'user':
        can_delete = (repo.owner_id == current_user.id)
    elif current_user.role == 'admin':
        can_delete = (repo.owner_id == current_user.id or owner.role == 'user')
    elif current_user.role == 'super_admin':
        can_delete = (owner.role in ['user', 'admin'])  # Cannot delete super_admin projects

    return render_template('project/view_project.html',
                           repo=repo,
                           files=files,
                           members=members,
                           can_manage=can_manage,
                           is_member=is_member,
                           has_source_access=has_source_access,
                           can_delete=can_delete)

@app.route('/project/<int:repo_id>/upload', methods=['POST'])
@login_required
def upload_file(repo_id):
    repo = Repository.query.get_or_404(repo_id)
    
    # Ownership Check (Admins also allowed)
    if repo.owner_id != current_user.id and current_user.role not in ['admin', 'super_admin']:
        # Check membership
        member = ProjectMember.query.filter_by(project_id=repo_id, user_id=current_user.id).first()
        if not member:
            abort(403)
        
    file = request.files.get('file')
    section = "general" # Default section for now
    
    if file:
        filename = secure_filename(file.filename)
        user_path = str(repo.owner_id)
        repo_path = secure_filename(repo.name)
        save_dir = os.path.join(app.config['UPLOAD_FOLDER'], user_path, repo_path)
        os.makedirs(save_dir, exist_ok=True)
        
        file.save(os.path.join(save_dir, filename))
        
        new_file = RepoFile(
            repo_id=repo_id,
            file_path=os.path.join(user_path, repo_path, filename),
            filename=filename,
            file_type=filename.split('.')[-1],
            section=section
        )
        db.session.add(new_file)
        db.session.commit()
        flash('File uploaded successfully.', 'success')
        
    return redirect(url_for('view_repo', repo_id=repo_id))

@app.route('/project/<int:repo_id>/download/<int:file_id>')
@login_required
def download_file(repo_id, file_id):
    repo = Repository.query.get_or_404(repo_id)
    file = RepoFile.query.get_or_404(file_id)
    
    # Access Control Logic
    # 1. Owner & Super Admin: Always Allow
    # 2. Project Members: Always Allow (Collaboration)
    # 3. Granted Access: Allow
    
    is_allowed = False
    
    # Check 1: Owner / Super Admin
    if repo.owner_id == current_user.id or current_user.role == 'super_admin':
        is_allowed = True
        
    # Check 2: Member
    elif ProjectMember.query.filter_by(project_id=repo_id, user_id=current_user.id).first():
        is_allowed = True
        
    # Check 3: Granted Source Access (Even if not member)
    elif SourceAccess.query.filter_by(repo_id=repo_id, user_id=current_user.id).first():
        is_allowed = True
        
    if not is_allowed:
        abort(403)
        
    # Serve File
    # storage structure: UPLOAD_FOLDER / user_id / repo_name / filename
    # file.file_path in DB is relative: user_id/repo_name/filename
    
    directory = os.path.dirname(os.path.join(app.config['UPLOAD_FOLDER'], file.file_path))
    return send_from_directory(directory, file.filename, as_attachment=True)

@app.route('/project/<int:repo_id>/members/add', methods=['POST'])
@login_required
def add_member(repo_id):
    repo = Repository.query.get_or_404(repo_id)
    
    # Only Owner or Admin can add members
    if repo.owner_id != current_user.id and current_user.role not in ['admin', 'super_admin']:
        abort(403)
        
    email = request.form.get('email')
    user = User.query.filter_by(email=email).first()
    
    if not user:
        flash('User not found.', 'danger')
    elif ProjectMember.query.filter_by(project_id=repo_id, user_id=user.id).first():
        flash('User is already a member.', 'warning')
    else:
        member = ProjectMember(project_id=repo_id, user_id=user.id, added_by=current_user.id)
        db.session.add(member)
        db.session.commit()
        flash(f'{user.name} added to the project.', 'success')
        
    return redirect(url_for('view_repo', repo_id=repo_id))

@app.route('/project/<int:repo_id>/members/remove/<int:user_id>')
@login_required
def remove_member(repo_id, user_id):
    repo = Repository.query.get_or_404(repo_id)
    
    # Only Owner or Admin can remove members
    if repo.owner_id != current_user.id and current_user.role not in ['admin', 'super_admin']:
        # Users can remove themselves? Maybe. But requirements stay strict.
        abort(403)
        
    member = ProjectMember.query.filter_by(project_id=repo_id, user_id=user_id).first()
    if member:
        db.session.delete(member)
        db.session.commit()
        flash('Member removed.', 'info')
    else:
        flash('Member not found.', 'danger')
        
    return redirect(url_for('view_repo', repo_id=repo_id))

# --------------------------------------------------------------------------
# ADMIN & USER MANAGEMENT ROUTES
# --------------------------------------------------------------------------

@app.route('/admin/user-status/<int:user_id>/<action>')
@admin_required
def handle_user_status(user_id, action):
    user = User.query.get_or_404(user_id)
    
    if action == 'approve':
        user.status = 'approved'
        send_account_approved_email(user)
        flash(f'User {user.name} approved.', 'success')
    elif action == 'reject':
        user.status = 'rejected'
        flash(f'User {user.name} rejected.', 'warning')
    elif action == 'promote':
        if current_user.role != 'super_admin':
            flash('Only Super Admin can promote users.', 'danger')
        else:
            user.role = 'admin'
            flash(f'User {user.name} promoted to Admin.', 'success')
    elif action == 'demote':
        if current_user.role != 'super_admin':
            flash('Only Super Admin can demote users.', 'danger')
        elif user.role == 'super_admin':
            flash('Cannot demote Super Admin.', 'danger')
        else:
            user.role = 'user'
            flash(f'User {user.name} demoted to User.', 'warning')
            
    db.session.commit()
    return redirect(url_for('admin_dashboard'))

@app.route('/super-admin/block-user/<int:user_id>/<action>', methods=['POST'])
@super_admin_required
def block_user(user_id, action):
    """
    Super Admin can block or unblock any user.
    Rules:
      - Cannot block yourself.
      - Cannot block another Super Admin.
    """
    target = User.query.get_or_404(user_id)

    if target.id == current_user.id:
        flash('You cannot block yourself.', 'danger')
        return redirect(url_for('super_admin_dashboard'))

    if target.role == 'super_admin':
        flash('Super Admin accounts cannot be blocked.', 'danger')
        return redirect(url_for('super_admin_dashboard'))

    try:
        if action == 'block':
            target.is_blocked = True
            target.blocked_at = datetime.utcnow()
            target.blocked_by = current_user.id
            db.session.commit()
            app.logger.warning(
                f"[USER BLOCKED] Super Admin {current_user.name} blocked "
                f"{target.name} (ID={target.id}) at {datetime.utcnow().isoformat()}"
            )
            flash(f'User "{target.name}" has been blocked successfully.', 'warning')
        elif action == 'unblock':
            target.is_blocked = False
            target.blocked_at = None
            target.blocked_by = None
            db.session.commit()
            app.logger.info(
                f"[USER UNBLOCKED] Super Admin {current_user.name} unblocked "
                f"{target.name} (ID={target.id}) at {datetime.utcnow().isoformat()}"
            )
            flash(f'User "{target.name}" has been unblocked successfully.', 'success')
        else:
            flash('Invalid action.', 'danger')
    except Exception as e:
        db.session.rollback()
        app.logger.error(f"[BLOCK ERROR] User ID={user_id} | Error: {str(e)}")
        flash(f'Error updating user status: {str(e)}', 'danger')

    return redirect(url_for('super_admin_dashboard'))


@app.route('/admin/delete-user/<int:user_id>')
@super_admin_required
def delete_user(user_id):
    user = User.query.get_or_404(user_id)
    
    if user.role == 'super_admin':
        flash('Cannot delete Super Admin.', 'danger')
        return redirect(url_for('super_admin_dashboard'))
        
    try:
        # Delete user (Cascading delete for repos should be handled by DB or manually if needed)
        # For this implementation, we just delete the user.
        db.session.delete(user)
        db.session.commit()
        flash(f'User {user.name} has been deleted.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error deleting user: {str(e)}', 'danger')
        
    return redirect(url_for('super_admin_dashboard'))

# --------------------------------------------------------------------------
# ERROR HANDLERS
# --------------------------------------------------------------------------

@app.errorhandler(403)
def forbidden_error(error):
    return render_template('errors/403.html'), 403

@app.errorhandler(404)
def not_found_error(error):
    return render_template('errors/404.html'), 404

# --------------------------------------------------------------------------
# MAIN ENTRY POINT
# --------------------------------------------------------------------------

with app.app_context():
    # Create all database tables
    db.create_all()

    # Create Super Admin if not exists
    if not User.query.filter_by(role='super_admin').first():
        sa = User(
            name="Super Admin",
            email="iotprofessional01@gmail.com",
            role='super_admin',
            status='approved'
        )

        sa.set_password("admin123")

        db.session.add(sa)
        db.session.commit()

        print(">>>> System Initialized. Super Admin Created")


if __name__ == '__main__':
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)