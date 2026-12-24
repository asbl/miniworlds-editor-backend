from __future__ import annotations

import os
from dataclasses import dataclass

@dataclass
class Settings:
    secret_key: str = ""  # dauerhaft setzen; wird auch zur Verschlüsselung verwendet
    database_url: str = "sqlite:///./data/app.db"
    media_root: str = "./data/media"
    git_root: str = "./data/git"  # server-seitige git-Repos pro Projekt (Versionsverlauf)
    admin_email: str | None = None
    admin_password: str | None = None
    base_url: str = "http://localhost:8000"
    session_hours: int = 12
    student_token_hours: int = 12
    invite_expire_days: int = 30
    default_quota_bytes: int = 10 * 1024 * 1024
    teacher_quota_cap: int = 50 * 1024 * 1024
    cookie_secure: bool = False  # in Produktion hinter HTTPS auf True setzen
    editor_url: str = "https://editor.opencoding.de"
    retention_read_only_months: int = 24
    retention_delete_months: int = 36
    audit_retention_days: int = 30
    history_max_bytes: int = 100 * 1024 * 1024
    lock_timeout_seconds: float = 30.0  # so lange darf eine Anfrage auf eine Sperre warten
    submission_max_versions: int = 10
    submission_max_bytes: int = 100 * 1024 * 1024
    max_request_bytes: int = 64 * 1024 * 1024
    frontend_origins: str = "https://editor.opencoding.de"
    code_readonly_days: int = 365
    api_key_max_days: int = 90  # längste Laufzeit eines Lehrer-API-Schlüssels
    api_key_retention_days: int = 30  # wie lange abgelaufene Schlüssel sichtbar bleiben
    lti_bridge_secret: str = ""  # gemeinsamer Schlüssel mit dem LTI-Dienst (kennt sonst niemand)
    api_key_rate_per_minute: int = 120  # Anfragen je Schlüssel und Minute
    classroom_plugin_token: str = ""  # Bearer-Token des Classroom-Marketplace; leer = Plugin aus
    classroom_plugin_teachers: str = ""  # Classroom-Benutzername=E-Mail, kommagetrennt
    gallery_url: str = "https://gallery.miniworlds.opencoding.de"  # öffentliche Galerie-Subdomain
    gallery_host_aliases: str = "gallerie.miniworlds.opencoding.de"  # weitere Hosts, die die Galerie zeigen (kommagetrennt)
    launch_host: str = "miniworlds.opencoding.de"  # Host, auf dem GET / die Launch-Page zeigt
    docs_url: str = "https://miniworldmaker.de/de/"  # Doku-Link der Launch-Page
    gallery_catalog_url: str = "https://raw.githubusercontent.com/asbl/miniworlds_gallery/main/gallery.json"
    gallery_repo_allowlist: str = "asbl/"  # kommagetrennte Owner-Präfixe, die importiert werden dürfen
    gallery_allow_file_urls: bool = False  # file://-Remotes nur für lokale Tests
    gallery_max_files: int = 2000  # Dateilimit pro importiertem Beispiel
    gallery_max_total_bytes: int = 50 * 1024 * 1024  # Gesamtlimit pro importiertem Beispiel
    gallery_clone_timeout: int = 120  # Sekunden für git-Operationen beim Import
    gallery_imports_per_hour: int = 100  # Importe je Lehrkraft und Stunde (Bulk-Import des Katalogs inklusive)
    gallery_cover_max_bytes: int = 5 * 1024 * 1024  # manuelles Galerie-Cover bzw. Screenshot

    def gallery_hosts(self) -> set[str]:
        """Hosts, auf denen GET / die Galerie zeigt (kanonischer Host + Aliase)."""
        from urllib.parse import urlsplit
        hosts = {urlsplit(self.gallery_url).hostname or ""}
        for alias in self.gallery_host_aliases.split(","):
            alias = alias.strip().lower().split(":")[0]
            if alias:
                hosts.add(alias)
        hosts.discard("")
        return hosts

    def classroom_teachers(self) -> dict[str, str]:
        """Classroom-Benutzername -> E-Mail des Lehrerkontos (nur diese werden angemeldet)."""
        pairs: dict[str, str] = {}
        for item in self.classroom_plugin_teachers.split(","):
            if not item.strip():
                continue
            user, _, email = (part.strip() for part in item.partition("="))
            if not user or "@" not in email or user in pairs:
                raise ValueError("CLASSROOM_PLUGIN_TEACHERS: je Eintrag einmal benutzername=e-mail, kommagetrennt.")
            pairs[user] = email.lower()
        return pairs

    def validate(self) -> None:
        from urllib.parse import urlsplit
        url = urlsplit(self.editor_url)
        if (url.username or url.password or url.query or url.fragment or not url.hostname
                or not (url.scheme == "https" or url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"})):
            raise ValueError("EDITOR_URL muss eine HTTPS-Adresse (lokal auch HTTP) ohne Zugangsdaten sein.")
        if self.classroom_plugin_token and len(self.classroom_plugin_token) < 32:
            raise ValueError("CLASSROOM_PLUGIN_TOKEN muss mindestens 32 Zeichen haben.")
        self.classroom_teachers()
        if self.code_readonly_days < 1:
            raise ValueError("CODE_READONLY_DAYS muss mindestens 1 sein.")
        if self.api_key_max_days < 1:
            raise ValueError("API_KEY_MAX_DAYS muss mindestens 1 sein.")
        if self.api_key_retention_days < 1:
            raise ValueError("API_KEY_RETENTION_DAYS muss mindestens 1 sein.")
        if self.api_key_rate_per_minute < 1:
            raise ValueError("API_KEY_RATE_PER_MINUTE muss mindestens 1 sein.")
        for name in ("gallery_max_files", "gallery_max_total_bytes", "gallery_clone_timeout", "gallery_imports_per_hour", "gallery_cover_max_bytes"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name.upper()} muss größer als null sein.")
        if self.gallery_max_total_bytes < 1024 * 1024:
            raise ValueError("GALLERY_MAX_TOTAL_BYTES muss mindestens 1 MiB betragen.")
        from urllib.parse import urlsplit as _us
        for name in ("gallery_url", "docs_url", "gallery_catalog_url"):
            u = _us(getattr(self, name))
            if not u.scheme or not u.hostname or u.scheme not in ("https", "http"):
                raise ValueError(f"{name.upper()} muss eine vollständige URL sein.")
        if not self.secret_key.strip():
            raise ValueError("SECRET_KEY fehlt. Einen dauerhaften Schlüssel konfigurieren und mit den Sicherungen aufbewahren.")
        for name in ("audit_retention_days", "history_max_bytes", "submission_max_versions", "submission_max_bytes", "max_request_bytes"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} muss größer als null sein.")
        if self.lock_timeout_seconds <= 0:
            raise ValueError("LOCK_TIMEOUT_SECONDS muss größer als null sein.")
        if self.history_max_bytes < 64 * 1024:
            raise ValueError("HISTORY_MAX_BYTES muss mindestens 65536 Bytes betragen (Git-Verwaltungsdaten).")


def load_settings() -> Settings:
    secret = os.environ.get("SECRET_KEY")
    settings = Settings(
        secret_key=secret or "",
        database_url=os.environ.get("DATABASE_URL", "sqlite:///./data/app.db"),
        media_root=os.environ.get("MEDIA_ROOT", "./data/media"),
        git_root=os.environ.get("MINIWORLDS_GIT_ROOT", "./data/git"),
        admin_email=os.environ.get("ADMIN_EMAIL") or None,
        admin_password=os.environ.get("ADMIN_PASSWORD") or None,
        base_url=os.environ.get("BASE_URL", "http://localhost:8000"),
        session_hours=int(os.environ.get("SESSION_HOURS", "12")),
        student_token_hours=int(os.environ.get("STUDENT_TOKEN_HOURS", "12")),
        invite_expire_days=int(os.environ.get("INVITE_EXPIRE_DAYS", "30")),
        default_quota_bytes=int(os.environ.get("DEFAULT_QUOTA_BYTES", str(10 * 1024 * 1024))),
        teacher_quota_cap=int(os.environ.get("TEACHER_QUOTA_CAP", str(50 * 1024 * 1024))),
        cookie_secure=os.environ.get("COOKIE_SECURE", "0") == "1",
        editor_url=os.environ.get("EDITOR_URL", "https://editor.opencoding.de"),
        retention_read_only_months=int(os.environ.get("RETENTION_READ_ONLY_MONTHS", "24")),
        retention_delete_months=int(os.environ.get("RETENTION_DELETE_MONTHS", "36")),
        audit_retention_days=int(os.environ.get("AUDIT_RETENTION_DAYS", "30")),
        history_max_bytes=int(os.environ.get("HISTORY_MAX_BYTES", str(100 * 1024 * 1024))),
        lock_timeout_seconds=float(os.environ.get("LOCK_TIMEOUT_SECONDS", "30")),
        submission_max_versions=int(os.environ.get("SUBMISSION_MAX_VERSIONS", "10")),
        submission_max_bytes=int(os.environ.get("SUBMISSION_MAX_BYTES", str(100 * 1024 * 1024))),
        max_request_bytes=int(os.environ.get("MAX_REQUEST_BYTES", str(64 * 1024 * 1024))),
        frontend_origins=os.environ.get("FRONTEND_ORIGINS", "https://editor.opencoding.de"),
        code_readonly_days=int(os.environ.get("CODE_READONLY_DAYS", "365")),
        api_key_max_days=int(os.environ.get("API_KEY_MAX_DAYS", "90")),
        api_key_retention_days=int(os.environ.get("API_KEY_RETENTION_DAYS", "30")),
        api_key_rate_per_minute=int(os.environ.get("API_KEY_RATE_PER_MINUTE", "120")),
        classroom_plugin_token=os.environ.get("CLASSROOM_PLUGIN_TOKEN", "").strip(),
        classroom_plugin_teachers=os.environ.get("CLASSROOM_PLUGIN_TEACHERS", ""),
        gallery_url=os.environ.get("GALLERY_URL", "https://gallery.miniworlds.opencoding.de"),
        gallery_host_aliases=os.environ.get("GALLERY_HOST_ALIASES", "gallerie.miniworlds.opencoding.de"),
        launch_host=os.environ.get("LAUNCH_HOST", "miniworlds.opencoding.de"),
        docs_url=os.environ.get("DOCS_URL", Settings.docs_url),
        gallery_catalog_url=os.environ.get("GALLERY_CATALOG_URL", "https://raw.githubusercontent.com/asbl/miniworlds_gallery/main/gallery.json"),
        gallery_repo_allowlist=os.environ.get("GALLERY_REPO_ALLOWLIST", "asbl/"),
        gallery_allow_file_urls=os.environ.get("GALLERY_ALLOW_FILE_URLS", "0") == "1",
        gallery_max_files=int(os.environ.get("GALLERY_MAX_FILES", "2000")),
        gallery_max_total_bytes=int(os.environ.get("GALLERY_MAX_TOTAL_BYTES", str(50 * 1024 * 1024))),
        gallery_clone_timeout=int(os.environ.get("GALLERY_CLONE_TIMEOUT", "120")),
        gallery_imports_per_hour=int(os.environ.get("GALLERY_IMPORTS_PER_HOUR", "100")),
        gallery_cover_max_bytes=int(os.environ.get("GALLERY_COVER_MAX_BYTES", str(5 * 1024 * 1024))),
        lti_bridge_secret=os.environ.get("LTI_BRIDGE_SECRET", ""),
    )
    settings.validate()
    return settings
