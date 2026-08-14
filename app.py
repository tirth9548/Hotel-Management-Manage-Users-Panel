import hashlib
import json
import os
import sqlite3
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.dont_write_bytecode = True

from flask import Flask, abort, jsonify, request, send_from_directory, session

app = Flask(__name__, static_folder=str(Path(__file__).resolve().parent), static_url_path="")
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "hotel-grand-plaza-secret-key-2026")
app.config["JSON_SORT_KEYS"] = False

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
USERS_FILE = DATA_DIR / "users.json"
AUDIT_FILE = DATA_DIR / "audit_log.json"
SETTINGS_FILE = DATA_DIR / "settings.json"

MEMORY_STORE: Dict[str, Any] = {}

DEFAULT_USERS = [
    {
        "id": "admin-tirth-001",
        "username": "Tirth",
        "password": "Tirth2007",
        "password_hash": None,
        "role": "primary",
        "email": "tirth@hotelgrandplaza.com",
        "status": "active",
        "created_at": "2026-01-01T00:00:00",
        "last_login": None,
        "login_count": 0,
        "notes": "Master administrator account",
    },
    {
        "id": "admin-sara-002",
        "username": "Sara",
        "password": "Sara2024",
        "password_hash": None,
        "role": "normal",
        "email": "sara@hotelgrandplaza.com",
        "status": "active",
        "created_at": "2026-01-05T10:15:00",
        "last_login": None,
        "login_count": 0,
        "notes": "Operations administrator",
    },
]

DEFAULT_SETTINGS = {
    "site_name": "Hotel Grand Plaza Admin Portal",
    "allow_registration": True,
    "require_email_verification": False,
    "default_role": "normal",
    "maintenance_mode": False,
    "max_users": 100,
    "session_timeout_minutes": 60,
    "audit_enabled": True,
}


def now_string() -> str:
    return datetime.utcnow().isoformat(timespec="seconds")


def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def verify_password(password: str, stored_hash: str) -> bool:
    if not stored_hash:
        return False
    return hashlib.sha256(password.encode("utf-8")).hexdigest() == stored_hash


def load_json(path: Path, default: Any) -> Any:
    key = str(path)
    if key in MEMORY_STORE:
        return MEMORY_STORE[key]
    return default


def save_json(path: Path, payload: Any) -> None:
    MEMORY_STORE[str(path)] = payload


def ensure_seed_data() -> None:
    if str(USERS_FILE) not in MEMORY_STORE:
        seed_users = []
        for user in DEFAULT_USERS:
            normalized = dict(user)
            normalized["password_hash"] = hash_password(normalized["password"])
            normalized.pop("password", None)
            seed_users.append(normalized)
        save_json(USERS_FILE, seed_users)

    if str(AUDIT_FILE) not in MEMORY_STORE:
        save_json(AUDIT_FILE, [])

    if str(SETTINGS_FILE) not in MEMORY_STORE:
        save_json(SETTINGS_FILE, DEFAULT_SETTINGS)


ensure_seed_data()


def load_users() -> List[Dict[str, Any]]:
    data = load_json(USERS_FILE, [])
    if not isinstance(data, list):
        return []
    return data


def save_users(users: List[Dict[str, Any]]) -> None:
    save_json(USERS_FILE, users)


def load_audit_log() -> List[Dict[str, Any]]:
    data = load_json(AUDIT_FILE, [])
    if not isinstance(data, list):
        return []
    return data


def save_audit_log(entries: List[Dict[str, Any]]) -> None:
    save_json(AUDIT_FILE, entries)


def load_settings() -> Dict[str, Any]:
    data = load_json(SETTINGS_FILE, DEFAULT_SETTINGS)
    if not isinstance(data, dict):
        return dict(DEFAULT_SETTINGS)
    merged = dict(DEFAULT_SETTINGS)
    merged.update(data)
    return merged


def save_settings(settings: Dict[str, Any]) -> None:
    save_json(SETTINGS_FILE, settings)


def audit_log(event: str, details: Optional[Dict[str, Any]] = None, username: Optional[str] = None) -> None:
    settings = load_settings()
    if not settings.get("audit_enabled", True):
        return

    entry = {
        "id": str(uuid.uuid4()),
        "timestamp": now_string(),
        "event": event,
        "username": username,
        "details": details or {},
    }
    entries = load_audit_log()
    entries.append(entry)
    save_audit_log(entries[-500:])


def sanitize_user(user: Dict[str, Any], include_sensitive: bool = False) -> Dict[str, Any]:
    safe_user = {
        "id": user.get("id"),
        "username": user.get("username"),
        "role": user.get("role", "normal"),
        "email": user.get("email"),
        "status": user.get("status", "active"),
        "created_at": user.get("created_at"),
        "last_login": user.get("last_login"),
        "login_count": user.get("login_count", 0),
        "notes": user.get("notes", ""),
    }
    if include_sensitive:
        safe_user["password_hash"] = user.get("password_hash")
    return safe_user


def normalize_username(username: str) -> str:
    return username.strip().lower()


def require_auth() -> Tuple[Optional[Dict[str, Any]], Optional[Tuple[Dict[str, Any], int]]]:
    user_id = session.get("user_id")
    if not user_id:
        return None, ({"error": "Authentication required"}, 401)

    users = load_users()
    user = next((u for u in users if u.get("id") == user_id), None)
    if not user:
        session.pop("user_id", None)
        return None, ({"error": "Session expired"}, 401)

    if user.get("status") != "active":
        return None, ({"error": "Account is not active"}, 403)

    return user, None


def get_user_by_username(username: str) -> Optional[Dict[str, Any]]:
    users = load_users()
    return next((u for u in users if normalize_username(u.get("username", "")) == normalize_username(username)), None)


def validate_password_strength(password: str) -> Tuple[bool, Optional[str]]:
    if len(password) < 6:
        return False, "Password must be at least 6 characters long"
    if password.isalpha():
        return False, "Password must include at least one number or symbol"
    return True, None


def build_dashboard_summary(users: List[Dict[str, Any]]) -> Dict[str, Any]:
    primary_count = sum(1 for u in users if u.get("role") == "primary")
    normal_count = sum(1 for u in users if u.get("role") == "normal")
    inactive_count = sum(1 for u in users if u.get("status") != "active")
    recent_logins = sum(1 for u in users if (u.get("login_count", 0) or 0) > 0)
    return {
        "total_users": len(users),
        "primary_admins": primary_count,
        "normal_admins": normal_count,
        "inactive_users": inactive_count,
        "users_with_activity": recent_logins,
        "generated_at": now_string(),
    }


def generate_report_data() -> Dict[str, Any]:
    users = load_users()
    settings = load_settings()
    log_entries = load_audit_log()
    return {
        "site_name": settings.get("site_name", "Hotel Grand Plaza Admin Portal"),
        "summary": build_dashboard_summary(users),
        "recent_activity": log_entries[-10:],
        "users": [sanitize_user(u) for u in users],
    }


@app.before_request
def enforce_maintenance_mode():
    settings = load_settings()
    if settings.get("maintenance_mode") and request.path not in ["/health", "/api/health", "/api/auth/login", "/"]:
        if request.path.startswith("/static"):
            return
        return jsonify({"error": "Maintenance mode is enabled. Please try again later."}), 503


@app.route("/", methods=["GET"])
def index_page():
    return send_from_directory(str(BASE_DIR), "index.html")


@app.route("/<path:filename>", methods=["GET"])
def serve_asset(filename: str):
    if filename.startswith("api/") or filename.startswith("health") or filename.startswith("."):
        abort(404)
    safe_path = (BASE_DIR / filename).resolve()
    if BASE_DIR not in safe_path.parents and safe_path != BASE_DIR:
        abort(403)
    return send_from_directory(str(BASE_DIR), filename)


@app.route("/health", methods=["GET"])
def health_endpoint():
    return jsonify({"status": "ok", "service": "hotel-grand-plaza-backend", "timestamp": now_string()})


@app.route("/api/health", methods=["GET"])
def api_health():
    settings = load_settings()
    return jsonify({
        "status": "ok",
        "message": "Backend is running",
        "maintenance_mode": settings.get("maintenance_mode", False),
        "timestamp": now_string(),
    })


@app.route("/api/settings", methods=["GET"])
def get_settings():
    return jsonify(load_settings())


@app.route("/api/settings", methods=["PUT"])
def update_settings():
    user, auth_error = require_auth()
    if auth_error:
        return auth_error
    if user.get("role") != "primary":
        return jsonify({"error": "Only primary admins can change settings"}), 403

    payload = request.get_json(silent=True) or {}
    settings = load_settings()
    allowed_fields = [
        "site_name",
        "allow_registration",
        "require_email_verification",
        "default_role",
        "maintenance_mode",
        "max_users",
        "session_timeout_minutes",
        "audit_enabled",
    ]
    for field in allowed_fields:
        if field in payload:
            settings[field] = payload[field]
    save_settings(settings)
    audit_log("settings_updated", {"changed_by": user.get("username")}, user.get("username"))
    return jsonify({"success": True, "settings": settings})


@app.route("/api/auth/login", methods=["POST"])
def login_user():
    payload = request.get_json(silent=True) or {}
    username = (payload.get("username") or "").strip()
    password = (payload.get("password") or "").strip()

    if not username or not password:
        return jsonify({"error": "Username and password are required"}), 400

    users = load_users()
    user = next((u for u in users if normalize_username(u.get("username", "")) == normalize_username(username)), None)
    if not user:
        audit_log("login_failed", {"reason": "user_not_found", "attempted_user": username}, username)
        return jsonify({"error": "Invalid username or password"}), 401

    stored_hash = user.get("password_hash")
    if not stored_hash:
        if user.get("password") == password:
            user["password_hash"] = hash_password(password)
            user.pop("password", None)
            save_users(users)
            stored_hash = user.get("password_hash")
        else:
            audit_log("login_failed", {"reason": "invalid_password", "attempted_user": username}, username)
            return jsonify({"error": "Invalid username or password"}), 401

    if not verify_password(password, stored_hash):
        audit_log("login_failed", {"reason": "invalid_password", "attempted_user": username}, username)
        return jsonify({"error": "Invalid username or password"}), 401

    if user.get("status") != "active":
        return jsonify({"error": "Account is disabled"}), 403

    session["user_id"] = user.get("id")
    user["last_login"] = now_string()
    user["login_count"] = (user.get("login_count", 0) or 0) + 1
    save_users(users)
    audit_log("login_success", {"user_id": user.get("id")}, user.get("username"))

    return jsonify({
        "success": True,
        "message": "Login successful",
        "user": sanitize_user(user),
    })


@app.route("/api/auth/logout", methods=["POST"])
def logout_user():
    user, auth_error = require_auth()
    if auth_error:
        return auth_error
    session.clear()
    audit_log("logout", {"user_id": user.get("id")}, user.get("username"))
    return jsonify({"success": True, "message": "Logged out successfully"})


@app.route("/api/auth/me", methods=["GET"])
def get_current_user():
    user, auth_error = require_auth()
    if auth_error:
        return auth_error
    return jsonify({"user": sanitize_user(user)})


@app.route("/api/admin/users", methods=["GET"])
def list_users():
    user, auth_error = require_auth()
    if auth_error:
        return auth_error
    if user.get("role") not in {"primary", "normal"}:
        return jsonify({"error": "Access denied"}), 403

    users = load_users()
    return jsonify({
        "users": [sanitize_user(u) for u in users],
        "summary": build_dashboard_summary(users),
    })


@app.route("/api/admin/users", methods=["POST"])
def create_user():
    user, auth_error = require_auth()
    if auth_error:
        return auth_error
    if user.get("role") != "primary":
        return jsonify({"error": "Only primary admins can create users"}), 403

    payload = request.get_json(silent=True) or {}
    username = (payload.get("username") or "").strip()
    password = (payload.get("password") or "").strip()
    role = (payload.get("role") or "normal").strip().lower()
    email = (payload.get("email") or "").strip()
    status = (payload.get("status") or "active").strip().lower()
    notes = (payload.get("notes") or "").strip()

    settings = load_settings()
    if not settings.get("allow_registration", True):
        return jsonify({"error": "Registration is currently disabled"}), 403

    if not username or not password:
        return jsonify({"error": "Username and password are required"}), 400
    if role not in {"primary", "normal"}:
        return jsonify({"error": "Role must be either primary or normal"}), 400
    if status not in {"active", "disabled", "pending"}:
        return jsonify({"error": "Invalid status"}), 400
    if get_user_by_username(username):
        return jsonify({"error": "Username already exists"}), 409

    valid, message = validate_password_strength(password)
    if not valid:
        return jsonify({"error": message}), 400

    users = load_users()
    if len(users) >= settings.get("max_users", 100):
        return jsonify({"error": "Maximum user limit reached"}), 400

    new_user = {
        "id": f"user-{uuid.uuid4().hex[:8]}",
        "username": username,
        "password_hash": hash_password(password),
        "role": role,
        "email": email,
        "status": status,
        "created_at": now_string(),
        "last_login": None,
        "login_count": 0,
        "notes": notes,
    }
    users.append(new_user)
    save_users(users)
    audit_log("user_created", {"created_user": username, "role": role}, user.get("username"))
    return jsonify({"success": True, "user": sanitize_user(new_user)})


@app.route("/api/admin/users/<username>", methods=["GET"])
def get_single_user(username: str):
    user, auth_error = require_auth()
    if auth_error:
        return auth_error
    target_user = get_user_by_username(username)
    if not target_user:
        return jsonify({"error": "User not found"}), 404
    if user.get("role") != "primary" and user.get("username") != target_user.get("username"):
        return jsonify({"error": "Access denied"}), 403
    return jsonify({"user": sanitize_user(target_user, include_sensitive=False)})


@app.route("/api/admin/users/<username>", methods=["PUT"])
def update_user(username: str):
    user, auth_error = require_auth()
    if auth_error:
        return auth_error
    target_user = get_user_by_username(username)
    if not target_user:
        return jsonify({"error": "User not found"}), 404
    if user.get("role") != "primary" and user.get("username") != target_user.get("username"):
        return jsonify({"error": "Access denied"}), 403

    payload = request.get_json(silent=True) or {}
    users = load_users()
    for item in users:
        if normalize_username(item.get("username", "")) == normalize_username(username):
            if "role" in payload and user.get("role") == "primary":
                role = (payload.get("role") or "normal").strip().lower()
                if role not in {"primary", "normal"}:
                    return jsonify({"error": "Invalid role"}), 400
                item["role"] = role
            if "email" in payload:
                item["email"] = (payload.get("email") or "").strip()
            if "status" in payload and user.get("role") == "primary":
                status = (payload.get("status") or "active").strip().lower()
                if status not in {"active", "disabled", "pending"}:
                    return jsonify({"error": "Invalid status"}), 400
                item["status"] = status
            if "notes" in payload:
                item["notes"] = (payload.get("notes") or "").strip()
            break

    save_users(users)
    audit_log("user_updated", {"target_user": username}, user.get("username"))
    return jsonify({"success": True, "message": "User updated successfully"})


@app.route("/api/admin/users/<username>/reset-password", methods=["POST"])
def reset_password(username: str):
    user, auth_error = require_auth()
    if auth_error:
        return auth_error
    if user.get("role") != "primary":
        return jsonify({"error": "Only primary admins can reset passwords"}), 403

    payload = request.get_json(silent=True) or {}
    new_password = (payload.get("password") or "").strip()
    if not new_password:
        return jsonify({"error": "Password is required"}), 400

    valid, message = validate_password_strength(new_password)
    if not valid:
        return jsonify({"error": message}), 400

    users = load_users()
    target_user = next((u for u in users if normalize_username(u.get("username", "")) == normalize_username(username)), None)
    if not target_user:
        return jsonify({"error": "User not found"}), 404

    target_user["password_hash"] = hash_password(new_password)
    save_users(users)
    audit_log("password_reset", {"target_user": username}, user.get("username"))
    return jsonify({"success": True, "message": "Password reset successfully"})


@app.route("/api/admin/users/<username>", methods=["DELETE"])
def delete_user(username: str):
    user, auth_error = require_auth()
    if auth_error:
        return auth_error
    if user.get("role") != "primary":
        return jsonify({"error": "Only primary admins can delete users"}), 403

    users = load_users()
    target_user = next((u for u in users if normalize_username(u.get("username", "")) == normalize_username(username)), None)
    if not target_user:
        return jsonify({"error": "User not found"}), 404
    if target_user.get("role") == "primary" and target_user.get("username") == "Tirth":
        return jsonify({"error": "The master administrator cannot be deleted"}), 403

    users = [u for u in users if normalize_username(u.get("username", "")) != normalize_username(username)]
    save_users(users)
    audit_log("user_deleted", {"target_user": username}, user.get("username"))
    return jsonify({"success": True, "message": "User deleted successfully"})


@app.route("/api/admin/summary", methods=["GET"])
def admin_summary():
    user, auth_error = require_auth()
    if auth_error:
        return auth_error
    users = load_users()
    return jsonify({
        "authenticated_user": sanitize_user(user),
        "summary": build_dashboard_summary(users),
        "report": generate_report_data(),
    })


@app.route("/api/admin/metrics", methods=["GET"])
def admin_metrics():
    user, auth_error = require_auth()
    if auth_error:
        return auth_error
    users = load_users()
    settings = load_settings()
    return jsonify({
        "active_sessions": 1 if session.get("user_id") else 0,
        "total_users": len(users),
        "max_users": settings.get("max_users", 100),
        "maintenance_mode": settings.get("maintenance_mode", False),
        "generated_at": now_string(),
        "roles": {
            "primary": sum(1 for u in users if u.get("role") == "primary"),
            "normal": sum(1 for u in users if u.get("role") == "normal"),
        },
    })


@app.route("/api/admin/audit", methods=["GET"])
def audit_history():
    user, auth_error = require_auth()
    if auth_error:
        return auth_error
    if user.get("role") != "primary":
        return jsonify({"error": "Access denied"}), 403
    entries = load_audit_log()
    return jsonify({"entries": entries[-100:]})


@app.route("/api/admin/export", methods=["GET"])
def export_users():
    user, auth_error = require_auth()
    if auth_error:
        return auth_error
    if user.get("role") != "primary":
        return jsonify({"error": "Access denied"}), 403
    export_payload = {
        "generated_at": now_string(),
        "users": [sanitize_user(u) for u in load_users()],
        "settings": load_settings(),
    }
    return jsonify(export_payload)


@app.route("/api/admin/import", methods=["POST"])
def import_users():
    user, auth_error = require_auth()
    if auth_error:
        return auth_error
    if user.get("role") != "primary":
        return jsonify({"error": "Access denied"}), 403

    payload = request.get_json(silent=True) or {}
    imported_users = payload.get("users") or []
    if not isinstance(imported_users, list):
        return jsonify({"error": "Expected a list of users"}), 400

    transformed = []
    for item in imported_users:
        if not isinstance(item, dict):
            continue
        username = (item.get("username") or "").strip()
        if not username:
            continue
        transformed.append({
            "id": item.get("id") or f"user-{uuid.uuid4().hex[:8]}",
            "username": username,
            "password_hash": item.get("password_hash") or hash_password(item.get("password") or "changeme"),
            "role": (item.get("role") or "normal").strip().lower(),
            "email": (item.get("email") or "").strip(),
            "status": (item.get("status") or "active").strip().lower(),
            "created_at": item.get("created_at") or now_string(),
            "last_login": item.get("last_login"),
            "login_count": item.get("login_count", 0),
            "notes": item.get("notes", ""),
        })

    save_users(transformed)
    audit_log("data_imported", {"count": len(transformed)}, user.get("username"))
    return jsonify({"success": True, "imported": len(transformed)})


@app.route("/api/admin/seed", methods=["POST"])
def seed_defaults():
    user, auth_error = require_auth()
    if auth_error:
        return auth_error
    if user.get("role") != "primary":
        return jsonify({"error": "Only primary admins can seed defaults"}), 403

    seed_users = []
    for item in DEFAULT_USERS:
        normalized = dict(item)
        normalized["password_hash"] = hash_password(normalized["password"])
        normalized.pop("password", None)
        seed_users.append(normalized)
    save_users(seed_users)
    audit_log("seed_defaults", {"user_count": len(seed_users)}, user.get("username"))
    return jsonify({"success": True, "message": "Default admin users restored"})


@app.route("/api/admin/health-check", methods=["GET"])
def admin_health_check():
    user, auth_error = require_auth()
    if auth_error:
        return auth_error
    return jsonify({
        "status": "ok",
        "authenticated_user": user.get("username"),
        "timestamp": now_string(),
    })


@app.route("/api/admin/ping", methods=["GET"])
def admin_ping():
    return jsonify({"message": "pong", "service": "hotel-grand-plaza-admin"})


@app.route("/api/admin/notifications", methods=["GET"])
def admin_notifications():
    user, auth_error = require_auth()
    if auth_error:
        return auth_error
    notifications = [
        {
            "id": "notice-001",
            "message": "Welcome back to the hotel administration panel.",
            "severity": "info",
            "created_at": now_string(),
        },
        {
            "id": "notice-002",
            "message": "Review user access regularly to keep the system secure.",
            "severity": "warning",
            "created_at": now_string(),
        },
    ]
    return jsonify({"notifications": notifications})


@app.route("/api/admin/activity", methods=["GET"])
def admin_activity():
    user, auth_error = require_auth()
    if auth_error:
        return auth_error
    entries = load_audit_log()
    return jsonify({"activity": entries[-20:]})


@app.route("/api/admin/roles", methods=["GET"])
def list_roles():
    user, auth_error = require_auth()
    if auth_error:
        return auth_error
    return jsonify({
        "roles": [
            {"name": "primary", "description": "Full administrative access"},
            {"name": "normal", "description": "Limited administrative access"},
        ]
    })


@app.route("/api/admin/bootstrap", methods=["POST"])
def bootstrap_data():
    user, auth_error = require_auth()
    if auth_error:
        return auth_error
    if user.get("role") != "primary":
        return jsonify({"error": "Access denied"}), 403

    default_settings = {
        "site_name": "Hotel Grand Plaza Admin Portal",
        "allow_registration": True,
        "require_email_verification": False,
        "default_role": "normal",
        "maintenance_mode": False,
        "max_users": 100,
        "session_timeout_minutes": 60,
        "audit_enabled": True,
    }
    save_settings(default_settings)
    audit_log("bootstrap", {"status": "completed"}, user.get("username"))
    return jsonify({"success": True, "message": "Bootstrap config restored"})


@app.route("/api/admin/version", methods=["GET"])
def version_info():
    return jsonify({
        "version": "1.0.0",
        "service": "hotel-grand-plaza-backend",
        "framework": "Flask",
        "python": sys.version.split()[0],
    })


@app.route("/api/public/intro", methods=["GET"])
def public_intro():
    return jsonify({
        "title": "Hotel Grand Plaza Management Suite",
        "message": "A secure admin panel backend for user and access management.",
        "features": [
            "Authentication",
            "Role-based access",
            "Audit logging",
            "Configuration management",
            "User import and export",
        ],
    })


@app.route("/api/diagnostics", methods=["GET"])
def diagnostics():
    users = load_users()
    settings = load_settings()
    returns = {
        "user_count": len(users),
        "settings_present": bool(settings),
        "data_directory": str(DATA_DIR),
        "files": {
            "users": USERS_FILE.exists(),
            "audit": AUDIT_FILE.exists(),
            "settings": SETTINGS_FILE.exists(),
        },
    }
    return jsonify(returns)


@app.errorhandler(404)
def not_found(error):
    return jsonify({"error": "Route not found"}), 404


@app.errorhandler(500)
def server_error(error):
    return jsonify({"error": "Internal server error"}), 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=True)
