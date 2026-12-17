"""Navigation registry for Campus Answers, one list per role."""

from __future__ import annotations

from src.auth import has_permission


NAV_ITEMS: dict[str, list[dict]] = {
    "student": [
        {
            "key": "home",
            "label": "Home",
            "short_label": "Home",
            "icon": "home",
            "endpoint": "index",
            "permission": "query.public",
            "primary": True,
            "mobile_order": 1,
        },
        {
            "key": "profile",
            "label": "My profile",
            "short_label": "Profile",
            "icon": "user",
            "endpoint": "profile_page",
            "permission": "query.own_record",
            "primary": True,
            "mobile_order": 5,
        },
        {
            "key": "drives",
            "label": "Drives",
            "short_label": "Drives",
            "icon": "briefcase",
            "endpoint": "drives_page",
            "permission": "query.own_record",
            "primary": True,
            "mobile_order": 2,
        },
        {
            "key": "documents",
            "label": "Circulars",
            "short_label": "Circulars",
            "icon": "file-text",
            "endpoint": "documents_page",
            "permission": "query.public",
            "primary": True,
            "mobile_order": 3,
        },
        {
            "key": "tickets",
            "label": "Tickets",
            "short_label": "Tickets",
            "icon": "message-square",
            "endpoint": "tickets_list",
            "permission": "tickets.view_own",
            "primary": True,
            "mobile_order": 4,
            "badge": "tickets",
        },
    ],
    "placement": [
        {
            "key": "home",
            "label": "Home",
            "short_label": "Home",
            "icon": "home",
            "endpoint": "index",
            "permission": "query.public",
            "primary": True,
            "mobile_order": 1,
        },
        {
            "key": "students",
            "label": "Students",
            "short_label": "Students",
            "icon": "users",
            "endpoint": "admin_students_page",
            "permission": "students.manage",
            "primary": True,
            "mobile_order": 2,
        },
        {
            "key": "matcher",
            "label": "Matcher",
            "short_label": "Matcher",
            "icon": "sliders",
            "endpoint": "matcher_page",
            "permission": "students.manage",
            "primary": True,
            "mobile_order": 3,
        },
        {
            "key": "documents",
            "label": "Circulars and files",
            "short_label": "Circulars",
            "icon": "file-text",
            "endpoint": "documents_page",
            "permission": "docs.upload",
            "primary": False,
        },
        {
            "key": "accounts",
            "label": "Accounts",
            "short_label": "Accounts",
            "icon": "user",
            "endpoint": "admin_users_page",
            "permission": "users.import_students",
            "primary": False,
        },
        {
            "key": "tickets",
            "label": "Tickets",
            "short_label": "Tickets",
            "icon": "message-square",
            "endpoint": "tickets_list",
            "permission": "tickets.view_own",
            "primary": True,
            "mobile_order": 4,
            "badge": "tickets",
        },
        {
            "key": "recycle_bin",
            "label": "Recycle bin",
            "short_label": "Recycle",
            "icon": "trash",
            "endpoint": "recycle_bin_page",
            "permission": "students.manage",
            "primary": False,
        },
        {
            "key": "audit_logs",
            "label": "Activity log",
            "short_label": "Activity",
            "icon": "activity",
            "endpoint": "audit_logs_page",
            "permission": "audit.view_own_portal",
            "primary": False,
        },
        {
            "key": "api_docs",
            "label": "API docs",
            "short_label": "API docs",
            "icon": "code",
            "endpoint": "api_docs",
            "permission": "query.all",
            "primary": False,
            "sidebar": False,
        },
    ],
    "developer": [
        {
            "key": "dev_dashboard",
            "label": "Dashboard",
            "short_label": "Dashboard",
            "icon": "home",
            "endpoint": "dev_dashboard",
            "permission": "system.config",
            "primary": True,
            "mobile_order": 1,
        },
        {
            "key": "dev_debug",
            "label": "Debug",
            "short_label": "Debug",
            "icon": "terminal",
            "endpoint": "dev_debug_page",
            "permission": "system.logs",
            "primary": True,
            "mobile_order": 2,
        },
        {
            "key": "dev_eval",
            "label": "Eval",
            "short_label": "Eval",
            "icon": "bar-chart",
            "endpoint": "dev_eval_page",
            "permission": "system.config",
            "primary": True,
            "mobile_order": 3,
        },
        {
            "key": "dev_index",
            "label": "Index",
            "short_label": "Index",
            "icon": "layers",
            "endpoint": "dev_index_page",
            "permission": "db.reindex",
            "primary": False,
        },
        {
            "key": "dev_logs",
            "label": "Logs",
            "short_label": "Logs",
            "icon": "activity",
            "endpoint": "dev_logs_page",
            "permission": "system.logs",
            "primary": False,
        },
        {
            "key": "dev_users",
            "label": "Users",
            "short_label": "Users",
            "icon": "users",
            "endpoint": "dev_users_page",
            "permission": "users.set_role",
            "primary": False,
        },
        {
            "key": "dev_config",
            "label": "Config",
            "short_label": "Config",
            "icon": "settings",
            "endpoint": "dev_config_page",
            "permission": "system.config",
            "primary": False,
        },
        {
            "key": "dev_backups",
            "label": "Backups",
            "short_label": "Backups",
            "icon": "hard-drive",
            "endpoint": "dev_backups_page",
            "permission": "db.backup",
            "primary": False,
        },
        {
            "key": "tickets",
            "label": "Tickets",
            "short_label": "Tickets",
            "icon": "message-square",
            "endpoint": "tickets_list",
            "permission": "tickets.view_own",
            "primary": True,
            "mobile_order": 4,
            "badge": "tickets",
        },
        {
            "key": "dev_danger",
            "label": "Danger zone",
            "short_label": "Danger",
            "icon": "alert-octagon",
            "endpoint": "dev_danger_page",
            "permission": "db.reset",
            "primary": False,
            "danger": True,
        },
        {
            "key": "api_docs",
            "label": "API docs",
            "short_label": "API docs",
            "icon": "code",
            "endpoint": "api_docs",
            "permission": "system.config",
            "primary": False,
            "sidebar": False,
        },
        {
            "key": "system_info",
            "label": "System info",
            "short_label": "System",
            "icon": "cpu",
            "endpoint": "system_info_page",
            "permission": "system.config",
            "primary": False,
            "sidebar": False,
        },
    ],
}

HELP_CARDS: dict[str, dict] = {
    "student": {
        "title": "Something wrong in your record?",
        "line": "Tell the placement office. They fix it and reply here.",
        "button": "Report a mistake",
        "endpoint": "profile_page",
        "anchor": "#report-mistake",
    },
    "placement": {
        "title": "Add this year's students",
        "line": "Import a CSV from the college office.",
        "button": "Import students",
        "endpoint": "admin_users_page",
        "anchor": "#import-students",
    },
    "developer": {
        "title": "See what a user sees",
        "line": "Open the app as the demo student or officer.",
        "button": "View as…",
        "menu": True,
    },
}


def get_nav_for_user(user, effective_role: str | None = None) -> dict:
    """Return sidebar, bottom-nav, more-sheet, and help-card items permitted for user."""
    if not user or not getattr(user, "is_authenticated", False):
        return {"sidebar": [], "bottom": [], "more": [], "help": None}

    role = effective_role or getattr(user, "role", "student")
    items = [
        item for item in NAV_ITEMS.get(role, [])
        if has_permission(user, item["permission"])
    ]
    sidebar = [item for item in items if item.get("sidebar", True)]
    primary = sorted(
        [item for item in items if item.get("primary")],
        key=lambda item: item.get("mobile_order", 99),
    )
    more = [item for item in items if not item.get("primary")]
    help_card = HELP_CARDS.get(role) if role == getattr(user, "role", role) else HELP_CARDS.get(role)
    return {
        "sidebar": sidebar,
        "bottom": primary[:5],
        "more": more,
        "help": help_card,
    }
