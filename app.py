import os

os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
os.environ["TF_ENABLE_ONEDNN_OPTS"] = "0"
os.environ["TOKENIZERS_PARALLELISM"] = "false"
import warnings
warnings.filterwarnings("ignore")

import sys
import json
import tempfile
import time
from pathlib import Path
from functools import wraps

from flask import (
    Flask,
    render_template,
    request,
    jsonify,
    Response,
    stream_with_context,
    redirect,
    url_for,
    flash,
    session,
    abort,
    send_from_directory
)
from flask_login import (
    LoginManager,
    login_user,
    logout_user,
    login_required,
    current_user
)
from werkzeug.security import check_password_hash

# Ensure project directory is in sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.config import (
    DOCUMENTS_DIR,
    EMBEDDING_MODEL_NAME,
    OLLAMA_BASE_URL,
    DEFAULT_OLLAMA_MODEL,
    APP_SECRET_KEY,
    CHROMA_DB_PATH,
    AUTH_DB_PATH,
    STUDENT_FIELDS,
    format_student_fields,
)
from src.ingest import file_hash, index_file, VIRTUAL_SOURCES
from src.vectorstore import (
    stats,
    update_source_visibility,
    get_source_chunks,
    reset_collection,
    ingested_hashes,
)
from src.ollama_client import (
    list_ollama_models,
    check_ollama_health,
    generate_ollama_stream
)
from src.structured_query import get_student_record
from src import pipeline
from src.api_v1 import bp as api_v1_bp
from src.auth import (
    init_auth_db,
    get_user_by_id,
    get_user_by_username,
    verify_user_password,
    create_user,
    update_password,
    log_audit_event,
    get_audit_logs,
    import_students_from_csv,
    get_db_connection,
    has_permission,
    PERMISSIONS,
    VIEW_AS_STUDENT_ID,
    set_user_role,
    set_user_active_status,
    seed_student_records_from_documents,
    get_all_student_records,
    upsert_student_record,
    delete_student_record,
    restore_student_record,
    get_deleted_student_records,
)
from src.scopes import scope_for
from src.nav import get_nav_for_user
from src.cli import create_developer_cmd
from src import devtools
from src import backup
from src import exports
from src import recycle
from src.tickets import (
    disputable_fields,
    create_ticket,
    get_ticket_by_id,
    can_user_access_ticket,
    get_tickets_for_user,
    add_ticket_message,
    get_ticket_messages,
    update_ticket_status,
    get_ticket_stats,
    CATEGORIES_STUDENT,
    CATEGORIES_PLACEMENT,
    CATEGORIES_DEVELOPER,
)

app = Flask(__name__)

app.secret_key = APP_SECRET_KEY
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'

# Register CLI commands
app.cli.add_command(create_developer_cmd)

# Integration API from the brief (/api/v1/ask, /api/v1/health): no session login
app.register_blueprint(api_v1_bp)

# Initialize SQLite tables & default seed
init_auth_db()
seed_student_records_from_documents(DOCUMENTS_DIR)


def auto_sync_startup():
    """Ensure relational data and vector documents are fully populated and synced on startup."""
    try:
        from src.config import USE_POSTGRES, DATABASE_URL, AUTH_DB_PATH, DOCUMENTS_DIR
        # 1. If using PostgreSQL and student records are empty, auto-migrate from auth.db
        if USE_POSTGRES and Path(AUTH_DB_PATH).exists():
            from src.auth import get_db_connection
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM student_records;")
            count = cur.fetchone()[0]
            conn.close()
            if count == 0:
                print("[STARTUP] PostgreSQL database is empty. Auto-migrating from SQLite auth.db...")
                try:
                    from migrate_sqlite_to_postgres import migrate
                    migrate(Path(AUTH_DB_PATH), DATABASE_URL)
                except Exception as me:
                    print(f"[STARTUP] Migration warning: {me}")

        # 2. Seed bundled sample documents into the (named-volume) documents directory.
        # A named volume is only populated from the image on first creation, so documents added to
        # the repository later never reach it. Each seed file is copied at most once (tracked in
        # .seeded) so a document an officer deletes is not resurrected on the next restart.
        seed_dir = Path(os.environ.get("SEED_DOCUMENTS_DIR", "/app/seed_documents"))
        if seed_dir.is_dir() and seed_dir.resolve() != Path(DOCUMENTS_DIR).resolve():
            import shutil
            marker = Path(DOCUMENTS_DIR) / ".seeded"
            seeded = set(marker.read_text(encoding="utf-8").splitlines()) if marker.exists() else set()
            for seed_file in seed_dir.iterdir():
                if not seed_file.is_file() or seed_file.name.startswith('.') or seed_file.name in seeded:
                    continue
                target = Path(DOCUMENTS_DIR) / seed_file.name
                if not target.exists():
                    shutil.copy2(seed_file, target)
                    print(f"[STARTUP] Seeded sample document '{seed_file.name}' into documents volume.")
                seeded.add(seed_file.name)
            marker.write_text("\n".join(sorted(seeded)), encoding="utf-8")

        # 3. Index new or changed documents (tables into the records DB as well) and drop
        # entries for files removed outside the app. Same code as `python -m src.ingest`.
        from src.ingest import sync_documents
        sync_documents(Path(DOCUMENTS_DIR), log=lambda msg: print(msg.replace("[INGEST]", "[STARTUP]")))
    except Exception as ex:
        print(f"[STARTUP] Notice: auto_sync_startup skipped: {ex}")


auto_sync_startup()


def _daily_backup():
    """First start of the day takes a backup (skipped if one exists today)."""
    try:
        made = backup.daily_backup()
        if made:
            print(f"[STARTUP] Daily backup written: {made['name']}")
    except Exception as e:
        print(f"[STARTUP] Daily backup skipped: {e}")


try:
    _purged = recycle.purge_expired()
    if any(_purged.values()):
        print(f"[STARTUP] Recycle bin: purged {_purged['students']} student record(s), "
              f"{_purged['documents']} document(s) older than {recycle.RECYCLE_DAYS} days.")
except Exception as _e:
    print(f"[STARTUP] Recycle bin purge skipped: {_e}")


if os.environ.get("DAILY_BACKUP", "1") != "0":
    import threading
    threading.Thread(target=_daily_backup, name="daily-backup", daemon=True).start()


def _warm_up():
    """Load the router, keyword index, embedder and fact-check model now, so the first question
    after a start answers in seconds instead of waiting ~15 s for them to load."""
    try:
        from src.router import route
        from src.retrieval import hybrid_search
        from src.trust_layer import get_verifier
        route("warm up")
        hybrid_search("placement policy", top_k=1)
        get_verifier()
        print("[STARTUP] Models warmed up.")
    except Exception as e:
        print(f"[STARTUP] Warm-up skipped: {e}")


if os.environ.get("WARMUP", "1") != "0":
    import threading
    threading.Thread(target=_warm_up, name="warm-up", daemon=True).start()

# Setup Flask-Login session manager
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'
login_manager.login_message = "Please sign in to access the Local Database QA System."
login_manager.login_message_category = "info"


def _wants_json() -> bool:
    """API clients get JSON status codes, never HTML redirects."""
    return request.path.startswith('/api/') or request.is_json


@login_manager.unauthorized_handler
def _unauthorized():
    if _wants_json():
        return jsonify({"status": "error", "error": "authentication_required",
                        "message": "Authentication required."}), 401
    flash(login_manager.login_message, login_manager.login_message_category)
    return redirect(url_for('login', next=request.url))


@login_manager.user_loader
def load_user(user_id):
    return get_user_by_id(user_id)


def permission_required(perm: str):
    """Require a permission (honours developer view-as); denials are written to the audit log."""
    def decorator(f):
        @wraps(f)
        def decorated_view(*args, **kwargs):
            wants_json = _wants_json()
            if not current_user.is_authenticated:
                if wants_json:
                    return jsonify({"status": "error", "message": "Authentication required."}), 401
                flash("Please sign in to access this page.", "warning")
                return redirect(url_for('login', next=request.url))

            if not has_permission(current_user, perm):
                view_as = session.get("view_as") or {}
                log_audit_event(
                    actor_user_id=current_user.id,
                    actor_username=current_user.username,
                    effective_role=view_as.get("role", current_user.role),
                    effective_student_id=view_as.get("student_id", getattr(current_user, "student_id", None)),
                    action="permission_denied",
                    endpoint=request.path,
                    detail=f"Required permission: '{perm}'",
                    status="forbidden",
                    ip_address=request.remote_addr
                )
                if wants_json:
                    return jsonify({"status": "error", "message": f"Access forbidden: requires permission '{perm}'."}), 403
                flash(f"Access denied: you do not hold permission '{perm}'.", "danger")
                return redirect(url_for('index'))

            return f(*args, **kwargs)
        return decorated_view
    return decorator


@app.before_request
def enforce_security_policies():
    """Ensure users with default/temporary passwords change them before accessing features."""
    if current_user.is_authenticated and getattr(current_user, 'must_change_password', False):
        allowed_endpoints = {'change_password', 'logout', 'static', 'health_check'}
        if request.endpoint and request.endpoint not in allowed_endpoints:
            if _wants_json():
                return jsonify({"status": "error", "error": "password_change_required",
                                "message": "Set a new password at /change_password first."}), 403
            flash("Security Policy: You must set a new personal password before accessing the system.", "warning")
            return redirect(url_for('change_password'))


_STATUS_CACHE = {"at": 0.0, "value": None}
_STATUS_TTL_SECONDS = 10


def _cached_system_status():
    """Chroma stats + Ollama health/models, cached briefly so page renders stay fast."""
    now = time.monotonic()
    if _STATUS_CACHE["value"] is None or now - _STATUS_CACHE["at"] > _STATUS_TTL_SECONDS:
        _STATUS_CACHE["value"] = (stats(), check_ollama_health(), list_ollama_models())
        _STATUS_CACHE["at"] = now
    return _STATUS_CACHE["value"]


_INDEX_MUTATING_ENDPOINTS = {"api_upload", "api_delete_doc", "dev_reset_db", "api_reset_db", "api_update_doc_visibility"}


@app.after_request
def _invalidate_status_cache(response):
    if request.method == "POST" and request.endpoint in _INDEX_MUTATING_ENDPOINTS:
        _STATUS_CACHE["value"] = None
    return response


@app.after_request
def _no_store_pages(response):
    """Pages carry the signed-in user's data: never keep them, so Back after logout asks the
    server again and lands on /login instead of a stale page. Static assets stay cacheable."""
    if request.endpoint != 'static' and response.mimetype != 'text/event-stream':
        response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, private, max-age=0'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
    return response


@app.context_processor
def inject_global_vars():
    """Inject background system state and navigation context into all templates."""
    from datetime import datetime as _dt
    db_stats, ollama_ok, available_models = _cached_system_status()
    open_tickets_count = 0
    effective_role = None
    nav_data = {"sidebar": [], "bottom": [], "more": [], "help": None}
    display_user_name = ""
    first_name = ""
    user_initials = "CA"
    role_display = ""

    now = _dt.now()
    hour = now.hour
    greeting_text = "Good morning" if hour < 12 else ("Good afternoon" if hour < 17 else "Good evening")
    today_str = now.strftime("%A, %d %B %Y")
    fy_start = now.year if now.month >= 6 else now.year - 1
    placement_year = f"{fy_start}\u2013{str(fy_start + 1)[-2:]}"

    if current_user.is_authenticated:
        view_as = session.get("view_as")
        if current_user.role == "developer" and view_as:
            effective_role = view_as.get("role", current_user.role)
            display_user_name = view_as.get("username") or current_user.username
        else:
            effective_role = current_user.role
            display_user_name = current_user.username

        first_name = display_user_name.split("_")[0].split()[0].capitalize()
        parts = [p for p in display_user_name.replace("_", " ").split() if p]
        if len(parts) >= 2:
            user_initials = (parts[0][0] + parts[1][0]).upper()
        elif parts:
            user_initials = parts[0][:2].upper()

        role_labels = {
            "student": "Student",
            "placement": "Placement officer",
            "developer": "Developer",
        }
        role_display = role_labels.get(effective_role, (effective_role or "").capitalize())
        nav_data = get_nav_for_user(current_user, effective_role)

        try:
            stats_dict = get_ticket_stats(current_user)
            open_tickets_count = stats_dict.get('open', 0)
        except Exception:
            open_tickets_count = 0

    return {
        "db_stats": db_stats,
        "ollama_ok": ollama_ok,
        "available_models": available_models,
        "embedding_model": EMBEDDING_MODEL_NAME,
        "open_tickets_count": open_tickets_count,
        "nav_data": nav_data,
        "effective_role": effective_role,
        "today_str": today_str,
        "greeting_text": greeting_text,
        "first_name": first_name,
        "display_user_name": display_user_name,
        "user_initials": user_initials,
        "role_display": role_display,
        "placement_year": placement_year,
        "hide_shell": False,
    }


# =========================================================================
# Authentication & User Management Routes
# =========================================================================

@app.route('/login', methods=['GET', 'POST'])
def login():
    """Sign-in portal for Placement Officers, Students, and Developers."""
    if current_user.is_authenticated:
        return redirect(url_for('index'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')

        user = verify_user_password(username, password)
        if user:
            login_user(user)
            log_audit_event(
                actor_user_id=user.id,
                actor_username=user.username,
                effective_role=user.role,
                action="login",
                endpoint="/login",
                status="success",
                ip_address=request.remote_addr
            )
            flash(f"Signed in successfully as {user.username} ({user.role.capitalize()}).", "success")
            next_page = request.args.get('next')
            if next_page and next_page.startswith('/'):
                return redirect(next_page)
            if user.role == 'developer':
                return redirect(url_for('dev_dashboard'))
            return redirect(url_for('index'))
        else:
            log_audit_event(
                actor_user_id=None,
                actor_username=username,
                effective_role=None,
                action="login_failed",
                endpoint="/login",
                status="unauthorized",
                ip_address=request.remote_addr
            )
            flash("Invalid username or password.", "danger")

    return render_template('login.html', active_page='login')


@app.route('/logout', methods=['GET', 'POST'])
@login_required
def logout():
    """Sign out the current user session, purge impersonation state, and record audit trail."""
    log_audit_event(
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        effective_role=current_user.role,
        action="logout",
        endpoint="/logout",
        status="success",
        ip_address=request.remote_addr
    )
    session.clear()
    logout_user()
    flash("You have been signed out safely.", "info")
    return redirect(url_for('login'))


@app.route('/change_password', methods=['GET', 'POST'])
@login_required
def change_password():
    """Allow students, officers, and developers to update their own password."""
    if request.method == 'POST':
        curr_pwd = request.form.get('current_password', '')
        new_pwd = request.form.get('new_password', '')
        confirm_pwd = request.form.get('confirm_password', '')

        if not verify_user_password(current_user.username, curr_pwd):
            flash("Incorrect current password.", "danger")
            return render_template('change_password.html', active_page='password')

        if new_pwd != confirm_pwd:
            flash("New passwords do not match.", "warning")
            return render_template('change_password.html', active_page='password')

        if len(new_pwd) < 6:
            flash("New password must be at least 6 characters.", "warning")
            return render_template('change_password.html', active_page='password')

        update_password(current_user.id, new_pwd)
        current_user.must_change_password = False
        log_audit_event(
            actor_user_id=current_user.id,
            actor_username=current_user.username,
            effective_role=current_user.role,
            action="password_change",
            endpoint="/change_password",
            status="success",
            ip_address=request.remote_addr
        )
        flash("Password updated successfully!", "success")
        return redirect(url_for('dev_dashboard') if current_user.is_developer else url_for('index'))

    return render_template('change_password.html', active_page='password')


@app.route('/admin/users', methods=['GET'])
@permission_required('users.import_students')
def admin_users_page():
    """User account administration and student batch import view."""
    conn = get_db_connection()
    cur = conn.cursor()
    if has_permission(current_user, 'users.set_role'):
        cur.execute("SELECT id, username, role, student_id, must_change_password, active, created_at FROM users ORDER BY id DESC")
    else:
        # Placement officer view: isolate strictly to students and own coordinator account
        cur.execute("""
            SELECT id, username, role, student_id, must_change_password, active, created_at 
            FROM users 
            WHERE role = 'student' OR id = ?
            ORDER BY id DESC
        """, (current_user.id,))
    users = [dict(r) for r in cur.fetchall()]
    conn.close()
    return render_template('admin_users.html', users=users, active_page='accounts')


@app.route('/admin/create_user', methods=['POST'])
@permission_required('users.import_students')
def admin_create_user():
    """Register individual student or placement account (strictly guarded against unauthorized privilege escalation)."""
    username = request.form.get('username', '').strip()
    role = request.form.get('role', 'student').strip().lower()
    student_id = request.form.get('student_id', '').strip() or None
    password = request.form.get('password', '')

    if not username or not password:
        flash("Username and password are required.", "danger")
        return redirect(url_for('admin_users_page'))

    # Security Guard: Only developer can create developer or placement roles
    if role == "developer":
        flash("Security Directive: Developer accounts cannot be created from web UI. Use CLI create-developer.", "danger")
        return redirect(url_for('admin_users_page'))

    if role == "placement" and not has_permission(current_user, "users.create_placement"):
        flash("Access Denied: Only Developers can create Placement Officer accounts.", "danger")
        return redirect(url_for('admin_users_page'))

    try:
        create_user(username, password, role, student_id=student_id, must_change_password=False)
        log_audit_event(
            actor_user_id=current_user.id,
            actor_username=current_user.username,
            effective_role=current_user.role,
            action="user_created",
            endpoint="/admin/create_user",
            detail=f"User: {username} ({role})",
            status="success",
            ip_address=request.remote_addr
        )
        flash(f"Account '{username}' ({role.capitalize()}) created successfully!", "success")
    except Exception as e:
        flash(f"Failed to create user: {e}", "danger")

    return redirect(url_for('admin_users_page'))


@app.route('/admin/import_students', methods=['POST'])
@permission_required('users.import_students')
def admin_import_students():
    """Batch-import student accounts from uploaded CSV file."""
    csv_file = request.files.get('csv_file')
    if not csv_file or not csv_file.filename:
        flash("Please upload a valid CSV file.", "warning")
        return redirect(url_for('admin_users_page'))

    try:
        content = csv_file.read().decode('utf-8', errors='ignore')
        created, skipped, creds = import_students_from_csv(content)
        log_audit_event(
            actor_user_id=current_user.id,
            actor_username=current_user.username,
            effective_role=current_user.role,
            action="students_batch_import",
            endpoint="/admin/import_students",
            detail=f"Created: {created}, Skipped: {skipped}",
            status="success",
            ip_address=request.remote_addr
        )
        flash(f"Import completed: {created} new student account(s) generated, {skipped} duplicate(s) skipped.", "success")

        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT id, username, role, student_id, must_change_password, active, created_at FROM users ORDER BY id DESC")
        users = [dict(r) for r in cur.fetchall()]
        conn.close()
        return render_template('admin_users.html', users=users, credentials_report=creds, active_page='accounts')
    except Exception as e:
        flash(f"Student CSV import error: {e}", "danger")
        return redirect(url_for('admin_users_page'))


@app.route('/matcher', methods=['GET'])
@permission_required('students.manage')
def matcher_page():
    """Placement matcher: eligible students for a drive, or eligible drives for a student."""
    from src import matcher
    company, student = request.args.get('company', '').strip(), request.args.get('student', '').strip()
    context = {"companies": [], "company": company, "student": student, "result": None, "error": None}
    try:
        data = matcher.Data()
        context["companies"] = sorted(data.companies)
        if company:
            name, ok, rejected = matcher.eligible_students(company, data)
            context["result"] = {"kind": "company", "title": name, "rows": ok + rejected}
        elif student:
            context["result"] = {"kind": "student", "title": student.upper(),
                                 "rows": matcher.eligible_drives(student, data)}
    except matcher.MatchDataMissing as e:
        context["error"] = f"No matching data loaded yet: {e}."
    except KeyError:
        context["error"] = "No company or student matches that input."
    return render_template('matcher.html', active_page='matcher', weights=matcher.WEIGHTS, **context)


@app.route('/admin/students', methods=['GET'])
@permission_required('students.manage')
def admin_students_page():
    """Placement officer & Coordinator portal to view, alter, and manage student records."""
    seed_student_records_from_documents(DOCUMENTS_DIR)
    students = get_all_student_records()
    return render_template('admin_students.html', students=students, active_page='students')


@app.route('/admin/students/save', methods=['POST'])
@permission_required('students.manage')
def admin_students_save():
    """Modify or insert a student academic and placement record."""
    student_id = request.form.get('student_id', '').strip()
    name = request.form.get('name', '').strip()
    specialization = request.form.get('specialization', '').strip()
    cgpa = request.form.get('cgpa', '0.0').strip()
    backlogs = request.form.get('backlogs', '0').strip()
    placement_status = request.form.get('placement_status', 'Eligible').strip()
    placed_company = request.form.get('placed_company', '').strip() or None

    if not student_id or not name:
        flash("Student ID and Full Name are required.", "danger")
        return redirect(url_for('admin_students_page'))

    data = {
        "student_id": student_id,
        "name": name,
        "specialization": specialization or "Computer Science",
        "cgpa": cgpa,
        "backlogs": backlogs,
        "placement_status": placement_status,
        "placed_company": placed_company
    }

    success = upsert_student_record(data)
    if success:
        log_audit_event(
            actor_user_id=current_user.id,
            actor_username=current_user.username,
            effective_role=current_user.role,
            action="student_record_modified",
            endpoint="/admin/students/save",
            detail=f"Modified student {student_id} ({name}): CGPA={cgpa}, Backlogs={backlogs}, Status={placement_status}",
            effective_student_id=student_id,
            status="success",
            ip_address=request.remote_addr
        )
        flash(f"Student record for '{student_id}' ({name}) updated successfully!", "success")
    else:
        flash("Failed to save student record.", "danger")

    return redirect(url_for('admin_students_page'))


@app.route('/admin/students/delete/<student_id>', methods=['POST'])
@permission_required('students.manage')
def admin_students_delete(student_id):
    """Delete a student record with audit tracking."""
    deleted = delete_student_record(student_id)
    if deleted:
        log_audit_event(
            actor_user_id=current_user.id,
            actor_username=current_user.username,
            effective_role=current_user.role,
            action="student_record_deleted",
            endpoint=f"/admin/students/delete/{student_id}",
            detail=f"Deleted student record: {student_id}",
            effective_student_id=student_id,
            status="success",
            ip_address=request.remote_addr
        )
        flash(f"Student record '{student_id}' moved to the recycle bin (restorable for {recycle.RECYCLE_DAYS} days).", "info")
    return redirect(url_for('admin_students_page'))


def _download(data: bytes, filename: str, mimetype: str) -> Response:
    return Response(data, mimetype=mimetype,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.route('/admin/students/export', methods=['GET'])
@permission_required('students.manage')
def admin_students_export():
    """Student records as CSV (default) or Excel (?format=xlsx). Records in the bin are left out."""
    fmt = request.args.get('format', 'csv')
    rows = get_all_student_records()
    stamp = time.strftime('%Y%m%d')
    if fmt == 'xlsx':
        data, name, mime = exports.to_xlsx(rows, exports.STUDENT_COLUMNS, "Students"), \
            f"students_{stamp}.xlsx", exports.XLSX_MIME
    else:
        data, name, mime = exports.to_csv(rows, exports.STUDENT_COLUMNS), f"students_{stamp}.csv", "text/csv"
    log_audit_event(actor_user_id=current_user.id, actor_username=current_user.username,
                    effective_role=current_user.role, action="students.export", endpoint=request.path,
                    detail=f"{len(rows)} records as {name}", status="success", ip_address=request.remote_addr)
    return _download(data, name, mime)


@app.route('/documents/export', methods=['GET'])
@permission_required('docs.inspect')
def documents_export():
    """The document list (name, visibility, chunks, pages, size) as CSV or Excel."""
    fmt = request.args.get('format', 'csv')
    rows = []
    for d in stats().get('source_details') or []:
        path = Path(DOCUMENTS_DIR) / d['name']
        rows.append({**d, "size_kb": round(path.stat().st_size / 1024, 1) if path.is_file() else None})
    stamp = time.strftime('%Y%m%d')
    if fmt == 'xlsx':
        data, name, mime = exports.to_xlsx(rows, exports.DOCUMENT_COLUMNS, "Documents"), \
            f"documents_{stamp}.xlsx", exports.XLSX_MIME
    else:
        data, name, mime = exports.to_csv(rows, exports.DOCUMENT_COLUMNS), f"documents_{stamp}.csv", "text/csv"
    log_audit_event(actor_user_id=current_user.id, actor_username=current_user.username,
                    effective_role=current_user.role, action="documents.export", endpoint=request.path,
                    detail=f"{len(rows)} documents as {name}", status="success", ip_address=request.remote_addr)
    return _download(data, name, mime)


@app.route('/admin/recycle_bin', methods=['GET'])
@permission_required('students.manage')
def recycle_bin_page():
    """Deleted student records and documents, restorable for RECYCLE_DAYS days."""
    students = [{**s, "days_left": recycle.days_left(s["deleted_at"])} for s in get_deleted_student_records()]
    documents = [{**d, "days_left": recycle.days_left(d["deleted_at"])} for d in recycle.deleted_documents()]
    return render_template('recycle_bin.html', students=students, documents=documents,
                           days=recycle.RECYCLE_DAYS, active_page='recycle_bin')


@app.route('/admin/recycle_bin/student/<student_id>/restore', methods=['POST'])
@permission_required('students.manage')
def recycle_restore_student(student_id):
    if restore_student_record(student_id):
        log_audit_event(actor_user_id=current_user.id, actor_username=current_user.username,
                        effective_role=current_user.role, action="student_record_restored", endpoint=request.path,
                        detail=f"Restored student record: {student_id}", effective_student_id=student_id,
                        status="success", ip_address=request.remote_addr)
        flash(f"Student record '{student_id}' restored.", "success")
    else:
        flash("That record is not in the recycle bin.", "warning")
    return redirect(url_for('recycle_bin_page'))


@app.route('/admin/recycle_bin/document/restore', methods=['POST'])
@permission_required('docs.delete')
def recycle_restore_document():
    trash_file = request.form.get('trash_file', '')
    try:
        name = recycle.restore_document(trash_file, documents_dir=DOCUMENTS_DIR)
    except recycle.RecycleError as e:
        flash(str(e), "warning")
        return redirect(url_for('recycle_bin_page'))
    log_audit_event(actor_user_id=current_user.id, actor_username=current_user.username,
                    effective_role=current_user.role, action="document_restored", endpoint=request.path,
                    detail=f"Restored document: {name}", sources=name, status="success",
                    ip_address=request.remote_addr)
    flash(f"Document '{name}' restored and indexed again.", "success")
    return redirect(url_for('recycle_bin_page'))


@app.route('/audit_logs', methods=['GET'])
@permission_required('audit.view_own_portal')
def audit_logs_page():
    """Security audit log viewer for compliance monitoring."""
    include_dev = has_permission(current_user, 'audit.view_all')
    logs = get_audit_logs(
        200,
        include_developer_actions=include_dev,
        officer_user_id=None if include_dev else current_user.id
    )
    return render_template('audit_logs.html', logs=logs, active_page='audit_logs')


# =========================================================================
# Developer Operations & Impersonation Routes
# =========================================================================

@app.route('/dev', methods=['GET'])
@app.route('/dev/dashboard', methods=['GET'])
@permission_required('system.config')
def dev_dashboard():
    """Developer operations dashboard: service status, RAM, uptime, last error, counts only."""
    return render_template(
        'dev/dashboard.html',
        active_page='dev_dashboard',
        status=devtools.service_status(),
        counts=devtools.counts(),
    )


@app.route('/dev/users', methods=['GET'])
@permission_required('users.set_role')
def dev_users_page():
    """Staff accounts only (username, role, active, last login). Student accounts are the
    placement office's: the developer sees how many there are, never who they are."""
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT u.id, u.username, u.role, u.active,
               (SELECT MAX(a.timestamp) FROM audit_logs a
                 WHERE a.action = 'login' AND a.actor_user_id = u.id) AS last_login
        FROM users u WHERE u.role IN ('placement', 'developer') ORDER BY u.id DESC
    """)
    users = [dict(r) for r in cur.fetchall()]
    cur.execute("SELECT COUNT(*), SUM(CASE WHEN active = 1 THEN 1 ELSE 0 END) FROM users WHERE role = 'student'")
    total, active = cur.fetchone()
    conn.close()
    return render_template('dev/users.html', users=users, student_accounts=total or 0,
                           student_active=active or 0, active_page='dev_users')


def _staff_target(user_id) -> bool:
    """True when the account exists and is a staff (placement/developer) account."""
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT role FROM users WHERE id = ?", (user_id,)).fetchone()
    finally:
        conn.close()
    return bool(row) and row["role"] in ("placement", "developer")


@app.route('/dev/users/create_placement', methods=['POST'])
@permission_required('users.create_placement')
def dev_create_placement():
    """Create a placement officer account. The only account type the developer creates here."""
    username = request.form.get('username', '').strip()
    password = request.form.get('password', '')
    if not username or len(password) < 6:
        flash("Username and a password of at least 6 characters are required.", "danger")
        return redirect(url_for('dev_users_page'))
    try:
        create_user(username, password, "placement", must_change_password=True)
    except Exception as e:
        flash(f"Failed to create user: {e}", "danger")
        return redirect(url_for('dev_users_page'))
    log_audit_event(
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        effective_role=current_user.role,
        action="user_created",
        endpoint="/dev/users/create_placement",
        detail=f"User: {username} (placement)",
        status="success",
        ip_address=request.remote_addr
    )
    flash(f"Placement officer account '{username}' created. Password change required at first login.", "success")
    return redirect(url_for('dev_users_page'))


@app.route('/dev/update_user_role', methods=['POST'])
@permission_required('users.set_role')
def dev_update_user_role():
    """Promote or demote user roles while guaranteeing the last developer cannot be demoted."""
    user_id = request.form.get('user_id')
    new_role = request.form.get('new_role')
    if not _staff_target(user_id) or new_role not in ("placement", "developer"):
        flash("Developers manage staff accounts only; student accounts belong to the placement office.", "danger")
        return redirect(url_for('dev_users_page'))
    ok, msg = set_user_role(user_id, new_role)
    if ok:
        log_audit_event(
            actor_user_id=current_user.id,
            actor_username=current_user.username,
            effective_role=current_user.role,
            action="user.set_role",
            endpoint="/dev/update_user_role",
            detail=f"User #{user_id} role set to {new_role}",
            status="success",
            ip_address=request.remote_addr
        )
        flash(f"User role updated to {new_role.capitalize()}.", "success")
    else:
        flash(msg, "danger")
    return redirect(url_for('dev_users_page'))


@app.route('/dev/toggle_user_status', methods=['POST'])
@permission_required('users.set_role')
def dev_toggle_user_status():
    """Toggle user active status while guaranteeing the last developer cannot be disabled."""
    user_id = request.form.get('user_id')
    active = request.form.get('active') == '1'
    if not _staff_target(user_id):
        flash("Developers manage staff accounts only; student accounts belong to the placement office.", "danger")
        return redirect(url_for('dev_users_page'))
    ok, msg = set_user_active_status(user_id, active)
    if ok:
        status_name = "enabled" if active else "disabled"
        log_audit_event(
            actor_user_id=current_user.id,
            actor_username=current_user.username,
            effective_role=current_user.role,
            action="user.set_active",
            endpoint="/dev/toggle_user_status",
            detail=f"User #{user_id} {status_name}",
            status="success",
            ip_address=request.remote_addr
        )
        flash(f"User account {status_name}.", "info")
    else:
        flash(msg, "danger")
    return redirect(url_for('dev_users_page'))


@app.route('/dev/config', methods=['GET'])
@permission_required('system.config')
def dev_config_page():
    """Runtime settings, read-only; secrets show only whether they are set."""
    return render_template(
        'dev/config.html',
        active_page='dev_config',
        settings=devtools.config_view(),
        permissions_map=PERMISSIONS
    )


@app.route('/dev/logs', methods=['GET'])
@permission_required('audit.view_all')
def dev_logs_page():
    """Audit trail and server log tails with roll numbers, names, emails and phones masked."""
    names = devtools.name_pattern()
    logs = []
    for row in get_audit_logs(300, include_developer_actions=True):
        logs.append({
            "id": row["id"], "timestamp": row["timestamp"], "action": row["action"],
            "role": row["effective_role"], "status": row["status"],
            "user": devtools.mask_pii(row["actor_username"], names),
            "endpoint": devtools.mask_pii(row["endpoint"], names),
            "detail": devtools.mask_pii(row["detail"], names),
        })
    return render_template('dev/logs.html', logs=logs, log_files=devtools.tail_logs(),
                           active_page='dev_logs')


@app.route('/dev/debug', methods=['GET', 'POST'])
@permission_required('system.config')
def dev_debug_page():
    """Trace one question as the demo student or demo officer; values masked."""
    result, error = None, None
    question = (request.form.get('question') or '').strip()
    role = request.form.get('role', 'student')
    if request.method == 'POST':
        if not question:
            error = "Type a question."
        elif role not in devtools.DEBUG_ROLES:
            error = "Test-as must be the demo student or the demo officer."
        else:
            try:
                result = devtools.debug_question(question, role)
            except Exception as e:
                devtools.record_error(e, "/dev/debug")
                error = f"Debug run failed: {type(e).__name__}"
            log_audit_event(
                actor_user_id=current_user.id,
                actor_username=current_user.username,
                effective_role=current_user.role,
                action="dev.debug",
                endpoint="/dev/debug",
                detail=f"Test-as {role}",
                status="success" if result else "error",
                ip_address=request.remote_addr
            )
    return render_template('dev/debug.html', result=result, error=error, question=question, role=role,
                           active_page='dev_debug')


@app.route('/dev/eval', methods=['GET', 'POST'])
@permission_required('system.config')
def dev_eval_page():
    """Run the gold question set in the background and compare with the last run."""
    if request.method == 'POST':
        split = request.form.get('split', 'dev')
        if split not in ('dev', 'test', 'all'):
            split = 'dev'
        limit = request.form.get('limit', type=int) or None
        if devtools.start_job('eval', devtools.run_eval, split, limit):
            log_audit_event(actor_user_id=current_user.id, actor_username=current_user.username,
                            effective_role=current_user.role, action="dev.eval_start", endpoint="/dev/eval",
                            detail=f"split={split} limit={limit}", status="success",
                            ip_address=request.remote_addr)
            flash("Evaluation started. Refresh to follow progress.", "info")
        else:
            flash("An evaluation is already running.", "warning")
        return redirect(url_for('dev_eval_page'))
    return render_template('dev/eval.html', job=devtools.job_status('eval'), last=devtools.last_eval(),
                           active_page='dev_eval')


@app.route('/dev/index', methods=['GET'])
@permission_required('db.reindex')
def dev_index_page():
    """Index overview: file names, sizes, chunk counts, table columns and row counts. No rows."""
    conn = get_db_connection()
    try:
        last_reindex = conn.execute("SELECT MAX(timestamp) FROM audit_logs WHERE action = 'db.reindex'").fetchone()[0]
    finally:
        conn.close()
    index_file = Path(CHROMA_DB_PATH) / "chroma.sqlite3"
    index_changed = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(index_file.stat().st_mtime)) \
        if index_file.exists() else None
    return render_template('dev/index.html', overview=devtools.index_overview(DOCUMENTS_DIR),
                           job=devtools.job_status('reindex'), last_reindex=last_reindex,
                           index_changed=index_changed, active_page='dev_index')


@app.route('/dev/index/reindex', methods=['POST'])
@permission_required('db.reindex')
def dev_reindex():
    """Rebuild the vector index and records DB from documents/ in the background."""
    if devtools.start_job('reindex', devtools.reindex, DOCUMENTS_DIR, current_user.username):
        log_audit_event(actor_user_id=current_user.id, actor_username=current_user.username,
                        effective_role=current_user.role, action="db.reindex", endpoint="/dev/index/reindex",
                        detail="Rebuild started", status="success", ip_address=request.remote_addr)
        flash("Re-index started. Refresh to follow progress.", "info")
    else:
        flash("A re-index is already running.", "warning")
    return redirect(url_for('dev_index_page'))


@app.route('/dev/danger', methods=['GET'])
@permission_required('db.reset')
def dev_danger_page():
    """Protected developer danger zone view."""
    return render_template('dev/danger.html', active_page='dev_danger')


@app.route('/dev/reset_db', methods=['POST'])
@app.route('/api/reset_db', methods=['POST'], endpoint='api_reset_db')
@permission_required('db.reset')
def dev_reset_db():
    """
    Destructive database wipe strictly reserved for developer.
    Requires password re-auth, reason string (>= 10 chars), and typed 'RESET' confirmation.
    """
    json_data = request.get_json(silent=True) or {}
    password = request.form.get('password') or json_data.get('password', '')
    confirm_text = request.form.get('confirm') or json_data.get('confirm', '')
    reason = (request.form.get('reason') or json_data.get('reason', '')).strip()

    is_json = request.is_json or request.path.startswith('/api/')

    user_row = get_user_by_username(current_user.username)
    if not user_row or not check_password_hash(user_row["password_hash"], password):
        log_audit_event(
            actor_user_id=current_user.id,
            actor_username=current_user.username,
            effective_role=current_user.role,
            action="db.reset_rejected",
            endpoint=request.path,
            detail="Failed password verification",
            status="forbidden",
            ip_address=request.remote_addr
        )
        if is_json:
            return jsonify({"status": "error", "message": "Password verification failed."}), 403
        flash("Password verification failed. Database wipe aborted.", "danger")
        return redirect(url_for('dev_danger_page'))

    if confirm_text != "RESET":
        if is_json:
            return jsonify({"status": "error", "message": "Must type exact confirmation 'RESET'."}), 400
        flash("Confirmation failed: You must type RESET exactly in all caps.", "warning")
        return redirect(url_for('dev_danger_page'))

    if len(reason) < 10:
        if is_json:
            return jsonify({"status": "error", "message": "A justification reason of at least 10 characters is required."}), 400
        flash("Audit requirement: A justification reason of at least 10 characters is required.", "warning")
        return redirect(url_for('dev_danger_page'))

    # Back up first; no backup, no wipe.
    try:
        safety = backup.create_backup(f"pre-reset {reason}", current_user.username)
    except backup.BackupError as e:
        devtools.record_error(e, request.path)
        log_audit_event(
            actor_user_id=current_user.id,
            actor_username=current_user.username,
            effective_role=current_user.role,
            action="db.reset_rejected",
            endpoint=request.path,
            detail="Backup before reset failed; nothing was wiped",
            status="error",
            ip_address=request.remote_addr
        )
        if is_json:
            return jsonify({"status": "error", "message": "Backup before reset failed; nothing was wiped."}), 500
        flash("Backup before reset failed, so nothing was wiped.", "danger")
        return redirect(url_for('dev_danger_page'))

    reset_collection()
    import shutil
    # Empty the folder but keep it: it may be a Docker volume mount, and uploads need it.
    for entry in Path(DOCUMENTS_DIR).iterdir() if os.path.exists(DOCUMENTS_DIR) else []:
        try:
            shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
        except Exception as e:
            print(f"Error removing {entry}: {e}")

    log_audit_event(
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        effective_role=current_user.role,
        action="db.reset",
        endpoint=request.path,
        detail=f"Reason: {reason}; backup: {safety['name']}",
        status="success",
        ip_address=request.remote_addr
    )

    if is_json:
        return jsonify({"status": "success", "message": "Database wiped successfully.", "reason": reason,
                        "backup": safety["name"]})

    flash(f"Local database purged successfully. Reason logged: '{reason}'.", "warning")
    return redirect(url_for('dev_dashboard'))


@app.route('/dev/backups', methods=['GET'])
@permission_required('db.backup')
def dev_backups_page():
    """Backups: time, size, who, reason and hash check. Zips are never served over HTTP."""
    return render_template('dev/backups.html', backups=backup.list_backups(), keep=backup.KEEP,
                           active_page='dev_backups')


@app.route('/dev/backups/create', methods=['POST'])
@permission_required('db.backup')
def dev_backup_create():
    reason = (request.form.get('reason') or 'manual').strip()[:80] or 'manual'
    try:
        info = backup.create_backup(reason, current_user.username)
    except backup.BackupError as e:
        devtools.record_error(e, request.path)
        log_audit_event(actor_user_id=current_user.id, actor_username=current_user.username,
                        effective_role=current_user.role, action="backup.create", endpoint=request.path,
                        detail=f"Failed: {reason}", status="error", ip_address=request.remote_addr)
        flash("Backup failed. See the dashboard's last error.", "danger")
        return redirect(url_for('dev_backups_page'))
    log_audit_event(actor_user_id=current_user.id, actor_username=current_user.username,
                    effective_role=current_user.role, action="backup.create", endpoint=request.path,
                    detail=f"{info['name']} ({info['files']} files); reason: {reason}", status="success",
                    ip_address=request.remote_addr)
    flash(f"Backup {info['name']} written.", "success")
    return redirect(url_for('dev_backups_page'))


@app.route('/dev/backups/restore', methods=['POST'])
@permission_required('db.backup')
def dev_backup_restore():
    """Restore a backup. Needs the developer's password, typed RESTORE and a reason."""
    name = request.form.get('name', '')
    password = request.form.get('password', '')
    confirm_text = request.form.get('confirm', '')
    reason = request.form.get('reason', '').strip()

    def refuse(message, detail):
        log_audit_event(actor_user_id=current_user.id, actor_username=current_user.username,
                        effective_role=current_user.role, action="backup.restore_rejected", endpoint=request.path,
                        detail=f"{name}: {detail}", status="forbidden", ip_address=request.remote_addr)
        flash(message, "danger")
        return redirect(url_for('dev_backups_page'))

    user_row = get_user_by_username(current_user.username)
    if not user_row or not check_password_hash(user_row["password_hash"], password):
        return refuse("Password verification failed. Nothing was restored.", "wrong password")
    if confirm_text != "RESTORE":
        return refuse("Type RESTORE exactly to confirm. Nothing was restored.", "confirmation text wrong")
    if len(reason) < 10:
        return refuse("Give a reason of at least 10 characters. Nothing was restored.", "reason too short")
    try:
        result = backup.restore(backup.find_backup(name), current_user.username, reason)
    except backup.BackupError as e:
        devtools.record_error(e, request.path)
        return refuse(f"Restore refused: {e}", str(e)[:200])
    log_audit_event(actor_user_id=current_user.id, actor_username=current_user.username,
                    effective_role=current_user.role, action="backup.restore", endpoint=request.path,
                    detail=f"Restored {result['restored']}; state before saved as {result['safety_backup']}; "
                           f"reason: {reason}", status="success", ip_address=request.remote_addr)
    flash(f"Restored {result['restored']}. The state before was saved as {result['safety_backup']}.", "success")
    return redirect(url_for('dev_backups_page'))


@app.route('/dev/view_as', methods=['POST'])
@login_required
def start_view_as():
    """Enter developer impersonation ('view as') mode with automatic permission drop."""
    if not getattr(current_user, 'is_developer', False):
        abort(403)

    json_data = request.get_json(silent=True) or {}
    target_role = (request.form.get('role') or json_data.get('role', '')).strip().lower()
    target_stu_id = (request.form.get('student_id') or json_data.get('student_id', '')).strip()

    if target_role == "student":
        # Only the seeded demo student: view-as must never open a real student's record.
        if target_stu_id and target_stu_id.upper() != VIEW_AS_STUDENT_ID:
            abort(400)
        session["view_as"] = {"role": "student", "student_id": VIEW_AS_STUDENT_ID}
    elif target_role == "placement":
        session["view_as"] = {"role": "placement", "student_id": None}
    else:
        abort(400)

    log_audit_event(
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        effective_role=target_role,
        effective_student_id=session["view_as"].get("student_id"),
        action="impersonate.start",
        endpoint="/dev/view_as",
        detail=f"Target: {target_role} ({session['view_as'].get('student_id')})",
        status="success",
        ip_address=request.remote_addr
    )
    flash(f"Developer Impersonation Active: Now viewing system as {target_role.capitalize()}.", "info")
    return redirect(url_for('index'))


@app.route('/dev/view_as/stop', methods=['GET', 'POST'])
@login_required
def stop_view_as():
    """Exit developer impersonation mode and restore developer authorities."""
    if session.get("view_as"):
        prior = session.pop("view_as", None)
        log_audit_event(
            actor_user_id=current_user.id,
            actor_username=current_user.username,
            effective_role=current_user.role,
            action="impersonate.stop",
            endpoint="/dev/view_as/stop",
            detail=f"Exited view-as for {prior}",
            status="success",
            ip_address=request.remote_addr
        )
        flash("Exited View-As mode. Full developer privileges restored.", "success")
    return redirect(url_for('dev_dashboard') if current_user.is_developer else url_for('index'))


# =========================================================================
# Core QA Studio & Document Routes (Scope-Driven)
# =========================================================================

def _developer_as_self() -> bool:
    """A developer outside view-as: has no Q&A Studio (questions go through /dev/debug)."""
    return bool(getattr(current_user, 'is_developer', False)) and not session.get("view_as")


@app.route('/', methods=['GET'])
@login_required
def index():
    """Q&A Studio page. Answers are streamed by the browser from /api/stream_query;
    a ?q= link pre-fills the question and the page asks it automatically."""
    if _developer_as_self():
        return redirect(url_for('dev_debug_page'))
    db_stats = stats()
    models = list_ollama_models()
    query = request.args.get('q', '').strip()
    selected_model = request.args.get('model', DEFAULT_OLLAMA_MODEL if DEFAULT_OLLAMA_MODEL in models else (models[0] if models else DEFAULT_OLLAMA_MODEL))
    selected_sources = request.args.getlist('sources')
    mode = request.args.get('mode', 'rag')  # 'rag', 'direct', 'search_only'
    if mode not in ('rag', 'direct', 'search_only', 'fact_check'):
        mode = 'rag'
    top_k = request.args.get('top_k', pipeline.DEFAULT_TOP_K, type=int)

    scope = scope_for(current_user)
    student_record = None
    if scope.name == "student" and scope.bound_student_id():
        try:
            student_record = get_student_record(scope.bound_student_id(), Path(DOCUMENTS_DIR))
        except Exception:
            student_record = None

    all_docs = db_stats.get('source_details') or []
    accessible_documents = [d for d in all_docs if scope.can_access_document(d.get('visibility'))]
    public_docs = [d for d in all_docs if d.get('visibility') == 'public']

    student_matches = []
    eligible_drives_count = 0
    total_drives_count = 0
    closest_deadline_date = "No deadline"
    closest_deadline_company = ""
    officer_stats = {"students_count": 0, "eligible_any_count": 0, "placed_count": 0}
    drives_summary = []

    try:
        from src import matcher
        mdata = matcher.Data()
        total_drives_count = len(mdata.companies)
        if scope.name == "student" and scope.bound_student_id():
            student_matches = matcher.eligible_drives(scope.bound_student_id(), mdata)
            eligible_drives_count = sum(1 for m in student_matches if m.eligible)
            if mdata.companies:
                first_c = sorted(mdata.companies.keys())[0]
                crow = mdata.companies[first_c]
                closest_deadline_date = str(crow.get("drive_date") or crow.get("deadline") or "Open")
                closest_deadline_company = first_c
        elif scope.name == "placement":
            all_sids = sorted(mdata.students.keys())
            officer_stats["students_count"] = len(all_sids)
            officer_stats["placed_count"] = sum(
                1 for r in mdata.students.values()
                if str(r.get("placement_status") or r.get("placed_company") or "").strip().lower() not in ("", "eligible", "not placed", "not placed yet", "none")
            )
            eligible_set = set()
            for cname in sorted(mdata.companies.keys()):
                _, ok_list, _ = matcher.eligible_students(cname, mdata)
                for m in ok_list:
                    eligible_set.add(m.student_id)
                crow = mdata.companies[cname]
                drives_summary.append({
                    "company": cname,
                    "eligible_count": len(ok_list),
                    "deadline": str(crow.get("drive_date") or crow.get("deadline") or "Open"),
                })
            officer_stats["eligible_any_count"] = len(eligible_set)
    except Exception:
        pass

    recent_questions = []
    suggestion_chips = ["Attendance rule", "Backlog policy", "Interview dress code"]
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute(
            """SELECT COALESCE(NULLIF(query_text, ''), detail) AS query_text, timestamp, status
               FROM audit_logs
               WHERE actor_user_id = ? AND action IN ('query', 'stream_query')
                 AND COALESCE(NULLIF(query_text, ''), NULLIF(detail, '')) IS NOT NULL
               ORDER BY id DESC LIMIT 5""",
            (current_user.id,),
        )
        recent_questions = [dict(r) for r in cur.fetchall()]
        cur.execute(
            """SELECT COALESCE(NULLIF(query_text, ''), detail) AS query_text, COUNT(*) AS cnt
               FROM audit_logs
               WHERE action IN ('query', 'stream_query')
                 AND COALESCE(NULLIF(query_text, ''), NULLIF(detail, '')) IS NOT NULL
               GROUP BY COALESCE(NULLIF(query_text, ''), detail) ORDER BY cnt DESC LIMIT 3"""
        )
        top_q = [r["query_text"] for r in cur.fetchall() if r["query_text"]]
        if len(top_q) >= 3:
            suggestion_chips = top_q[:3]
        conn.close()
    except Exception:
        pass

    return render_template(
        'index.html',
        query=query,
        selected_model=selected_model,
        selected_sources=selected_sources,
        mode=mode,
        top_k=top_k,
        student_record=student_record,
        student_matches=student_matches,
        eligible_drives_count=eligible_drives_count,
        total_drives_count=total_drives_count,
        closest_deadline_date=closest_deadline_date,
        closest_deadline_company=closest_deadline_company,
        officer_stats=officer_stats,
        drives_summary=drives_summary,
        recent_questions=recent_questions,
        suggestion_chips=suggestion_chips,
        accessible_documents=accessible_documents,
        public_docs=public_docs,
        active_page='home'
    )


def _clean_doc_title(filename: str) -> str:
    """Clean display title for a circular/document filename."""
    stem = Path(filename).stem
    for prefix in ("sample_public_", "sample_internal_", "sample_"):
        if stem.lower().startswith(prefix):
            stem = stem[len(prefix):]
            break
    return stem.replace("_", " ").strip().capitalize() or filename


def _doc_kind(filename: str) -> str:
    """Human-readable file kind for circulars and officer files."""
    ext = Path(filename).suffix.lower()
    if ext == ".pdf":
        return "PDF"
    if ext in (".doc", ".docx"):
        return "Word"
    if ext in (".xls", ".xlsx", ".csv"):
        return "Sheet"
    return "Text"


@app.route('/circulars', methods=['GET'])
@permission_required('query.public')
def circulars_page():
    """Student circulars view: public documents only with clean titles."""
    db_stats = stats()
    all_docs = db_stats.get('source_details') or []
    public_docs = []
    for d in all_docs:
        if d.get('visibility') == 'public':
            public_docs.append({
                "name": d.get("name", ""),
                "title": _clean_doc_title(d.get("name", "")),
                "kind": _doc_kind(d.get("name", "")),
                "added": d.get("added_at") or "Recently",
                "pages": d.get("pages") or d.get("chunks") or 1,
            })
    return render_template(
        'documents.html',
        db_stats=db_stats,
        public_docs=public_docs,
        student_view=True,
        active_page='documents'
    )


@app.route('/documents', methods=['GET'])
@permission_required('docs.inspect')
def documents_page():
    """Document Ingestion & Vector DB Management View."""
    db_stats = stats()
    selected_doc = request.args.get('inspect')
    inspect_chunks = []
    if selected_doc:
        inspect_chunks = get_source_chunks(selected_doc)

    return render_template(
        'documents.html',
        db_stats=db_stats,
        selected_doc=selected_doc,
        inspect_chunks=inspect_chunks,
        active_page='documents'
    )


@app.route('/documents/view/<path:filename>', methods=['GET'])
@login_required
def view_document_file(filename):
    """View a document in-browser first; download only via ?download=1."""
    doc_path = Path(DOCUMENTS_DIR) / filename
    if not doc_path.exists() or not doc_path.is_file():
        abort(404)

    if not has_permission(current_user, 'docs.inspect'):
        db_st = stats()
        doc_info = next((d for d in (db_st.get("source_details") or []) if d.get("name") == filename), None)
        if not doc_info or doc_info.get("visibility") != "public":
            abort(403)

    if request.args.get('download') == '1':
        return send_from_directory(str(Path(DOCUMENTS_DIR).resolve()), filename, as_attachment=True)
    if request.args.get('raw') == '1':
        return send_from_directory(str(Path(DOCUMENTS_DIR).resolve()), filename, as_attachment=False)

    ext = doc_path.suffix.lower()
    kind = _doc_kind(filename)
    title = _clean_doc_title(filename) if not has_permission(current_user, 'docs.inspect') else filename
    preview_mode = 'text'
    text_body = ''
    table_headers = []
    table_rows = []

    try:
        if ext == '.pdf':
            preview_mode = 'pdf'
        elif ext == '.csv':
            import csv
            preview_mode = 'table'
            with doc_path.open('r', encoding='utf-8', errors='replace', newline='') as f:
                reader = list(csv.reader(f))
            if reader:
                table_headers = reader[0]
                table_rows = reader[1:]
        elif ext in ('.xlsx', '.xls'):
            import openpyxl
            preview_mode = 'table'
            wb = openpyxl.load_workbook(doc_path, read_only=True, data_only=True)
            ws = wb.active
            rows_iter = ws.iter_rows(values_only=True)
            first = next(rows_iter, None)
            if first:
                table_headers = [str(c or '') for c in first]
                for row in rows_iter:
                    table_rows.append([str(c if c is not None else '') for c in row])
                    if len(table_rows) >= 500:
                        break
            wb.close()
        elif ext == '.docx':
            import docx
            preview_mode = 'text'
            d = docx.Document(str(doc_path))
            text_body = '\n\n'.join(p.text for p in d.paragraphs if p.text.strip())
        elif ext == '.md':
            preview_mode = 'markdown'
            text_body = doc_path.read_text(encoding='utf-8', errors='replace')
        else:
            preview_mode = 'text'
            text_body = doc_path.read_text(encoding='utf-8', errors='replace')
    except Exception as e:
        preview_mode = 'text'
        text_body = f"Could not preview file: {e}"

    return render_template(
        'doc_view.html',
        filename=filename,
        title=title,
        kind=kind,
        preview_mode=preview_mode,
        text_body=text_body,
        table_headers=table_headers,
        table_rows=table_rows,
        hide_shell=False,
        active_page='documents',
    )


@app.route('/drives', methods=['GET'])
@permission_required('query.own_record')
def drives_page():
    """Student drives page: every drive this year and how the student matches."""
    from src import matcher
    scope = scope_for(current_user)
    student_id = scope.bound_student_id()
    rows = []
    error = None
    if student_id:
        try:
            data = matcher.Data()
            rows = matcher.eligible_drives(student_id, data)
        except matcher.MatchDataMissing:
            rows = []
        except KeyError:
            rows = []
        except Exception as e:
            error = str(e)
    return render_template('drives.html', drives=rows, student_id=student_id, error=error, active_page='drives')


@app.route('/profile', methods=['GET'])
@login_required
def profile_page():
    """Unified user profile view tailored for Student, Officer, and Developer roles."""
    scope = scope_for(current_user)
    student_record = None
    if scope.name == "student" and scope.bound_student_id():
        try:
            student_record = get_student_record(scope.bound_student_id(), Path(DOCUMENTS_DIR))
        except Exception:
            student_record = None

    db_stats = stats()
    total_users_count = 0
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM users")
        total_users_count = cur.fetchone()[0]
        conn.close()
    except Exception:
        pass

    student_open_tickets = []
    try:
        student_open_tickets = [
            t for t in get_tickets_for_user(current_user)
            if t.get("status") in ("open", "in_review")
        ][:5]
    except Exception:
        pass

    return render_template(
        'profile.html',
        student_record=student_record,
        student_fields=format_student_fields(student_record),
        discrepancy_fields=[f["label"] for f in STUDENT_FIELDS if not f.get("hidden")],
        student_open_tickets=student_open_tickets,
        db_stats=db_stats,
        total_users=total_users_count,
        active_page='profile'
    )


@app.route('/profile/my_data', methods=['GET'])
@login_required
def download_my_data():
    """A student's own data as JSON: account, record and own tickets (no internal notes).

    The student comes from the session only; no request value can pick another record.
    Developers in view-as and other roles are refused: this is the student's own export.
    """
    if current_user.role != "student" or session.get("view_as"):
        abort(403)
    student_id = current_user.student_id or current_user.username
    account = get_user_by_username(current_user.username) or {}
    try:
        record = get_student_record(student_id, Path(DOCUMENTS_DIR))  # the same record the profile shows
    except Exception:
        record = None
    tickets = []
    for t in get_tickets_for_user(current_user):
        if t.get("creator_id") != int(current_user.id):
            continue
        tickets.append({
            "ticket_number": t.get("ticket_number"), "title": t.get("title"), "category": t.get("category"),
            "status": t.get("status"), "description": t.get("description"), "created_at": t.get("created_at"),
            "resolution_notes": t.get("resolution_notes"),
            "messages": [{"from_role": m.get("sender_role"), "message": m.get("message"), "at": m.get("created_at")}
                         for m in get_ticket_messages(t["id"], include_internal=False)],
        })
    data = {
        "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "account": {k: account.get(k) for k in ("username", "role", "student_id", "active", "created_at")},
        "record": {k: v for k, v in (record or {}).items() if k not in ("id", "deleted_at")} or None,
        "tickets": tickets,
    }
    log_audit_event(actor_user_id=current_user.id, actor_username=current_user.username,
                    effective_role=current_user.role, effective_student_id=student_id, action="profile.download_data",
                    endpoint=request.path, detail="Downloaded own data (JSON)", status="success",
                    ip_address=request.remote_addr)
    body = json.dumps(data, indent=2, default=str)
    return Response(body, mimetype="application/json",
                    headers={"Content-Disposition": f'attachment; filename="my_data_{student_id}.json"'})


@app.route('/settings', methods=['GET'])
@login_required
def settings_page():
    """Application preferences and accessibility settings."""
    return render_template(
        'settings.html',
        active_page='settings'
    )


@app.route('/system_info', methods=['GET'])
@permission_required('system.config')
def system_info_page():
    """System & Model Diagnostics View."""
    ollama_ok = check_ollama_health()
    models = list_ollama_models()
    db_stats = stats()

    return render_template(
        'system_info.html',
        ollama_ok=ollama_ok,
        models=models,
        db_stats=db_stats,
        ollama_url=OLLAMA_BASE_URL,
        embedding_model=EMBEDDING_MODEL_NAME,
        active_page='system'
    )


@app.route('/api/upload', methods=['POST'])
@permission_required('docs.upload')
def api_upload():
    """Handle document uploads, parsing, chunking, and ChromaDB vector indexing with streaming progress and visibility tagging."""
    uploaded_files = request.files.getlist('files')
    visibility = request.form.get('visibility', 'internal').strip().lower()
    clean_visibility = "public" if visibility == "public" else "internal"
    
    is_ajax = 'application/json' in request.headers.get('Accept', '') or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    
    if not uploaded_files or not uploaded_files[0].filename:
        if is_ajax:
            return jsonify({"status": "error", "message": "No files selected."}), 400
        flash("No files selected for upload.", "warning")
        return redirect(url_for('documents_page'))

    files_data = []
    for f in uploaded_files:
        if f.filename:
            files_data.append((f.filename, f.read()))

    counts = {"indexed": 0, "skipped": 0}  # read after generate() runs on the non-AJAX path

    def generate():
        known = ingested_hashes()

        for filename, content in files_data:
            try:
                if is_ajax:
                    yield json.dumps({"status": "progress", "message": f"Processing file: {filename} ({clean_visibility})..."}) + "\n"
                
                if not content:
                    continue
                digest = file_hash(content)
                if digest in known:
                    counts["skipped"] += 1
                    if is_ajax:
                        yield json.dumps({"status": "progress", "message": f"Skipping {filename} (already indexed)."}) + "\n"
                    continue

                if is_ajax:
                    yield json.dumps({"status": "progress", "message": f"Indexing {filename} with '{clean_visibility}' visibility..."}) + "\n"
                # Same path as startup and `python -m src.ingest`. Index a temporary copy first, so a
                # file that cannot be read never overwrites (or un-indexes) a good one of the same name.
                with tempfile.TemporaryDirectory() as tmp_dir:
                    tmp_file = Path(tmp_dir) / Path(filename).name
                    tmp_file.write_bytes(content)
                    stored = index_file(tmp_file, clean_visibility, digest, source=filename)
                if stored:
                    save_path = Path(DOCUMENTS_DIR) / filename
                    save_path.parent.mkdir(parents=True, exist_ok=True)
                    save_path.write_bytes(content)
                else:
                    if is_ajax:
                        yield json.dumps({"status": "error", "message": f"Extraction failed for {filename}. The file might be empty or unsupported."}) + "\n"
                    continue

                known.add(digest)
                counts["indexed"] += 1
                
                log_audit_event(
                    actor_user_id=current_user.id,
                    actor_username=current_user.username,
                    effective_role=current_user.role,
                    action="document_upload",
                    endpoint="/api/upload",
                    detail=f"File: {filename}, Scope: {clean_visibility}, Chunks: {stored}",
                    sources=filename,
                    status="success",
                    ip_address=request.remote_addr
                )

                if is_ajax:
                    yield json.dumps({"status": "progress", "message": f"Finished {filename}!"}) + "\n"
            except Exception as e:
                if is_ajax:
                    yield json.dumps({"status": "error", "message": f"Error processing {filename}: {str(e)}"}) + "\n"
                else:
                    flash(f"Error processing {filename}: {e}", "danger")

        if is_ajax:
            yield json.dumps({"status": "done", "indexed": counts["indexed"], "skipped": counts["skipped"]}) + "\n"

    if is_ajax:
        return Response(stream_with_context(generate()), mimetype='application/x-ndjson')
    
    for _ in generate():
        pass
        
    if counts["indexed"] > 0:
        flash(f"Successfully indexed {counts['indexed']} new document(s) ({clean_visibility}).", "success")
    elif counts["skipped"] > 0:
        flash(f"Skipped {counts['skipped']} duplicate file(s) already present in database.", "info")

    return redirect(url_for('documents_page'))


@app.route('/api/update_doc_visibility', methods=['POST'])
@permission_required('docs.tag')
def api_update_doc_visibility():
    """Toggle document visibility between 'public' and 'internal'."""
    source_name = request.form.get('source_name', '').strip()
    new_visibility = request.form.get('new_visibility', 'internal').strip().lower()
    clean_visibility = "public" if new_visibility == "public" else "internal"

    if source_name in VIRTUAL_SOURCES:
        # Ticket FAQ entries quote students' own issues: they stay staff-only.
        flash(f"'{source_name}' is built from support tickets and always stays internal.", "warning")
        return redirect(url_for('documents_page'))
    if source_name:
        update_source_visibility(source_name, clean_visibility)
        log_audit_event(
            actor_user_id=current_user.id,
            actor_username=current_user.username,
            effective_role=current_user.role,
            action="update_visibility",
            endpoint="/api/update_doc_visibility",
            detail=f"{source_name} -> {clean_visibility}",
            sources=source_name,
            status="success",
            ip_address=request.remote_addr
        )
        flash(f"Document '{source_name}' visibility set to {clean_visibility.upper()}.", "info")
    return redirect(url_for('documents_page'))


@app.route('/api/delete_doc', methods=['POST'])
@permission_required('docs.delete')
def api_delete_doc():
    """Delete document source and vector embeddings."""
    source_name = request.form.get('source_name')
    if source_name:
        try:
            recycle.delete_document(source_name, current_user.username, documents_dir=DOCUMENTS_DIR)
        except recycle.RecycleError as e:
            flash(str(e), "warning")
            return redirect(url_for('documents_page'))
        log_audit_event(
            actor_user_id=current_user.id,
            actor_username=current_user.username,
            effective_role=current_user.role,
            action="document_delete",
            endpoint="/api/delete_doc",
            detail=f"Deleted source: {source_name}",
            sources=source_name,
            status="success",
            ip_address=request.remote_addr
        )
        flash(f"Document '{source_name}' moved to the recycle bin (restorable for {recycle.RECYCLE_DAYS} days).", "info")
    return redirect(url_for('documents_page'))


@app.route('/health', methods=['GET'])
@app.route('/api/health', methods=['GET'])
def health_check():
    """
    Lightweight, non-blocking orchestrator health-check ping endpoint.
    Guaranteed to respond immediately (< 1ms) to Kubernetes / Docker / AWS ECS probes without starving or blocking.
    """
    return jsonify({
        "status": "healthy",
        "service": "amypo-qa-system",
        "timestamp": time.time()
    }), 200


_PROJECT_DIR = Path(__file__).resolve().parent
_SWAGGER_DIR = _PROJECT_DIR / 'static' / 'vendor' / 'swagger-ui'


@app.route('/openapi.yaml', methods=['GET'])
def openapi_spec():
    """The OpenAPI spec for /api/v1/* and the upload and voice endpoints."""
    return send_from_directory(_PROJECT_DIR, 'openapi.yaml', mimetype='application/yaml')


@app.route('/docs', methods=['GET'])
def api_docs():
    """Swagger UI served from a local copy (no CDN), so the docs work offline."""
    swagger_ready = all((_SWAGGER_DIR / f).is_file() for f in ('swagger-ui-bundle.js', 'swagger-ui.css'))
    return render_template('api_docs.html', swagger_ready=swagger_ready)


@app.route('/api/system/memory', methods=['GET', 'POST'])
@login_required
@permission_required("system.config")
def api_system_memory():
    """Report process resident memory and allow on-demand garbage collection and malloc trimming."""
    from src.memory_utils import trim_memory, get_process_memory_mb
    if request.method == 'POST':
        collected = trim_memory()
        mem = get_process_memory_mb()
        return jsonify({"status": "trimmed", "objects_collected": collected, **mem})
    return jsonify(get_process_memory_mb())


@app.after_request
def auto_memory_maintenance(response):
    """Automatically trim glibc heap after memory-intensive mutation operations."""
    if request.path in ('/api/upload', '/api/reset_db', '/api/verify_trust') or request.method in ('POST', 'DELETE'):
        from src.memory_utils import trim_memory
        trim_memory()
    return response


@app.route('/api/stream_query', methods=['POST'])
@login_required
def api_stream_query():
    """Stream an answer as Server-Sent Events, scoped to what the current role may see.

    Routing and evidence come from pipeline.prepare(); this route only streams the model.
    """
    data = request.get_json() or {}
    query = data.get('query', '').strip()
    model = data.get('model') or pipeline.default_model()
    sources = data.get('sources', [])
    mode = data.get('mode', 'rag')
    try:
        top_k = max(1, min(pipeline.MAX_TOP_K, int(data.get('top_k', pipeline.DEFAULT_TOP_K))))
    except (TypeError, ValueError):
        top_k = pipeline.DEFAULT_TOP_K

    if _developer_as_self():
        return jsonify({"error": "Developers ask questions from /dev/debug or in view-as."}), 403
    if not query:
        return jsonify({"error": "Empty query"}), 400

    scope = scope_for(current_user)

    # Record query into immutable audit trail with actor vs effective role
    eff_role = session.get("view_as", {}).get("role") if session.get("view_as") else current_user.role
    eff_stu_id = session.get("view_as", {}).get("student_id") if session.get("view_as") else getattr(current_user, "student_id", None)
    log_audit_event(
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        effective_role=eff_role,
        effective_student_id=eff_stu_id,
        action="stream_query",
        endpoint="/api/stream_query",
        detail=query[:200],
        status="success",
        ip_address=request.remote_addr
    )

    def sse(event: dict) -> str:
        return f"data: {json.dumps(event, default=str)}\n\n"

    def event_stream():
        # Flush immediate SSE comment so Cloudflare / reverse proxies immediately open the stream
        yield ": ping\n\n"
        try:
            plan = pipeline.prepare(query, scope, mode=mode, top_k=top_k, sources=sources, model=model)
            yield sse(plan.context_event())
            if plan.instant_answer is not None:
                yield sse({'token': plan.instant_answer})
                if plan.registry_verified:
                    yield sse({'type': 'verification', 'result': {'score': 100, 'mode': 'registry'}})
                return
            for stream_chunk in generate_ollama_stream(prompt=plan.prompt, model_name=model):
                yield stream_chunk
        except Exception as e:
            yield sse({'error': f'Streaming backend error: {str(e)}'})

    response = Response(stream_with_context(event_stream()), mimetype="text/event-stream")
    response.headers['Cache-Control'] = 'no-cache, no-transform'
    response.headers['X-Accel-Buffering'] = 'no'
    return response


@app.route('/api/verify_trust', methods=['POST'])
@login_required
def api_verify_trust():
    """Fact-check an answer against its evidence with the local NLI model."""
    data = request.get_json() or {}
    draft_answer = data.get('answer', '').strip()
    context_texts = data.get('context_texts', [])
    
    if not isinstance(context_texts, list):
        return jsonify({"status": "error", "message": "context_texts must be a list"}), 400
    if not draft_answer or not context_texts:
        return jsonify({"score": None, "claims": [], "counts": {}})
        
    try:
        from src.trust_layer import verify_claims
        verification = verify_claims(draft_answer, context_texts)
    except Exception as e:
        print(f"[TRUST LAYER] Verification unavailable: {e}")
        return jsonify({"status": "error", "message": "Trust verification is temporarily unavailable."}), 503
    return jsonify(verification)


MAX_VOICE_UPLOAD_BYTES = 10 * 1024 * 1024  # ~10 MB is minutes of opus audio; clips are capped at 30 s client-side


@app.route('/api/transcribe', methods=['POST'])
@login_required
def api_transcribe():
    """Offline speech-to-text: browser records audio, local faster-whisper transcribes it."""
    if os.environ.get("VOICE_ENABLED", "1") == "0":
        return jsonify({"status": "error", "message": "Voice input is turned off on this server."}), 503
    if request.content_length and request.content_length > MAX_VOICE_UPLOAD_BYTES:
        return jsonify({"status": "error", "message": "Recording too long. Keep voice questions under 30 seconds."}), 413
    audio = request.files.get('audio')
    if audio is None:
        return jsonify({"status": "error", "message": "No audio received."}), 400
    data = audio.read(MAX_VOICE_UPLOAD_BYTES + 1)
    if len(data) > MAX_VOICE_UPLOAD_BYTES:
        return jsonify({"status": "error", "message": "Recording too long. Keep voice questions under 30 seconds."}), 413
    try:
        from src.stt import transcribe
        started = time.time()
        text = transcribe(data)
    except Exception as e:
        print(f"[VOICE] Transcription failed: {type(e).__name__}: {e}", flush=True)
        return jsonify({"status": "error", "message": "Could not understand the recording. Please try again."}), 422
    return jsonify({"status": "ok", "text": text, "seconds": round(time.time() - started, 2)})


# =========================================================================
# Issue Resolving & Support Ticket Routes
# =========================================================================

@app.route('/tickets', methods=['GET'])
@login_required
def tickets_list():
    """List issues and support tickets scoped strictly to user role."""
    status_filter = request.args.get('status')
    category_filter = request.args.get('category')
    priority_filter = request.args.get('priority')
    target_filter = request.args.get('target')

    tickets = get_tickets_for_user(
        current_user,
        status_filter=status_filter,
        category_filter=category_filter,
        priority_filter=priority_filter,
        target_filter=target_filter
    )
    ticket_stats = get_ticket_stats(current_user)

    # Determine eligible categories and available targets based on role
    if current_user.is_student:
        available_categories = CATEGORIES_STUDENT
        default_target = "placement"
    elif current_user.is_placement:
        available_categories = CATEGORIES_PLACEMENT
        default_target = "developer"
    else:
        available_categories = CATEGORIES_DEVELOPER
        default_target = "developer"

    return render_template(
        'tickets/list.html',
        active_page='tickets',
        tickets=tickets,
        ticket_stats=ticket_stats,
        available_categories=available_categories,
        default_target=default_target,
        status_filter=status_filter,
        category_filter=category_filter,
        priority_filter=priority_filter,
        target_filter=target_filter
    )


@app.route('/tickets/create', methods=['POST'])
@login_required
def create_ticket_route():
    """File a new issue / discrepancy ticket."""
    title = request.form.get('title', '').strip()
    category = request.form.get('category', '').strip()
    priority = request.form.get('priority', 'medium').strip().lower()
    description = request.form.get('description', '').strip()
    target_role = request.form.get('target_role', '').strip().lower()

    if not title or not description:
        flash("Ticket title and description cannot be empty.", "warning")
        return redirect(url_for('tickets_list'))

    # If student, target is placement by default unless reporting a technical system issue
    if current_user.is_student:
        if category == "technical_issue":
            target_role = target_role if target_role in ("placement", "developer") else "developer"
        else:
            target_role = "placement"
        student_id = current_user.student_id or None
    elif current_user.is_placement:
        target_role = target_role if target_role in ("placement", "developer") else "developer"
        student_id = request.form.get('student_id', '').strip() or None
    else:
        target_role = target_role if target_role in ("placement", "developer") else "placement"
        student_id = request.form.get('student_id', '').strip() or None

    ticket_id = create_ticket(
        creator_id=current_user.id,
        creator_username=current_user.username,
        creator_role=current_user.role,
        target_role=target_role,
        category=category,
        priority=priority,
        title=title,
        description=description,
        student_id=student_id
    )

    log_audit_event(
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        effective_role=current_user.role,
        action="ticket.create",
        endpoint="/tickets/create",
        detail=f"Created ticket #{ticket_id}: '{title}' -> target: {target_role}",
        status="success",
        ip_address=request.remote_addr
    )

    flash("Issue ticket submitted successfully. Support team has been notified.", "success")
    return redirect(url_for('view_ticket_route', ticket_id=ticket_id))


@app.route('/tickets/<int:ticket_id>', methods=['GET'])
@login_required
def view_ticket_route(ticket_id: int):
    """View ticket details, student record context, and discussion thread."""
    ticket = get_ticket_by_id(ticket_id)
    if not ticket:
        flash("Ticket not found.", "warning")
        return redirect(url_for('tickets_list'))

    if not can_user_access_ticket(current_user, ticket):
        log_audit_event(
            actor_user_id=current_user.id,
            actor_username=current_user.username,
            effective_role=current_user.role,
            action="ticket.unauthorized_access",
            endpoint=f"/tickets/{ticket_id}",
            detail=f"Denied access to ticket #{ticket_id}",
            status="forbidden",
            ip_address=request.remote_addr
        )
        flash("Access Denied: You do not have permission to view this ticket.", "danger")
        return redirect(url_for('tickets_list'))

    # Student cannot see internal notes; coordinators and developers can
    messages = get_ticket_messages(ticket_id, include_internal=not current_user.is_student)

    # Optional: fetch student record snapshot if ticket has a student_id
    student_record = None
    # The record snapshot is student data: never shown to a developer, even in view-as.
    if ticket.get("student_id") and not current_user.is_developer:
        try:
            student_record = get_student_record(ticket["student_id"], DOCUMENTS_DIR)
        except Exception:
            student_record = None

    return render_template(
        'tickets/view.html',
        active_page='tickets',
        ticket=ticket,
        messages=messages,
        student_record=student_record
    )


@app.route('/tickets/<int:ticket_id>/reply', methods=['POST'])
@login_required
def reply_ticket_route(ticket_id: int):
    """Post a threaded reply or internal note on a ticket."""
    ticket = get_ticket_by_id(ticket_id)
    if not ticket or not can_user_access_ticket(current_user, ticket):
        flash("Access Denied or Ticket not found.", "danger")
        return redirect(url_for('tickets_list'))

    message = request.form.get('message', '').strip()
    if not message:
        flash("Message cannot be blank.", "warning")
        return redirect(url_for('view_ticket_route', ticket_id=ticket_id))

    is_internal = False
    # Only placement officers and developers can post internal notes
    if not current_user.is_student:
        is_internal = request.form.get('is_internal_note') == '1'

    add_ticket_message(
        ticket_id=ticket_id,
        sender_id=current_user.id,
        sender_username=current_user.username,
        sender_role=current_user.role,
        message=message,
        is_internal_note=is_internal
    )

    # If ticket was resolved or closed and student replies, reopen ticket as in_progress
    if current_user.is_student and ticket["status"] in ("resolved", "closed"):
        update_ticket_status(ticket_id, "in_progress")

    log_audit_event(
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        effective_role=current_user.role,
        action="ticket.reply",
        endpoint=f"/tickets/{ticket_id}/reply",
        detail=f"Replied on ticket #{ticket_id} (Internal Note: {is_internal})",
        status="success",
        ip_address=request.remote_addr
    )

    flash("Reply posted successfully.", "success")
    return redirect(url_for('view_ticket_route', ticket_id=ticket_id))


@app.route('/tickets/<int:ticket_id>/status', methods=['POST'])
@login_required
def update_ticket_status_route(ticket_id: int):
    """Update ticket resolution status and documentation."""
    ticket = get_ticket_by_id(ticket_id)
    if not ticket or not can_user_access_ticket(current_user, ticket):
        flash("Access Denied or Ticket not found.", "danger")
        return redirect(url_for('tickets_list'))

    new_status = request.form.get('status', '').strip().lower()
    resolution_notes = request.form.get('resolution_notes', None)

    # Students can only close their own ticket if it is resolved, or reopen it
    if current_user.is_student:
        if new_status not in ("closed", "open"):
            flash("Students can only mark resolved tickets as Closed or Reopen them.", "warning")
            return redirect(url_for('view_ticket_route', ticket_id=ticket_id))
    else:
        # Placement and Developers have full status management
        if new_status not in ("open", "in_progress", "resolved", "closed"):
            flash("Invalid status selected.", "warning")
            return redirect(url_for('view_ticket_route', ticket_id=ticket_id))

    update_ticket_status(
        ticket_id=ticket_id,
        new_status=new_status,
        resolution_notes=resolution_notes,
        assigned_to_id=current_user.id if new_status == 'in_progress' and not ticket.get('assigned_to_id') else None,
        assigned_to_username=current_user.username if new_status == 'in_progress' and not ticket.get('assigned_to_id') else None
    )

    # If resolution notes were provided, also record them as an explicit system message in the thread
    if resolution_notes and resolution_notes.strip():
        add_ticket_message(
            ticket_id=ticket_id,
            sender_id=current_user.id,
            sender_username=current_user.username,
            sender_role=current_user.role,
            message=f"**Official Resolution:** {resolution_notes.strip()}",
            is_internal_note=False
        )

    log_audit_event(
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        effective_role=current_user.role,
        action="ticket.status_update",
        endpoint=f"/tickets/{ticket_id}/status",
        detail=f"Ticket #{ticket_id} status changed to '{new_status}'",
        status="success",
        ip_address=request.remote_addr
    )

    flash(f"Ticket status updated to {new_status.replace('_', ' ').capitalize()}.", "info")
    return redirect(url_for('view_ticket_route', ticket_id=ticket_id))


@app.errorhandler(403)
def forbidden_error(e):
    return render_template('errors/403.html'), 403


@app.errorhandler(404)
def not_found_error(e):
    return render_template('errors/404.html'), 404


@app.errorhandler(500)
def internal_error(e):
    devtools.record_error(getattr(e, "original_exception", None) or e, request.path)
    return render_template('errors/500.html'), 500


if __name__ == '__main__':
    port = int(os.environ.get("PORT", 5000))
    print("\n" + "=" * 65)
    print("  LOCAL DATABASE QA SYSTEM (3-TIER RBAC & DEVELOPER CONTROL)")
    print(f"  ACCESS AT: http://127.0.0.1:{port}")
    print("=" * 65 + "\n")
    host = os.environ.get("HOST", "127.0.0.1")
    debug = os.environ.get("FLASK_DEBUG", "0").lower() in ("1", "true", "yes")
    app.run(host=host, port=port, debug=debug)
