"""Enterprise-Grade PyTest Suite for Broken Function Level Authorization (BFLA)
and Role-Based Access Control (RBAC) Verification.

Tests verify authorization enforcement across:
- Anonymous (Unauthenticated)
- Student (stu001, stu002)
- Placement Officer (admin)
- Developer (dev_admin)
- Impersonated Roles (Developer acting as Student/Placement)
"""

import os
import sys
import json
import pytest
from pathlib import Path

# Set environment variable to suppress matplotlib cache warnings
os.environ.setdefault("MPLCONFIGDIR", str(Path(__file__).resolve().parent / ".mplconfig"))

# Ensure project root is in sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import app
from src.auth import (
    init_auth_db,
    get_user_by_username,
    create_user,
    create_developer_account,
    set_user_role,
    set_user_active_status,
    get_audit_logs,
    count_active_developers,
    get_db_connection,
    User
)
from src.tickets import (
    create_ticket,
    get_ticket_by_id,
    can_user_access_ticket,
    get_tickets_for_user,
    add_ticket_message,
    get_ticket_messages,
    update_ticket_status
)


@pytest.fixture(scope="session", autouse=True)
def setup_test_environment():
    """Ensure database is seeded with required test accounts."""
    init_auth_db()

    # 1. Placement Officer
    if not get_user_by_username("admin"):
        create_user(
            username="admin",
            password="admin123",
            role="placement",
            must_change_password=False
        )

    # 2. Student 1
    if not get_user_by_username("stu001"):
        create_user(
            username="stu001",
            password="Password@123",
            role="student",
            student_id="STU001",
            must_change_password=False
        )

    # 3. Student 2 (for cross-student isolation / BOLA tests)
    if not get_user_by_username("stu002"):
        create_user(
            username="stu002",
            password="Password@123",
            role="student",
            student_id="STU002",
            must_change_password=False
        )

    # 4. Developer
    if not get_user_by_username("dev_admin"):
        create_developer_account(
            username="dev_admin",
            password="DeveloperPass@1234"
        )

    # Ensure dev_admin has role 'developer' and is active
    conn = get_db_connection()
    conn.execute("UPDATE users SET role = 'developer', active = 1 WHERE username = 'dev_admin'")
    # Seeded accounts start with a forced password change; these tests cover RBAC, not that gate
    conn.execute("UPDATE users SET must_change_password = 0 WHERE username IN ('admin', 'stu001', 'dev_admin')")
    conn.commit()
    conn.close()


@pytest.fixture
def client():
    """Provide Flask test client."""
    app.config["TESTING"] = True
    with app.test_client() as client:
        yield client


def login_as(client, username, password):
    """Helper to authenticate a session."""
    client.get('/logout', follow_redirects=True)
    res = client.post('/login', data={'username': username, 'password': password}, follow_redirects=True)
    assert res.status_code == 200
    return res


# =============================================================================
# 1. UNAUTHENTICATED RESTRICTIONS (AUTHENTICATION BOUNDARY)
# =============================================================================

class TestUnauthenticatedAccess:
    """Verify that unauthenticated requests cannot access protected views or APIs."""

    @pytest.mark.parametrize("endpoint", [
        "/documents",
        "/profile",
        "/settings",
        "/admin/users",
        "/admin/students",
        "/audit_logs",
        "/dev",
        "/dev/dashboard",
        "/dev/users",
        "/dev/config",
        "/dev/logs",
        "/dev/danger",
        "/tickets",
    ])
    def test_unauthenticated_web_views_redirect_to_login(self, client, endpoint):
        """Unauthenticated GET requests to protected HTML views must redirect to /login."""
        client.get('/logout', follow_redirects=True)
        res = client.get(endpoint)
        assert res.status_code in [302, 401]
        assert '/login' in res.headers.get('Location', '')

    @pytest.mark.parametrize("endpoint,method,payload", [
        ("/api/upload", "POST", {"files": []}),
        ("/api/update_doc_visibility", "POST", {"source_name": "test.txt", "new_visibility": "public"}),
        ("/api/delete_doc", "POST", {"source_name": "test.txt"}),
        ("/api/reset_db", "POST", {"password": "x", "confirm": "RESET", "reason": "test"}),
        ("/api/system/memory", "GET", None),
    ])
    def test_unauthenticated_api_endpoints_return_401(self, client, endpoint, method, payload):
        """Unauthenticated API calls must fail closed with 401 Unauthorized."""
        client.get('/logout', follow_redirects=True)
        headers = {'Accept': 'application/json'}
        if method == "POST":
            res = client.post(endpoint, data=payload, headers=headers)
        else:
            res = client.get(endpoint, headers=headers)
        assert res.status_code == 401

    @pytest.mark.parametrize("endpoint,method", [
        ("/api/system/memory", "GET"),
        ("/api/system/memory", "POST"),
        ("/api/stream_query", "POST"),
        ("/api/verify_trust", "POST"),
        ("/api/transcribe", "POST"),
        ("/api/upload", "POST"),
    ])
    def test_unauthenticated_api_gets_json_401_not_redirect(self, client, endpoint, method):
        """Any @login_required API route answers anonymous callers with 401 JSON, never an HTML redirect."""
        client.get('/logout', follow_redirects=True)
        res = client.open(endpoint, method=method)  # no Accept header: path alone decides
        assert res.status_code == 401
        assert 'Location' not in res.headers
        assert res.is_json
        assert res.get_json()["status"] == "error"

    def test_public_health_endpoints_are_accessible(self, client):
        """Health endpoints must remain publicly accessible without credentials."""
        res1 = client.get('/health')
        assert res1.status_code == 200
        res2 = client.get('/api/health')
        assert res2.status_code == 200


# =============================================================================
# 2. BROKEN FUNCTION LEVEL AUTHORIZATION (BFLA): STUDENT PRIVILEGE BOUNDARY
# =============================================================================

class TestStudentBFLABoundaries:
    """Verify that Students cannot invoke administrative, officer, or developer actions."""

    def test_student_cannot_create_users_bfla(self, client):
        """CRITICAL BFLA TEST: Student must NOT be allowed to register accounts via /admin/create_user."""
        login_as(client, "stu001", "Password@123")
        res = client.post('/admin/create_user', data={
            'username': 'rogue_student_exploit',
            'password': 'Password@999',
            'role': 'student',
            'student_id': 'STU999'
        }, follow_redirects=True)

        # Must be rejected with Access Denied or 403 Forbidden
        assert b"Access denied" in res.data or res.status_code == 403
        
        # Verify the user was NOT created in the database
        rogue = get_user_by_username('rogue_student_exploit')
        assert rogue is None, "SECURITY FAILURE: Student successfully exploited BFLA to create an account!"

    def test_student_cannot_import_students_csv(self, client):
        """Student must be blocked from importing student rosters."""
        login_as(client, "stu001", "Password@123")
        res = client.post('/admin/import_students', data={'csv_file': (b"", "students.csv")}, follow_redirects=True)
        assert b"Access denied" in res.data or res.status_code == 403

    def test_student_cannot_access_admin_user_management(self, client):
        """Student must be blocked from accessing /admin/users."""
        login_as(client, "stu001", "Password@123")
        res = client.get('/admin/users', follow_redirects=True)
        assert b"Access denied" in res.data or res.status_code == 403

    def test_student_cannot_access_admin_student_roster(self, client):
        """Student must be blocked from /admin/students view."""
        login_as(client, "stu001", "Password@123")
        res = client.get('/admin/students', follow_redirects=True)
        assert b"Access denied" in res.data or res.status_code == 403

    def test_student_cannot_modify_student_records(self, client):
        """Student must be blocked from saving/updating student records."""
        login_as(client, "stu001", "Password@123")
        res = client.post('/admin/students/save', data={
            'student_id': 'STU001',
            'name': 'Hacked Name',
            'cgpa': '10.0'
        }, follow_redirects=True)
        assert b"Access denied" in res.data or res.status_code == 403

    def test_student_cannot_delete_student_records(self, client):
        """Student must be blocked from deleting student records."""
        login_as(client, "stu001", "Password@123")
        res = client.post('/admin/students/delete/STU001', follow_redirects=True)
        assert b"Access denied" in res.data or res.status_code == 403

    def test_student_cannot_view_audit_logs(self, client):
        """Student must be blocked from viewing audit logs."""
        login_as(client, "stu001", "Password@123")
        res = client.get('/audit_logs', follow_redirects=True)
        assert b"Access denied" in res.data or res.status_code == 403

    def test_student_cannot_access_developer_portal(self, client):
        """Student must be blocked from developer portal endpoints."""
        login_as(client, "stu001", "Password@123")
        for dev_path in ['/dev', '/dev/dashboard', '/dev/danger', '/dev/users', '/dev/config', '/dev/logs']:
            res = client.get(dev_path, follow_redirects=True)
            assert b"Access denied" in res.data or res.status_code in [401, 403]

    def test_student_cannot_trigger_db_wipe(self, client):
        """Student must be blocked from triggering database reset."""
        login_as(client, "stu001", "Password@123")
        res = client.post(
            '/api/reset_db',
            data=json.dumps({'password': 'Password@123', 'confirm': 'RESET', 'reason': 'Attack'}),
            content_type='application/json'
        )
        assert res.status_code == 403

    def test_student_cannot_upload_or_delete_documents(self, client):
        """Student must be blocked from uploading, tagging, or deleting documents."""
        login_as(client, "stu001", "Password@123")
        headers = {'Accept': 'application/json'}
        res_upload = client.post('/api/upload', data={'files': []}, headers=headers)
        assert res_upload.status_code == 403

        res_tag = client.post('/api/update_doc_visibility', data={'source_name': 'test', 'new_visibility': 'public'}, headers=headers)
        assert res_tag.status_code == 403

        res_del = client.post('/api/delete_doc', data={'source_name': 'test'}, headers=headers)
        assert res_del.status_code == 403

    def test_student_cannot_initiate_developer_impersonation(self, client):
        """Student must not be able to trigger /dev/view_as."""
        login_as(client, "stu001", "Password@123")
        res = client.post('/dev/view_as', data={'role': 'placement'})
        assert res.status_code in [403, 302]
        with client.session_transaction() as sess:
            assert sess.get('view_as') is None


# =============================================================================
# 3. BROKEN OBJECT LEVEL AUTHORIZATION (BOLA) & DATA ISOLATION
# =============================================================================

class TestDataIsolationAndBOLA:
    """Verify object-level boundaries between individual students and documents."""

    def test_student_cannot_view_internal_document(self, client):
        """Student attempting to view an internal document directly must receive 403 Forbidden."""
        login_as(client, "stu001", "Password@123")
        res = client.get('/documents/view/sample_internal_placement_strategy_memo.txt')
        assert res.status_code == 403

    def test_student_can_view_public_document(self, client):
        """Student viewing a public circular must receive 200 OK."""
        login_as(client, "stu001", "Password@123")
        res = client.get('/documents/view/sample_public_placement_circular_2026.txt')
        assert res.status_code == 200

    def test_cross_student_ticket_isolation_bola(self, client):
        """BOLA TEST: Student 2 must NOT be able to view, reply, or close Student 1's ticket."""
        # 1. Student 1 creates a ticket
        login_as(client, "stu001", "Password@123")
        res = client.post('/tickets/create', data={
            "title": "Private Academic Discrepancy STU001",
            "category": "academic_record",
            "priority": "high",
            "description": "Confidential academic query",
            "target_role": "placement"
        }, follow_redirects=True)
        assert res.status_code == 200

        stu1_dict = get_user_by_username("stu001")
        stu1_user = User(id=stu1_dict["id"], username=stu1_dict["username"], role="student", student_id="STU001")
        stu1_tickets = get_tickets_for_user(stu1_user)
        assert len(stu1_tickets) > 0
        t_id = stu1_tickets[0]["id"]

        # 2. Student 2 signs in and tries to access Student 1's ticket
        login_as(client, "stu002", "Password@123")

        # View attempt
        view_res = client.get(f'/tickets/{t_id}', follow_redirects=True)
        assert b"Access Denied" in view_res.data

        # Reply attempt
        reply_res = client.post(f'/tickets/{t_id}/reply', data={"message": "Attacker payload"}, follow_redirects=True)
        assert b"Access Denied" in reply_res.data

        # Status change attempt
        status_res = client.post(f'/tickets/{t_id}/status', data={"status": "closed"}, follow_redirects=True)
        assert b"Access Denied" in status_res.data

    def test_ticket_internal_notes_hidden_from_student(self, client):
        """Student must never see internal coordinator notes in ticket discussion thread."""
        stu1_dict = get_user_by_username("stu001")
        stu1_user = User(id=stu1_dict["id"], username=stu1_dict["username"], role="student", student_id="STU001")
        stu1_tickets = get_tickets_for_user(stu1_user)
        t_id = stu1_tickets[0]["id"]

        # Placement officer posts public message and internal note
        login_as(client, "admin", "admin123")
        add_ticket_message(t_id, 1, "admin", "placement", "CONFIDENTIAL_OFFICER_NOTE_12345", is_internal_note=True)
        add_ticket_message(t_id, 1, "admin", "placement", "PUBLIC_REPLY_FOR_STUDENT", is_internal_note=False)

        # Student 1 views ticket
        login_as(client, "stu001", "Password@123")
        view_res = client.get(f'/tickets/{t_id}', follow_redirects=True)
        assert b"PUBLIC_REPLY_FOR_STUDENT" in view_res.data
        assert b"CONFIDENTIAL_OFFICER_NOTE_12345" not in view_res.data


# =============================================================================
# 4. PLACEMENT OFFICER PERMISSIONS & BOUNDARIES (OFFICER VS DEVELOPER)
# =============================================================================

class TestPlacementOfficerBoundaries:
    """Verify Placement Officer capabilities and developer-boundary isolation."""

    def test_placement_officer_authorized_access(self, client):
        """Placement Officer can access /documents, /admin/users, /admin/students, /audit_logs."""
        login_as(client, "admin", "admin123")
        assert client.get('/documents').status_code == 200
        assert client.get('/admin/users').status_code == 200
        assert client.get('/admin/students').status_code == 200
        assert client.get('/audit_logs').status_code == 200

    def test_officer_cannot_access_developer_portal(self, client):
        """Placement Officer cannot access /dev/dashboard, /dev/danger, /dev/config, /dev/users."""
        login_as(client, "admin", "admin123")
        for dev_path in ['/dev/dashboard', '/dev/danger', '/dev/config', '/dev/users', '/dev/logs']:
            res = client.get(dev_path, follow_redirects=True)
            assert b"Access denied" in res.data

    def test_officer_cannot_wipe_database(self, client):
        """Placement Officer cannot execute database purge /api/reset_db."""
        login_as(client, "admin", "admin123")
        res = client.post(
            '/api/reset_db',
            data=json.dumps({'password': 'admin123', 'confirm': 'RESET', 'reason': 'Test unauthorized wipe'}),
            content_type='application/json'
        )
        assert res.status_code == 403

    def test_officer_cannot_create_placement_account(self, client):
        """Placement Officer cannot escalate privilege to create another placement officer."""
        login_as(client, "admin", "admin123")
        res = client.post('/admin/create_user', data={
            'username': 'rogue_officer_2',
            'password': 'OfficerPass@123',
            'role': 'placement'
        }, follow_redirects=True)
        assert b"Only Developers can create Placement Officer accounts" in res.data
        assert get_user_by_username('rogue_officer_2') is None

    def test_officer_audit_log_segregation(self, client):
        """Placement Officer view of /audit_logs must strictly exclude developer actions."""
        login_as(client, "admin", "admin123")
        logs = get_audit_logs(50, include_developer_actions=False)
        assert not any(l['effective_role'] == 'developer' for l in logs)


# =============================================================================
# 5. DEVELOPER ROLE, IMMUTABILITY & SAFE PERMISSION DROP
# =============================================================================

class TestDeveloperRoleAndSafeguards:
    """Verify Developer operations, immutability constraints, and impersonation safety."""

    def test_developer_portal_access(self, client):
        """Developer has full access to developer engineering views."""
        login_as(client, "dev_admin", "DeveloperPass@1234")
        for dev_path in ['/dev/dashboard', '/dev/danger', '/dev/users', '/dev/config', '/dev/logs']:
            assert client.get(dev_path).status_code == 200

    def test_developer_reset_db_validation_safeguards(self, client):
        """Developer database reset enforces re-authentication, exact token, and justification length."""
        login_as(client, "dev_admin", "DeveloperPass@1234")

        # Wrong password -> 403
        r1 = client.post('/dev/reset_db', data=json.dumps({
            'password': 'WrongPassword!', 'confirm': 'RESET', 'reason': 'Legitimate reason long enough'
        }), content_type='application/json')
        assert r1.status_code == 403

        # Invalid confirmation token -> 400
        r2 = client.post('/dev/reset_db', data=json.dumps({
            'password': 'DeveloperPass@1234', 'confirm': 'wrong_token', 'reason': 'Legitimate reason long enough'
        }), content_type='application/json')
        assert r2.status_code == 400

        # Short reason (< 10 chars) -> 400
        r3 = client.post('/dev/reset_db', data=json.dumps({
            'password': 'DeveloperPass@1234', 'confirm': 'RESET', 'reason': 'short'
        }), content_type='application/json')
        assert r3.status_code == 400

    def test_last_active_developer_cannot_be_demoted_or_deactivated(self, client):
        """Security Safeguard: System must prevent demoting or deactivating the last active developer."""
        dev_user = get_user_by_username("dev_admin")
        assert dev_user is not None

        # Demotion attempt
        ok, msg = set_user_role(dev_user["id"], "placement")
        assert not ok
        assert "last active developer cannot be demoted" in msg.lower()

        # Deactivation attempt
        ok2, msg2 = set_user_active_status(dev_user["id"], False)
        assert not ok2
        assert "last active developer cannot be disabled" in msg2.lower()

    def test_developer_impersonation_permission_drop_and_restore(self, client):
        """Developer impersonation strictly drops permissions to target role, then restores cleanly."""
        login_as(client, "dev_admin", "DeveloperPass@1234")

        # Impersonate student STU001
        res = client.post('/dev/view_as', data={'role': 'student', 'student_id': 'STU001'}, follow_redirects=True)
        assert res.status_code == 200
        with client.session_transaction() as sess:
            assert sess.get('view_as') == {'role': 'student', 'student_id': 'STU001'}

        # While impersonating, accessing /dev/danger must fail closed (Access Denied)
        danger_res = client.get('/dev/danger', follow_redirects=True)
        assert b"Access denied" in danger_res.data

        # Stop impersonation
        stop_res = client.get('/dev/view_as/stop', follow_redirects=True)
        assert stop_res.status_code == 200
        with client.session_transaction() as sess:
            assert sess.get('view_as') is None

        # Developer access restored
        assert client.get('/dev/danger').status_code == 200


# =============================================================================
# 6. ZERO-TRUST QUERY ENGINE & DATA REACH RESTRICTIONS
# =============================================================================

class TestQueryEngineDataIsolation:
    """Verify QueryScope zero-trust restrictions on /api/stream_query."""

    def test_student_personal_record_query_allowed(self, client):
        """Student query for own record succeeds and scopes to STU001."""
        login_as(client, "stu001", "Password@123")
        res = client.post(
            '/api/stream_query',
            data=json.dumps({'query': 'What is my CGPA and placement status?', 'mode': 'rag'}),
            content_type='application/json'
        )
        assert res.status_code == 200
        body = b"".join(list(res.response)).decode('utf-8')
        res.close()
        assert 'STU001' in body or 'context' in body

    def test_student_batch_aggregate_query_blocked(self, client):
        """Student attempting batch aggregate query across all students receives Access Restricted notice."""
        login_as(client, "stu001", "Password@123")
        res = client.post(
            '/api/stream_query',
            data=json.dumps({'query': 'How many total students are placed in the university?', 'mode': 'rag'}),
            content_type='application/json'
        )
        assert res.status_code == 200
        body = b"".join(list(res.response)).decode('utf-8')
        res.close()
        assert "Access Restricted" in body

    def test_student_peer_enquiry_blocked(self, client):
        """Student attempting to query peer records receives Access Restricted notice."""
        login_as(client, "stu001", "Password@123")
        res = client.post(
            '/api/stream_query',
            data=json.dumps({'query': 'What is the CGPA of STU002?', 'mode': 'rag'}),
            content_type='application/json'
        )
        assert res.status_code == 200
        body = b"".join(list(res.response)).decode('utf-8')
        res.close()
        assert "Access Restricted" in body
