"""Domain logic: reads metadata straight from the database and performs every
mutation through the official ``xui-factor`` binary so the engine's own rules
(baselines, conflicts, audit trail) are always respected."""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote

from . import settings
from .i18n import tr

PPM = 1_000_000
MAX_FACTOR_PPM = 10_000 * PPM
FACTOR_RE = re.compile(r"^\d{1,5}(\.\d{1,6})?$")
LIVE_STATES = ("active", "paused")
PAGE_SIZES = (10, 25, 50, 100, 200)
FACTOR_TABLES = (
    "xui_factor_events",
    "xui_factor_rule_clients",
    "xui_factor_scopes",
    "xui_factor_rules",
    "xui_factor_excludes",
    "xui_factor_overrides",
    "xui_factor_meta",
)

UNIT_TEMPLATE = """[Unit]
Description=XuiFactor 3x-ui traffic factor sidecar
After=network.target x-ui.service

[Service]
Type=simple
User=root
Group=root
ExecStart={bin} --config {config} run
Restart=on-failure
RestartSec=5s

[Install]
WantedBy=multi-user.target
"""

_ERROR_HINTS = (
    ("must be greater than or equal to 1", "ضریب باید بزرگ‌تر یا مساوی ۱ باشد."),
    ("invalid factor", "مقدار ضریب نامعتبر است (حداکثر ۶ رقم اعشار)."),
    ("already targets traffic id", "این کلاینت هم‌اکنون زیر پوشش یک ضریب دیگر است."),
    ("no matching record", "رکورد مورد نظر پیدا نشد."),
    ("not found", "مورد درخواستی پیدا نشد."),
    ("metadata tables are missing", "جداول فاکتور در دیتابیس وجود ندارد."),
    ("database is locked", "دیتابیس موقتاً قفل است؛ دوباره تلاش کنید."),
)


class FactorError(Exception):
    """An error that is safe to show to the operator."""

    def __init__(self, message: str, status: int = 400, detail: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.detail = detail


# ----------------------------------------------------------------- helpers
def ppm_to_str(ppm: Optional[int]) -> Optional[str]:
    if ppm is None:
        return None
    whole, frac = divmod(int(ppm), PPM)
    text = "{}.{:06d}".format(whole, frac).rstrip("0").rstrip(".")
    return text


def parse_factor(value: Any) -> str:
    """Validate a user supplied factor and return its canonical text form."""
    if isinstance(value, bool) or value is None:
        raise FactorError(tr("ضریب را وارد کنید."))
    text = str(value).strip().replace(",", ".")
    if not FACTOR_RE.match(text):
        raise FactorError(tr("ضریب نامعتبر است؛ فقط عدد (حداکثر ۶ رقم اعشار) مجاز است."))
    whole, _, frac = text.partition(".")
    ppm = int(whole) * PPM + int((frac + "000000")[:6])
    if ppm < PPM:
        raise FactorError(tr("ضریب باید بزرگ‌تر یا مساوی ۱ باشد."))
    if ppm > MAX_FACTOR_PPM:
        raise FactorError(tr("ضریب بیش از حد بزرگ است (حداکثر ۱۰۰۰۰)."))
    return text


def parse_id(value: Any, label: str = "") -> int:
    label = label or tr("شناسه")
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise FactorError(tr("{} نامعتبر است.", label))
    if number < 1:
        raise FactorError(tr("{} نامعتبر است.", label))
    return number


def parse_email(value: Any) -> str:
    email = str(value or "").strip()
    if not email or len(email) > 255 or any(ord(ch) < 32 for ch in email):
        raise FactorError(tr("ایمیل کلاینت نامعتبر است."))
    return email


def friendly_error(stderr: str, stdout: str = "") -> str:
    raw = (stderr or stdout or "").strip().splitlines()
    line = raw[0].strip() if raw else tr("خطای ناشناخته")
    if line.lower().startswith("error:"):
        line = line[6:].strip()
    lowered = line.lower()
    for needle, text in _ERROR_HINTS:
        if needle in lowered:
            return "{} ({})".format(tr(text), line)
    return line


def paginate(page: Any, size: Any) -> Tuple[int, int]:
    try:
        page_n = max(1, int(page))
    except (TypeError, ValueError):
        page_n = 1
    try:
        size_n = int(size)
    except (TypeError, ValueError):
        size_n = 25
    if size_n not in PAGE_SIZES:
        size_n = 25
    return page_n, size_n


def page_payload(items: List[Dict[str, Any]], total: int, page: int, size: int) -> Dict[str, Any]:
    pages = max(1, (total + size - 1) // size)
    return {"items": items, "total": total, "page": min(page, pages), "pages": pages, "size": size}


# --------------------------------------------------------------- database
def detect_backend() -> str:
    """Return ``sqlite`` or ``postgres`` using the same sources as xui-factor."""
    cfg = _factor_config()
    backend = str(cfg.get("database_backend", "auto")).lower()
    if backend in ("sqlite", "postgres", "postgresql"):
        return "postgres" if backend.startswith("postgres") else "sqlite"
    env_type = os.environ.get("XUI_DB_TYPE", "").lower()
    if not env_type:
        for path in ("/etc/default/x-ui", "/etc/conf.d/x-ui", "/etc/sysconfig/x-ui"):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    for line in fh:
                        if line.strip().startswith("XUI_DB_TYPE="):
                            env_type = line.split("=", 1)[1].strip().strip("'\"").lower()
            except OSError:
                continue
    return "postgres" if env_type.startswith("postgres") else "sqlite"


def _factor_config() -> Dict[str, Any]:
    try:
        with open(settings.FACTOR_CONFIG_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def database_path() -> str:
    return str(_factor_config().get("database_path") or "/etc/x-ui/x-ui.db")


def connect_ro() -> sqlite3.Connection:
    if detect_backend() != "sqlite":
        raise FactorError(tr("پنل وب فعلاً فقط از دیتابیس SQLite پشتیبانی می‌کند (دستورات CLI برای PostgreSQL کار می‌کنند)."), 501)
    path = database_path()
    if not os.path.exists(path):
        raise FactorError(tr("فایل دیتابیس 3x-ui پیدا نشد: {}", path), 500)
    conn = sqlite3.connect("file:{}?mode=ro".format(quote(path)), uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def table_names(conn: sqlite3.Connection) -> set:
    return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def has_factor_tables(conn: sqlite3.Connection) -> bool:
    return {"xui_factor_rules", "xui_factor_scopes", "xui_factor_rule_clients",
            "xui_factor_overrides", "xui_factor_excludes", "xui_factor_events"} <= table_names(conn)


class Coverage:
    """Effective factor coverage, preserving independent host/node scopes.

    XuiFactor 0.7.0 tracks the same 3x-ui client independently on distinct
    Nodes. A single traffic_id can therefore have several active factor rows.
    The old one-row map hid all but one of them in the panel.
    """

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.cover: Dict[int, Dict[str, Any]] = {}  # compatibility: primary factor
        self.covers: Dict[int, List[Dict[str, Any]]] = {}
        self.override: Dict[Tuple[int, int], int] = {}
        self.override_any: Dict[int, int] = {}
        self.excluded: set = set()
        names = table_names(conn)
        has_node_id = False
        if "inbounds" in names:
            has_node_id = any(r[1] == "node_id" for r in conn.execute("PRAGMA table_info(inbounds)"))
        node_expr = "COALESCE(i.node_id, 0)" if has_node_id else "0"
        rows = conn.execute(
            """SELECT rc.traffic_id AS tid, COALESCE(s.inbound_id, r.inbound_id, rc.inbound_id) AS applied_inbound,
                      r.id AS rule_id, r.inbound_id AS rule_inbound, r.state AS state, r.factor_ppm AS ppm,
                      (s.rule_id IS NOT NULL) AS is_scope, s.inbound_id AS scope_inbound,
                      {node_expr} AS node_id
                 FROM xui_factor_rule_clients rc
                 JOIN xui_factor_rules r ON r.id = rc.rule_id
                 JOIN client_traffics ct ON ct.id = rc.traffic_id
                 LEFT JOIN xui_factor_scopes s ON s.rule_id = r.id
                 LEFT JOIN inbounds i ON i.id = COALESCE(s.inbound_id, r.inbound_id, rc.inbound_id)
                WHERE r.state IN ('active','paused') AND rc.missing_since IS NULL
                ORDER BY rc.traffic_id, rc.inbound_id, r.id""".format(node_expr=node_expr)
        )
        for row in rows:
            inbound = int(row["applied_inbound"] or 0)
            item = {
                "rule_id": row["rule_id"], "state": row["state"], "ppm": row["ppm"],
                "scope": bool(row["is_scope"]), "scope_inbound": row["scope_inbound"],
                "global_client": not bool(row["is_scope"]) and int(row["rule_inbound"] or 0) == 0,
                "inbound_id": inbound, "node_id": int(row["node_id"] or 0),
            }
            entries = self.covers.setdefault(int(row["tid"]), [])
            if not any(x["rule_id"] == item["rule_id"] and x["inbound_id"] == inbound for x in entries):
                entries.append(item)
        for tid, entries in self.covers.items():
            # Keep the historical primary-factor shape for API consumers that
            # expect one factor; describe() returns "multi" when needed.
            entries.sort(key=lambda x: (x["node_id"], x["inbound_id"], x["scope"]))
            own = [x for x in entries if not x["scope"]]
            self.cover[tid] = (own or entries)[0]

        for row in conn.execute("SELECT traffic_id, inbound_id, factor_ppm FROM xui_factor_overrides WHERE state = 'active'"):
            key = (int(row["traffic_id"]), int(row["inbound_id"] or 0))
            self.override[key] = int(row["factor_ppm"])
            self.override_any[key[0]] = int(row["factor_ppm"])
        for row in conn.execute("SELECT traffic_id FROM xui_factor_excludes WHERE state = 'active'"):
            self.excluded.add(int(row["traffic_id"]))

    def describe(self, traffic_id: int, inbound_ids: Optional[List[int]] = None,
                 primary_inbound_id: Optional[int] = None) -> Dict[str, Any]:
        if traffic_id in self.excluded:
            primary = self.cover.get(traffic_id)
            return {"source": "excluded", "factor": None, "state": None,
                    "base_factor": ppm_to_str(primary["ppm"]) if primary else None,
                    "global_client": bool(primary and primary.get("global_client"))}
        allowed = {int(x) for x in inbound_ids or []}
        all_entries = list(self.covers.get(traffic_id, []))

        # A global per-client rule (inbound_id=0) is deliberately independent of
        # the client's membership list. It overrides every inbound scope/rule on
        # the Master and its managed Nodes. Excludes remain higher priority in
        # the engine and were handled above; explicit per-inbound overrides are
        # also higher priority in XuiFactor, so surface one when present.
        global_entries = [x for x in all_entries if x.get("global_client")]
        if global_entries:
            global_entry = sorted(global_entries, key=lambda x: (x["state"] != "active", x["rule_id"]))[0]
            override_candidates = [
                (iid, self.override[(traffic_id, iid)])
                for iid in sorted(allowed or {x["inbound_id"] for x in all_entries if x["inbound_id"] > 0})
                if (traffic_id, iid) in self.override
            ]
            if primary_inbound_id is not None:
                primary_override = self.override.get((traffic_id, int(primary_inbound_id)))
                if primary_override is not None:
                    return {"source": "override", "factor": ppm_to_str(primary_override),
                            "state": "active", "base_factor": ppm_to_str(global_entry["ppm"]),
                            "global_client": True}
            if override_candidates:
                factors = [{"node_id": 0, "inbound_id": iid, "factor": ppm_to_str(ppm),
                            "state": "active", "source": "override"} for iid, ppm in override_candidates]
                primary = next((x for x in factors if x["inbound_id"] == primary_inbound_id), factors[0])
                return {"source": "multi", "factor": "multiple", "state": global_entry["state"],
                        "base_factor": None, "primary_factor": primary["factor"],
                        "primary_source": primary["source"], "multi_factors": factors,
                        "global_client": True}
            return {"source": "global_client", "factor": ppm_to_str(global_entry["ppm"]),
                    "state": global_entry["state"], "base_factor": ppm_to_str(global_entry["ppm"]),
                    "global_client": True}

        entries = all_entries
        if allowed:
            entries = [x for x in entries if x["inbound_id"] in allowed]
        # Collapse duplicated rows for the same inbound/rule, not different Nodes.
        effective: Dict[Tuple[int, int], Dict[str, Any]] = {}
        for entry in entries:
            key = (entry["node_id"], entry["inbound_id"])
            value = dict(entry)
            override = self.override.get((traffic_id, entry["inbound_id"]))
            if override is not None:
                value["base_ppm"] = value["ppm"]
                value["ppm"] = override
                value["is_override"] = True
            old = effective.get(key)
            if old is None or (old["scope"] and not value["scope"]):
                effective[key] = value
        if len(effective) > 1:
            factors = [
                {"node_id": x["node_id"], "inbound_id": x["inbound_id"],
                 "factor": ppm_to_str(x["ppm"]), "state": x["state"],
                 "source": "override" if x.get("is_override") else ("scope" if x["scope"] else "single")}
                for x in sorted(effective.values(), key=lambda y: (y["node_id"], y["inbound_id"]))
            ]
            primary = next((x for x in effective.values() if x["inbound_id"] == primary_inbound_id),
                           sorted(effective.values(), key=lambda y: (y["node_id"], y["inbound_id"]))[0])
            primary_override = bool(primary.get("is_override"))
            primary_source = "override" if primary_override else ("scope" if primary["scope"] else "single")
            return {"source": "multi", "factor": "multiple", "state": None, "base_factor": None,
                    "primary_factor": ppm_to_str(primary["ppm"]), "primary_source": primary_source,
                    "multi_factors": factors}
        if effective:
            entry = next(iter(effective.values()))
            if entry.get("is_override"):
                return {"source": "override", "factor": ppm_to_str(entry["ppm"]),
                        "state": entry["state"], "base_factor": ppm_to_str(entry["base_ppm"]),
                        "global_client": False}
            return {"source": "scope" if entry["scope"] else "single",
                    "factor": ppm_to_str(entry["ppm"]), "state": entry["state"],
                    "base_factor": ppm_to_str(entry["ppm"]), "global_client": False}
        override_values = [v for (tid, iid), v in self.override.items()
                           if tid == traffic_id and (not allowed or iid in allowed)]
        if override_values:
            return {"source": "override_idle", "factor": ppm_to_str(override_values[0]),
                    "state": None, "base_factor": None, "global_client": False}
        return {"source": "none", "factor": None, "state": None, "base_factor": None, "global_client": False}


_EXTRA_UP_RE = re.compile(r"\bextra_up=(\d+)")
_EXTRA_DOWN_RE = re.compile(r"\bextra_down=(\d+)")
_EXTRA_ALL_RE = re.compile(r"\bextra_all_time=(\d+)")
_EMAIL_RE = re.compile(r"\bemail (\S+)")
_INBOUND_RE = re.compile(r"\binbound (\d+)")


def extra_from_message(message: str) -> Optional[int]:
    """Extra bytes of a traffic_applied event: up+down (engine 0.6+), or the old extra_all_time total."""
    up, down = _EXTRA_UP_RE.search(message), _EXTRA_DOWN_RE.search(message)
    if up or down:
        return (int(up.group(1)) if up else 0) + (int(down.group(1)) if down else 0)
    old = _EXTRA_ALL_RE.search(message)
    return int(old.group(1)) if old else None


def _hydrate_event(row: sqlite3.Row) -> Dict[str, Any]:
    message = row["message"] or ""
    email = _EMAIL_RE.search(message)
    inbound = _INBOUND_RE.search(message)
    return {
        "id": row["id"], "rule_id": row["rule_id"], "type": row["event_type"], "message": message,
        "created_at": row["created_at"], "email": email.group(1) if email else None,
        "inbound_id": int(inbound.group(1)) if inbound else None,
        "extra_bytes": extra_from_message(message),
    }


class Reader:
    """Read-only views used by both the web API and the command line.

    Expensive aggregates are cached for a short time so an open dashboard (or
    several browser tabs) cannot keep the CPU and the disk busy."""

    def __init__(self) -> None:
        self._cache: Dict[Any, Tuple[float, Any]] = {}
        self._cache_lock = threading.Lock()
        # Avoid duplicate full audit-log scans when several dashboard tabs open together.
        self._impact_lock = threading.Lock()

    def _cached(self, key: Any, ttl: float, fn):
        now = time.monotonic()
        with self._cache_lock:
            hit = self._cache.get(key)
            if hit and now - hit[0] < ttl:
                return hit[1]
        value = fn()
        with self._cache_lock:
            self._cache[key] = (time.monotonic(), value)
            if len(self._cache) > 64:
                self._cache.clear()
        return value

    def invalidate(self) -> None:
        with self._cache_lock:
            self._cache.clear()

    def overview(self) -> Dict[str, Any]:
        return self._cached("overview", 5.0, self._overview)

    def _overview(self) -> Dict[str, Any]:
        conn = connect_ro()
        try:
            names = table_names(conn)
            info: Dict[str, Any] = {
                "tables": has_factor_tables(conn),
                "inbounds_total": conn.execute("SELECT COUNT(*) FROM inbounds").fetchone()[0] if "inbounds" in names else 0,
                "clients_total": conn.execute("SELECT COUNT(*) FROM client_traffics").fetchone()[0] if "client_traffics" in names else 0,
            }
            if not info["tables"]:
                info.update(self._empty_overview())
                return info
            q = lambda sql, *a: conn.execute(sql, a).fetchone()[0]  # noqa: E731
            scope_join = "FROM xui_factor_rules r JOIN xui_factor_scopes s ON s.rule_id = r.id WHERE r.state = ?"
            info.update({
                "inbound_scopes_active": q("SELECT COUNT(*) " + scope_join + " AND s.inbound_id IS NOT NULL", "active"),
                "inbound_scopes_paused": q("SELECT COUNT(*) " + scope_join + " AND s.inbound_id IS NOT NULL", "paused"),
                "global_scopes": q("SELECT COUNT(*) FROM xui_factor_rules r JOIN xui_factor_scopes s ON s.rule_id = r.id "
                                   "WHERE r.state IN ('active','paused') AND s.inbound_id IS NULL"),
                "client_rules_active": q("SELECT COUNT(*) FROM xui_factor_rules r WHERE r.state = 'active' "
                                         "AND r.id NOT IN (SELECT rule_id FROM xui_factor_scopes)"),
                "client_rules_paused": q("SELECT COUNT(*) FROM xui_factor_rules r WHERE r.state = 'paused' "
                                         "AND r.id NOT IN (SELECT rule_id FROM xui_factor_scopes)"),
                "overrides_active": q("SELECT COUNT(*) FROM xui_factor_overrides WHERE state = 'active'"),
                "excludes_active": q("SELECT COUNT(*) FROM xui_factor_excludes WHERE state = 'active'"),
                "tracked_clients": q("SELECT COUNT(DISTINCT rc.traffic_id) FROM xui_factor_rule_clients rc "
                                     "JOIN xui_factor_rules r ON r.id = rc.rule_id WHERE r.state IN ('active','paused')"),
            })
            # Keep the first dashboard response independent from the potentially large
            # traffic_applied audit history. The metric is fetched asynchronously.
            info.update(self._empty_impact())
            info["impact_pending"] = True
            info["factored_clients"] = q(
                "SELECT COUNT(DISTINCT rc.traffic_id) "
                "FROM xui_factor_rule_clients rc "
                "JOIN xui_factor_rules r ON r.id = rc.rule_id "
                "JOIN client_traffics ct ON ct.id = rc.traffic_id "
                "LEFT JOIN xui_factor_excludes ex ON ex.traffic_id = rc.traffic_id AND ex.state = 'active' "
                "WHERE r.state IN ('active','paused') AND rc.missing_since IS NULL AND ex.traffic_id IS NULL"
            )
            # Do not run `event_type != 'traffic_applied' ORDER BY id DESC` over
            # the whole table: on busy servers it may walk millions of traffic rows.
            # Read only a bounded tail of the primary-key index, then filter in Python.
            recent: List[Dict[str, Any]] = []
            for event_row in conn.execute("SELECT * FROM xui_factor_events ORDER BY id DESC LIMIT 512"):
                if event_row["event_type"] == "traffic_applied":
                    continue
                recent.append(_hydrate_event(event_row))
                if len(recent) == 8:
                    break
            info["recent_events"] = recent
            return info
        finally:
            conn.close()

    @staticmethod
    def _empty_impact() -> Dict[str, Any]:
        return {"applications": 0, "extra_bytes": 0, "last_applied_at": None,
                "applications_24h": 0, "extra_bytes_24h": 0}

    def impact(self) -> Dict[str, Any]:
        """Return the traffic-impact metric separately from the fast dashboard payload."""
        with self._impact_lock:
            conn = connect_ro()
            try:
                if "xui_factor_events" not in table_names(conn):
                    return self._empty_impact()
                return self._cached("impact", 60.0, lambda: self._impact(conn))
            finally:
                conn.close()

    def _impact(self, conn: sqlite3.Connection) -> Dict[str, Any]:
        """Sum extra-byte deltas, de-duplicating cumulative legacy snapshots.

        Engine 0.6+ records the extra bytes added by each tick in ``extra_up``
        and ``extra_down``. Older engines recorded ``extra_all_time``: a
        cumulative per-client snapshot. Summing those snapshots makes the
        dashboard count the same traffic repeatedly, so convert each snapshot
        to a delta with LAG() before aggregating it.
        """
        def part(key: str) -> str:
            return ("CASE WHEN instr(message,'{k}=') > 0 THEN CAST(substr(message, instr(message,'{k}=') + {n}) AS INTEGER) "
                    "ELSE 0 END").format(k=key, n=len(key) + 1)

        both = "({} + {})".format(part("extra_up"), part("extra_down"))
        modern_expr = (
            "CASE WHEN instr(message,'extra_up=') > 0 OR instr(message,'extra_down=') > 0 "
            "THEN {} ELSE NULL END"
        ).format(both)
        legacy_expr = (
            "CASE WHEN instr(message,'extra_all_time=') > 0 "
            "THEN {} ELSE NULL END"
        ).format(part("extra_all_time"))
        # Keep legacy snapshots for different traffic rows separate. The row
        # id fallback prevents unrelated messages without a traffic id from
        # being merged into one NULL partition.
        traffic_key = (
            "CASE WHEN instr(message,'traffic id ') > 0 "
            "THEN CAST(substr(message, instr(message,'traffic id ') + 11) AS INTEGER) "
            "ELSE -id END"
        )
        # Engine 0.8.1+ writes one row per client per hour and says how many
        # applications it holds; older rows are one application each.
        ticks_expr = ("CASE WHEN instr(message,' ticks=') > 0 "
                      "THEN CAST(substr(message, instr(message,' ticks=') + 7) AS INTEGER) ELSE 1 END")
        cutoff = int(time.time()) - 86400
        row = conn.execute(
            """
            WITH events AS (
                SELECT id, created_at, {modern} AS modern_extra,
                       {legacy} AS legacy_total, {traffic_key} AS traffic_key, {ticks} AS ticks
                FROM xui_factor_events
                WHERE event_type = 'traffic_applied'
            ),
            legacy_steps AS (
                SELECT id, created_at,
                       CASE
                           WHEN previous_total IS NULL OR legacy_total < previous_total
                               THEN legacy_total
                           ELSE legacy_total - previous_total
                       END AS extra
                FROM (
                    SELECT id, created_at, legacy_total,
                           LAG(legacy_total) OVER (
                               PARTITION BY traffic_key ORDER BY created_at, id
                           ) AS previous_total
                    FROM events
                    WHERE legacy_total IS NOT NULL
                )
            ),
            deltas AS (
                SELECT id, created_at, modern_extra AS extra
                FROM events
                WHERE modern_extra IS NOT NULL
                UNION ALL
                SELECT id, created_at, extra
                FROM legacy_steps
            )
            SELECT
                COALESCE((SELECT SUM(ticks) FROM events), 0),
                COALESCE((SELECT SUM(extra) FROM deltas), 0),
                (SELECT MAX(created_at) FROM events),
                COALESCE((SELECT SUM(ticks) FROM events WHERE created_at >= ?), 0),
                COALESCE((SELECT SUM(extra) FROM deltas WHERE created_at >= ?), 0)
            """.format(modern=modern_expr, legacy=legacy_expr, traffic_key=traffic_key, ticks=ticks_expr),
            (cutoff, cutoff),
        ).fetchone()
        return {"applications": row[0], "extra_bytes": row[1], "last_applied_at": row[2],
                "applications_24h": row[3], "extra_bytes_24h": row[4]}

    @staticmethod
    def _empty_overview() -> Dict[str, Any]:
        keys = ("inbound_scopes_active", "inbound_scopes_paused", "global_scopes", "client_rules_active",
                "client_rules_paused", "overrides_active", "excludes_active", "tracked_clients", "applications",
                "extra_bytes", "applications_24h", "extra_bytes_24h", "factored_clients")
        data: Dict[str, Any] = {k: 0 for k in keys}
        data.update({"last_applied_at": None, "recent_events": [], "impact_pending": False})
        return data

    def list_inbounds(self, page: Any = 1, size: Any = 25, q: str = "") -> Dict[str, Any]:
        page_n, size_n = paginate(page, size)
        conn = connect_ro()
        try:
            if "inbounds" not in table_names(conn):
                return page_payload([], 0, page_n, size_n)
            has_meta = has_factor_tables(conn)
            where, params = "", []  # type: str, List[Any]
            q = (q or "").strip()
            if q:
                where = "WHERE i.remark LIKE ? ESCAPE '\\' OR CAST(i.id AS TEXT) = ? OR CAST(i.port AS TEXT) = ? OR i.protocol LIKE ? ESCAPE '\\'"
                like = "%{}%".format(q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_"))
                params = [like, q, q, like]
            total = conn.execute("SELECT COUNT(*) FROM inbounds i " + where, params).fetchone()[0]
            names = table_names(conn)
            # 3x-ui 3.x: a client can belong to several inbounds (client_inbounds); client_traffics keeps only one of them.
            count = ("(SELECT COUNT(DISTINCT ci.client_id) FROM client_inbounds ci WHERE ci.inbound_id = i.id)"
                     if "client_inbounds" in names and "clients" in names
                     else "(SELECT COUNT(*) FROM client_traffics c WHERE c.inbound_id = i.id)")
            rows = conn.execute(
                "SELECT i.id, i.remark, i.protocol, i.port, i.enable, " + count + " AS clients "
                "FROM inbounds i {} ORDER BY i.id LIMIT ? OFFSET ?".format(where),
                params + [size_n, (page_n - 1) * size_n]).fetchall()
            scopes: Dict[int, sqlite3.Row] = {}
            covered: Dict[int, int] = {}
            singles: Dict[int, int] = {}
            overrides: Dict[int, int] = {}
            if has_meta:
                for r in conn.execute(
                        "SELECT s.inbound_id AS inbound_id, r.factor_ppm AS ppm, r.state AS state, r.id AS rule_id "
                        "FROM xui_factor_rules r JOIN xui_factor_scopes s ON s.rule_id = r.id "
                        "WHERE r.state IN ('active','paused') AND s.inbound_id IS NOT NULL ORDER BY r.id"):
                    scopes[r["inbound_id"]] = r
                for r in conn.execute("SELECT rule_id, COUNT(*) AS n FROM xui_factor_rule_clients WHERE missing_since IS NULL GROUP BY rule_id"):
                    covered[r["rule_id"]] = r["n"]
                for r in conn.execute(
                        "SELECT r.inbound_id AS inbound_id, COUNT(*) AS n FROM xui_factor_rules r "
                        "WHERE r.state IN ('active','paused') AND r.id NOT IN (SELECT rule_id FROM xui_factor_scopes) "
                        "GROUP BY r.inbound_id"):
                    singles[r["inbound_id"]] = r["n"]
                for r in conn.execute("SELECT inbound_id, COUNT(*) AS n FROM xui_factor_overrides WHERE state = 'active' GROUP BY inbound_id"):
                    overrides[r["inbound_id"]] = r["n"]
            items = []
            for row in rows:
                scope = scopes.get(row["id"])
                items.append({
                    "id": row["id"], "remark": row["remark"] or "", "protocol": row["protocol"], "port": row["port"],
                    "enable": bool(row["enable"]), "clients": row["clients"],
                    "factor": ppm_to_str(scope["ppm"]) if scope else None,
                    "state": scope["state"] if scope else None,
                    "scope_clients": covered.get(scope["rule_id"], 0) if scope else None,
                    "client_rules": singles.get(row["id"], 0), "client_overrides": overrides.get(row["id"], 0),
                })
            return page_payload(items, total, page_n, size_n)
        finally:
            conn.close()

    def list_clients(self, page: Any = 1, size: Any = 25, q: str = "", inbound_id: Any = None,
                     state: str = "all") -> Dict[str, Any]:
        page_n, size_n = paginate(page, size)
        conn = connect_ro()
        try:
            if "client_traffics" not in table_names(conn):
                return page_payload([], 0, page_n, size_n)
            where, params = [], []  # type: List[str], List[Any]
            q = (q or "").strip()
            if q:
                where.append("ct.email LIKE ? ESCAPE '\\'")
                params.append("%{}%".format(q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")))
            names = table_names(conn)
            linked = "client_inbounds" in names and "clients" in names
            if inbound_id not in (None, "", 0, "0"):
                if linked:
                    where.append("ct.email IN (SELECT c2.email FROM client_inbounds ci2 JOIN clients c2 ON c2.id = ci2.client_id "
                                 "WHERE ci2.inbound_id = ?)")
                else:
                    where.append("ct.inbound_id = ?")
                params.append(parse_id(inbound_id, tr("شناسه اینباند")))
            columns = ("SELECT ct.id, ct.inbound_id, ct.enable, ct.email, ct.up, ct.down, ct.total, ct.expiry_time"
                       + (", (SELECT group_concat(ci3.inbound_id) FROM client_inbounds ci3 JOIN clients c3 ON c3.id = ci3.client_id "
                          "WHERE c3.email = ct.email) AS inbound_ids" if linked else "")
                       + " FROM client_traffics ct")
            if "clients" in names:
                # Same order as the 3x-ui clients page: by the client's own id (creation order).
                columns += " LEFT JOIN clients cl ON cl.email = ct.email"
                order = " ORDER BY COALESCE(cl.id, 9223372036854775807), ct.inbound_id, ct.id"
            else:
                order = " ORDER BY ct.id"
            clause = (" WHERE " + " AND ".join(where)) if where else ""
            coverage = Coverage(conn) if has_factor_tables(conn) else None
            none_info = {"source": "none", "factor": None, "state": None, "base_factor": None, "global_client": False}

            def build(row: sqlite3.Row) -> Dict[str, Any]:
                ids = sorted({int(x) for x in str(row["inbound_ids"] or "").split(",") if x.strip().isdigit()}) if linked else []
                info = coverage.describe(row["id"], ids or [row["inbound_id"]], row["inbound_id"]) if coverage else none_info
                return {"id": row["id"], "email": row["email"], "inbound_id": row["inbound_id"], "inbound_ids": ids or [row["inbound_id"]],
                        "enable": bool(row["enable"]),
                        "up": row["up"], "down": row["down"], "total": row["total"], "expiry_time": row["expiry_time"], **info}

            if state in ("", "all"):
                # Common case: let SQLite paginate instead of materialising every client.
                total = conn.execute("SELECT COUNT(*) FROM client_traffics ct" + clause, params).fetchone()[0]
                rows = conn.execute(columns + clause + order + " LIMIT ? OFFSET ?", params + [size_n, (page_n - 1) * size_n]).fetchall()
                return page_payload([build(r) for r in rows], total, page_n, size_n)
            items = [item for item in map(build, conn.execute(columns + clause + order, params)) if _state_matches(state, item["source"])]
            start = (page_n - 1) * size_n
            return page_payload(items[start:start + size_n], len(items), page_n, size_n)
        finally:
            conn.close()

    def list_events(self, page: Any = 1, size: Any = 25, kind: str = "lifecycle", q: str = "") -> Dict[str, Any]:
        page_n, size_n = paginate(page, size)
        conn = connect_ro()
        try:
            if not has_factor_tables(conn):
                payload = page_payload([], 0, page_n, size_n)
                payload["types"] = []
                return payload
            where, params = [], []  # type: List[str], List[Any]
            if kind == "lifecycle":
                where.append("event_type != 'traffic_applied'")
            elif kind and kind != "all":
                where.append("event_type = ?")
                params.append(kind)
            q = (q or "").strip()
            if q:
                where.append("message LIKE ? ESCAPE '\\'")
                params.append("%{}%".format(q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")))
            clause = (" WHERE " + " AND ".join(where)) if where else ""
            count = lambda: conn.execute("SELECT COUNT(*) FROM xui_factor_events" + clause, params).fetchone()[0]  # noqa: E731
            total = count() if q else self._cached(("events", kind), 20.0, count)
            rows = conn.execute("SELECT * FROM xui_factor_events{} ORDER BY id DESC LIMIT ? OFFSET ?".format(clause),
                                params + [size_n, (page_n - 1) * size_n]).fetchall()
            payload = page_payload([_hydrate_event(r) for r in rows], total, page_n, size_n)
            payload["types"] = [r[0] for r in conn.execute("SELECT DISTINCT event_type FROM xui_factor_events ORDER BY 1")]
            return payload
        finally:
            conn.close()

    def client_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        conn = connect_ro()
        try:
            row = conn.execute("SELECT id, inbound_id, email FROM client_traffics WHERE email = ?", (email,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def inbound_exists(self, inbound_id: int) -> bool:
        conn = connect_ro()
        try:
            return conn.execute("SELECT 1 FROM inbounds WHERE id = ?", (inbound_id,)).fetchone() is not None
        finally:
            conn.close()

    def inbound_overlap(self, inbound_id: int) -> Dict[int, int]:
        """Same-host/global scope collisions only; other Nodes are independent.

        XuiFactor 0.7.0 applies a shared client's factor independently per Node.
        A scope on another Node must therefore not block an inbound here.
        """
        conn = connect_ro()
        try:
            if not has_factor_tables(conn):
                return {}
            names = table_names(conn)
            has_node_id = "inbounds" in names and any(r[1] == "node_id" for r in conn.execute("PRAGMA table_info(inbounds)"))
            node_expr = "COALESCE(node_id,0)" if has_node_id else "0"
            target = conn.execute("SELECT {} AS node_id FROM inbounds WHERE id=?".format(node_expr), (inbound_id,)).fetchone()
            if target is None:
                return {}
            target_node = int(target["node_id"] or 0)
            if "client_inbounds" in names and "clients" in names:
                rows = conn.execute(
                    "SELECT DISTINCT ct.id FROM client_inbounds ci JOIN clients c ON c.id=ci.client_id "
                    "JOIN client_traffics ct ON ct.email=c.email WHERE ci.inbound_id=?", (inbound_id,)).fetchall()
            else:
                rows = conn.execute("SELECT id FROM client_traffics WHERE inbound_id=?", (inbound_id,)).fetchall()
            tids = [int(r[0]) for r in rows]
            if not tids:
                return {}
            placeholders = ",".join("?" for _ in tids)
            other_rows = conn.execute(
                "SELECT DISTINCT rc.traffic_id, s.inbound_id AS scope_inbound "
                "FROM xui_factor_rule_clients rc JOIN xui_factor_rules r ON r.id=rc.rule_id "
                "JOIN xui_factor_scopes s ON s.rule_id=r.id "
                "WHERE rc.traffic_id IN ({}) AND rc.missing_since IS NULL "
                "AND r.state IN ('active','paused')".format(placeholders), tids).fetchall()
            shared: Dict[int, set] = {}
            for row in other_rows:
                scope_id = int(row["scope_inbound"] or 0)
                if scope_id == inbound_id:
                    continue
                if scope_id == 0:
                    shared.setdefault(0, set()).add(int(row["traffic_id"]))
                    continue
                if has_node_id:
                    node = conn.execute("SELECT COALESCE(node_id,0) FROM inbounds WHERE id=?", (scope_id,)).fetchone()
                    scope_node = int(node[0] or 0) if node else 0
                else:
                    scope_node = 0
                if scope_node == target_node:
                    shared.setdefault(scope_id, set()).add(int(row["traffic_id"]))
            return {key: len(values) for key, values in shared.items()}
        finally:
            conn.close()

    def live_single_rules(self, inbound_id: int) -> List[Dict[str, Any]]:
        """Active/paused per-client rules of one inbound (scope rules excluded)."""
        conn = connect_ro()
        try:
            if not has_factor_tables(conn):
                return []
            rows = conn.execute(
                "SELECT r.email AS email, r.inbound_id AS inbound_id, r.factor_ppm AS ppm, r.state AS state "
                "FROM xui_factor_rules r WHERE r.inbound_id = ? AND r.state IN ('active','paused') "
                "AND r.id NOT IN (SELECT rule_id FROM xui_factor_scopes)", (inbound_id,)).fetchall()
            return [{"email": r["email"], "inbound_id": r["inbound_id"], "factor": ppm_to_str(r["ppm"]), "state": r["state"]} for r in rows]
        finally:
            conn.close()

    def live_inbound_scope(self, inbound_id: int) -> Optional[Dict[str, Any]]:
        """The active/paused persistent scope attached to one inbound, if any."""
        conn = connect_ro()
        try:
            if not has_factor_tables(conn):
                return None
            row = conn.execute(
                "SELECT r.id AS id, r.factor_ppm AS ppm, r.state AS state FROM xui_factor_rules r "
                "JOIN xui_factor_scopes s ON s.rule_id = r.id "
                "WHERE s.inbound_id = ? AND r.state IN ('active','paused') ORDER BY r.id DESC LIMIT 1", (inbound_id,)).fetchone()
            return {"id": row["id"], "factor": ppm_to_str(row["ppm"]), "state": row["state"]} if row else None
        finally:
            conn.close()

    def client_state(self, email: str, inbound_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """Return per-inbound client-rule state, never another Node's rule."""
        conn = connect_ro()
        try:
            row = conn.execute("SELECT id, inbound_id FROM client_traffics WHERE email = ?", (email,)).fetchone()
            if row is None:
                return None
            target_iid = int(inbound_id or row["inbound_id"] or 0)
            state = {"traffic_id": row["id"], "inbound_id": target_iid, "own_rule": False,
                     "override": False, "global_rule": False}
            if has_factor_tables(conn):
                state["global_rule"] = conn.execute(
                    "SELECT 1 FROM xui_factor_rules r WHERE r.email = ? AND r.inbound_id = 0 "
                    "AND r.state IN ('active','paused') AND r.id NOT IN (SELECT rule_id FROM xui_factor_scopes) LIMIT 1",
                    (email,)).fetchone() is not None
                state["own_rule"] = conn.execute(
                    "SELECT 1 FROM xui_factor_rules r WHERE r.email = ? AND r.inbound_id = ? "
                    "AND r.state IN ('active','paused') AND r.id NOT IN (SELECT rule_id FROM xui_factor_scopes) LIMIT 1",
                    (email, target_iid)).fetchone() is not None
                state["override"] = conn.execute(
                    "SELECT 1 FROM xui_factor_overrides WHERE traffic_id = ? AND inbound_id = ? AND state = 'active' LIMIT 1",
                    (row["id"], target_iid)).fetchone() is not None
            return state
        finally:
            conn.close()

    def client_global_rule(self, email: str) -> Optional[Dict[str, Any]]:
        """Return the active/paused global single-client rule for an email."""
        conn = connect_ro()
        try:
            if not has_factor_tables(conn):
                return None
            row = conn.execute(
                "SELECT id, factor_ppm, state FROM xui_factor_rules "
                "WHERE email = ? AND inbound_id = 0 AND state IN ('active','paused') "
                "AND id NOT IN (SELECT rule_id FROM xui_factor_scopes) ORDER BY id DESC LIMIT 1",
                (email,)).fetchone()
            return {"id": row["id"], "factor": ppm_to_str(row["factor_ppm"]),
                    "state": row["state"]} if row else None
        finally:
            conn.close()

    def client_policy_snapshot(self, email: str) -> Dict[str, Any]:
        """Snapshot client-specific policies before converting them to a global rule."""
        conn = connect_ro()
        try:
            if not has_factor_tables(conn):
                return {"global": None, "rules": [], "overrides": []}
            global_row = conn.execute(
                "SELECT id, factor_ppm, state FROM xui_factor_rules "
                "WHERE email = ? AND inbound_id = 0 AND state IN ('active','paused') "
                "AND id NOT IN (SELECT rule_id FROM xui_factor_scopes) ORDER BY id DESC LIMIT 1",
                (email,)).fetchone()
            rules = conn.execute(
                "SELECT r.inbound_id, r.factor_ppm, r.state FROM xui_factor_rules r "
                "WHERE r.email = ? AND r.inbound_id <> 0 AND r.state IN ('active','paused') "
                "AND r.id NOT IN (SELECT rule_id FROM xui_factor_scopes) ORDER BY r.inbound_id, r.id",
                (email,)).fetchall()
            overrides = conn.execute(
                "SELECT DISTINCT o.inbound_id, o.factor_ppm, o.state FROM xui_factor_overrides o "
                "JOIN client_traffics ct ON ct.id = o.traffic_id "
                "WHERE ct.email = ? AND o.state IN ('active','paused') ORDER BY o.inbound_id",
                (email,)).fetchall()
            return {
                "global": ({"factor": ppm_to_str(global_row["factor_ppm"]), "state": global_row["state"]}
                           if global_row else None),
                "rules": [{"inbound_id": int(r["inbound_id"]), "factor": ppm_to_str(r["factor_ppm"]),
                           "state": r["state"]} for r in rules],
                "overrides": [{"inbound_id": int(r["inbound_id"]), "factor": ppm_to_str(r["factor_ppm"]),
                               "state": r["state"]} for r in overrides],
            }
        finally:
            conn.close()

    def active_override_targets(self) -> List[Tuple[str, int]]:
        conn = connect_ro()
        try:
            if not has_factor_tables(conn):
                return []
            return [(r["email"], r["inbound_id"]) for r in conn.execute(
                "SELECT email, inbound_id FROM xui_factor_overrides WHERE state = 'active'")]
        finally:
            conn.close()


def _state_matches(wanted: str, source: str) -> bool:
    if wanted in ("", "all"):
        return True
    if wanted == "factored":
        return source in ("single", "global_client", "scope", "override", "multi")
    if wanted == "override":
        return source in ("override", "override_idle")
    return wanted == source


# ------------------------------------------------------------ operations
class Result:
    def __init__(self, rc: int, out: str, err: str) -> None:
        self.rc, self.out, self.err = rc, out, err

    @property
    def ok(self) -> bool:
        return self.rc == 0


def _invalidates(fn):
    """Drop cached reads after any mutation so the UI shows fresh numbers."""
    def wrapper(self, *args, **kwargs):
        try:
            return fn(self, *args, **kwargs)
        finally:
            self.reader.invalidate()
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


class Manager:
    """Mutating operations. A single lock keeps CLI invocations serialized."""

    def __init__(self) -> None:
        self.reader = Reader()
        self._lock = threading.RLock()

    # -- process plumbing
    def cli(self, *args: str, timeout: int = 90) -> Result:
        cmd = [settings.FACTOR_BIN, "--config", settings.FACTOR_CONFIG_PATH] + list(args)
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        except FileNotFoundError:
            raise FactorError(tr("فایل اجرایی xui-factor پیدا نشد: {}", settings.FACTOR_BIN), 500)
        except subprocess.TimeoutExpired:
            raise FactorError(tr("اجرای دستور xui-factor بیش از حد طول کشید."), 504)
        return Result(proc.returncode, proc.stdout, proc.stderr)

    def cli_strict(self, *args: str) -> Result:
        res = self.cli(*args)
        if not res.ok:
            raise FactorError(friendly_error(res.err, res.out), 422, detail=(res.err or res.out).strip())
        return res

    def tick(self) -> None:
        """Flush pending traffic before changing rules; failures are harmless."""
        try:
            self.cli("tick", timeout=30)
        except FactorError:
            pass

    @staticmethod
    def _systemctl(*args: str, timeout: int = 30) -> Result:
        if shutil.which("systemctl") is None:
            return Result(127, "", "systemctl not available")
        try:
            proc = subprocess.run(["systemctl"] + list(args), capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            return Result(124, "", "systemctl timed out")
        return Result(proc.returncode, proc.stdout, proc.stderr)

    # -- service state
    def service_status(self) -> Dict[str, Any]:
        unit = settings.FACTOR_SERVICE
        if shutil.which("systemctl") is None:
            return {"active": "unknown", "enabled": "unknown", "installed": os.path.exists(settings.FACTOR_UNIT_PATH)}
        active = self._systemctl("is-active", unit).out.strip() or "unknown"
        enabled = self._systemctl("is-enabled", unit).out.strip() or "unknown"
        return {"active": active, "enabled": enabled, "installed": os.path.exists(settings.FACTOR_UNIT_PATH)}

    def _require_running(self) -> None:
        status = self.service_status()
        if status["active"] in ("inactive", "failed", "deactivating") or (status["active"] == "unknown" and
                                                                          status["enabled"] == "not-found"):
            raise FactorError(tr("سرویس فاکتور غیرفعال است؛ ابتدا از بخش «نگهداری» آن را فعال کنید، وگرنه ضریب‌ها اعمال نمی‌شوند."), 409)

    def _ensure_unit(self) -> None:
        if os.path.exists(settings.FACTOR_UNIT_PATH):
            return
        text = UNIT_TEMPLATE.format(bin=settings.FACTOR_BIN, config=settings.FACTOR_CONFIG_PATH)
        with open(settings.FACTOR_UNIT_PATH, "w", encoding="utf-8") as fh:
            fh.write(text)
        self._systemctl("daemon-reload")

    # -- inbound factors
    def _apply_client(self, mail: str, iid: int, text: str) -> str:
        """Give one client its own factor; returns ``rule`` or ``override``."""
        res = self.cli("enable", "--email", mail, "--inbound-id", str(iid), "--factor", text)
        if res.ok:
            return "rule"
        if "conflict" in (res.err + res.out).lower():
            # Covered by an inbound/global scope: give the client its own factor on top.
            self.cli_strict("override", "--email", mail, "--inbound-id", str(iid), "--factor", text)
            return "override"
        raise FactorError(friendly_error(res.err, res.out), 422, detail=(res.err or res.out).strip())

    def _restore_clients(self, keep: List[Dict[str, Any]], iid: int) -> Tuple[int, List[str]]:
        restored, warnings = 0, []
        for rule in keep:
            try:
                self._apply_client(rule["email"], iid, rule["factor"])
                restored += 1
            except FactorError as exc:
                warnings.append("{}: {}".format(rule["email"], exc.message))
        return restored, warnings

    @_invalidates
    def set_inbound(self, inbound_id: Any, factor: Any) -> Dict[str, Any]:
        """Create or change the factor of a whole inbound.

        ``enable-all`` on an inbound that already has a scope would stack a second,
        empty scope, so an existing scope is replaced (disable, then enable).
        ``disable-all --inbound-id`` also switches off per-client rules of that
        inbound; those are snapshotted and re-applied on top of the new scope."""
        iid, text = parse_id(inbound_id, tr("شناسه اینباند")), parse_factor(factor)
        with self._lock:
            if not self.reader.inbound_exists(iid):
                raise FactorError(tr("اینباند {} وجود ندارد.", iid), 404)
            self._require_running()
            policy = self.multi_inbound_policy_status()["policy"]
            mixed = False  # shared clients whose differing factors the engine resolves itself
            for other, count in sorted(self.reader.inbound_overlap(iid).items()):
                if other == 0:
                    raise FactorError(tr("اینباند {} کلاینت‌های مشترک با ضریب سراسری دارد ({} کلاینت)؛ ثبت ضریب برای آن بی‌اثر است و فقط رویدادهای تکراری می‌سازد.", iid, count), 409)
                other_scope = self.reader.live_inbound_scope(other)
                # Same-factor scopes are consistent across a shared email and are
                # supported by the engine. A different or missing/paused factor
                # leaves the client ambiguous (default 1 on the other inbound).
                if other_scope and other_scope["state"] == "active" and other_scope["factor"] == text:
                    continue
                # Only skip leaves such a client unfactored. min still skips it
                # unless the other inbound has an explicit factor too.
                if policy in ("legacy_owner", "max") or (
                        policy == "min" and other_scope and other_scope["state"] == "active"):
                    mixed = True
                    continue
                raise FactorError(tr("اینباند {} با اینباند {} روی یک میزبان {} کلاینت مشترک دارد. چون شمارنده عادی Xray بر اساس Email تجمیع می‌شود، ضریب‌های مؤثر متفاوت (از جمله ضریب ۱ پیش‌فرض در Inbound بدون ضریب) برای این کلاینت قابل تفکیک نیستند و موتور آن را با multi_inbound_policy=skip رد می‌کند. ضریب دو Inbound را یکسان کنید یا برای این کلاینت از ضریب سراسری Email استفاده کنید؛ برای ترافیک محلی پشتیبانی‌شده، Xray gRPC Shim هم قابل استفاده است.", iid, other, count), 409)
            notes = []
            if mixed:
                notes.append(tr("اینباند {} با اینباندهای دیگر کلاینت مشترک دارد. طبق سیاست legacy_owner ضریب قدیمی‌ترین ثبت روی کل مصرف آن کلاینت‌ها اعمال می‌شود؛ تغییر ضریب یک اینباند، ثبت آن را جدیدترین می‌کند.", iid) if policy == "legacy_owner" else tr("اینباند {} با اینباندهای دیگر کلاینت مشترک دارد. طبق سیاست {} فقط یکی از ضریب‌ها روی کل مصرف آن کلاینت‌ها اعمال می‌شود.", iid, policy))
            existing = self.reader.live_inbound_scope(iid)
            if existing is None:
                self.cli_strict("enable-all", "--inbound-id", str(iid), "--factor", text)
                return {"inbound_id": iid, "factor": text, "restored_client_rules": 0, "warnings": notes}
            keep = self.reader.live_single_rules(iid)
            self.tick()
            self.cli_strict("disable-all", "--inbound-id", str(iid))
            self.cli_strict("enable-all", "--inbound-id", str(iid), "--factor", text)
            restored, warnings = self._restore_clients(keep, iid)
        return {"inbound_id": iid, "factor": text, "restored_client_rules": restored, "warnings": notes + warnings}

    @_invalidates
    def remove_inbound(self, inbound_id: Any) -> Dict[str, Any]:
        """Remove an inbound's factor but keep individual client rules alive."""
        iid = parse_id(inbound_id, tr("شناسه اینباند"))
        with self._lock:
            if self.reader.live_inbound_scope(iid) is None:
                raise FactorError(tr("برای اینباند {} ضریبی ثبت نشده است.", iid), 404)
            keep = self.reader.live_single_rules(iid)
            self.tick()
            self.cli_strict("disable-all", "--inbound-id", str(iid))
            restored, warnings = self._restore_clients(keep, iid)
        return {"inbound_id": iid, "restored_client_rules": restored, "warnings": warnings}

    # -- client factors
    @_invalidates
    def set_client(self, email: Any, inbound_id: Any, factor: Any, global_scope: bool = False) -> Dict[str, Any]:
        mail, text = parse_email(email), parse_factor(factor)
        if global_scope:
            return self.set_global_client(mail, text)
        iid = parse_id(inbound_id, tr("شناسه اینباند")) if inbound_id not in (None, "") else None
        with self._lock:
            state = self.reader.client_state(mail)
            if state is None:
                raise FactorError(tr("کلاینتی با ایمیل «{}» پیدا نشد.", mail), 404)
            if state.get("global_rule"):
                raise FactorError(tr("برای این کلاینت ضریب سراسری فعال است؛ ابتدا آن را حذف کنید تا ضریب اختصاصی Inbound ثبت شود."), 409)
            iid = iid or state["inbound_id"]
            state = self.reader.client_state(mail, iid)
            self._require_running()
            if state["own_rule"] or state["override"]:
                # Legacy per-inbound client factors continue to use an override
                # when they are already covered by an inbound scope.
                self.cli_strict("override", "--email", mail, "--inbound-id", str(iid), "--factor", text)
                mode = "override"
            else:
                mode = self._apply_client(mail, iid, text)
        return {"email": mail, "inbound_id": iid, "factor": text, "mode": mode}

    @_invalidates
    def set_global_client(self, email: Any, factor: Any) -> Dict[str, Any]:
        """Set one Email-wide factor; it overrides inbound factors on Master and all Nodes.

        Active/paused per-inbound client rules and overrides are removed first because
        the engine gives overrides a higher precedence than single-user rules. Inbound
        scopes are intentionally retained as fallbacks for when this global rule is removed.
        """
        mail, text = parse_email(email), parse_factor(factor)
        with self._lock:
            if self.reader.client_state(mail) is None:
                raise FactorError(tr("کلاینتی با ایمیل «{}» پیدا نشد.", mail), 404)
            self._require_running()
            snapshot = self.reader.client_policy_snapshot(mail)
            self.tick()
            changed_rules: List[int] = []
            changed_overrides: List[int] = []
            old_global_disabled = False
            try:
                for rule in snapshot["rules"]:
                    iid = int(rule["inbound_id"])
                    self.cli_strict("disable", "--email", mail, "--inbound-id", str(iid))
                    changed_rules.append(iid)
                for override in snapshot["overrides"]:
                    iid = int(override["inbound_id"])
                    self.cli_strict("remove-override", "--email", mail, "--inbound-id", str(iid))
                    changed_overrides.append(iid)
                if snapshot["global"]:
                    self.cli_strict("disable", "--email", mail)
                    old_global_disabled = True
                self.cli_strict("enable", "--email", mail, "--factor", text)
            except FactorError as exc:
                # Best-effort rollback to the exact previous per-client policy set.
                # Any restored counter baseline starts now; the pre-change tick has
                # already flushed all pending usage so no traffic is double-applied.
                warnings = []
                if old_global_disabled and snapshot["global"]:
                    old = snapshot["global"]
                    r = self.cli("enable", "--email", mail, "--factor", old["factor"])
                    if not r.ok:
                        warnings.append("global rule: " + (r.err or r.out).strip())
                    elif old["state"] == "paused":
                        r = self.cli("pause", "--email", mail)
                        if not r.ok:
                            warnings.append("global pause: " + (r.err or r.out).strip())
                for rule in snapshot["rules"]:
                    iid = int(rule["inbound_id"])
                    if iid not in changed_rules:
                        continue
                    r = self.cli("enable", "--email", mail, "--inbound-id", str(iid), "--factor", rule["factor"])
                    if not r.ok and "conflict" in (r.err + r.out).lower():
                        r = self.cli("override", "--email", mail, "--inbound-id", str(iid), "--factor", rule["factor"])
                    if not r.ok:
                        warnings.append("inbound {} rule: {}".format(iid, (r.err or r.out).strip()))
                    elif rule["state"] == "paused":
                        r = self.cli("pause", "--email", mail, "--inbound-id", str(iid))
                        if not r.ok:
                            warnings.append("inbound {} pause: {}".format(iid, (r.err or r.out).strip()))
                for override in snapshot["overrides"]:
                    iid = int(override["inbound_id"])
                    if iid not in changed_overrides:
                        continue
                    r = self.cli("override", "--email", mail, "--inbound-id", str(iid), "--factor", override["factor"])
                    if not r.ok:
                        warnings.append("inbound {} override: {}".format(iid, (r.err or r.out).strip()))
                    elif override["state"] == "paused":
                        r = self.cli("pause", "--email", mail, "--inbound-id", str(iid))
                        if not r.ok:
                            warnings.append("inbound {} override pause: {}".format(iid, (r.err or r.out).strip()))
                detail = exc.message
                if warnings:
                    detail += " | rollback warnings: " + "; ".join(warnings)
                raise FactorError(tr("تغییر ضریب سراسری ناموفق بود؛ سیاست‌های قبلی تا حد ممکن بازیابی شدند: {}", detail), 422,
                                  detail=exc.detail or detail)
        return {"email": mail, "factor": text, "mode": "global_rule", "global": True,
                "cleared_inbound_rules": changed_rules, "cleared_overrides": changed_overrides}

    @_invalidates
    def remove_client(self, email: Any, inbound_id: Any = None, global_scope: bool = False) -> Dict[str, Any]:
        mail = parse_email(email)
        if global_scope:
            with self._lock:
                if self.reader.client_state(mail) is None:
                    raise FactorError(tr("کلاینتی با ایمیل «{}» پیدا نشد.", mail), 404)
                if not self.reader.client_global_rule(mail):
                    raise FactorError(tr("برای این کلاینت ضریب سراسری ثبت نشده است."), 404)
                self.tick()
                self.cli_strict("disable", "--email", mail)
            return {"email": mail, "global": True, "removed": ["global_rule"]}
        with self._lock:
            base_state = self.reader.client_state(mail)
            if base_state is None:
                raise FactorError(tr("کلاینتی با ایمیل «{}» پیدا نشد.", mail), 404)
            if base_state.get("global_rule"):
                raise FactorError(tr("برای این کلاینت ضریب سراسری فعال است؛ برای حذف آن از حالت سراسری استفاده کنید."), 409)
            iid = parse_id(inbound_id, tr("شناسه اینباند")) if inbound_id not in (None, "") else base_state["inbound_id"]
            state = self.reader.client_state(mail, iid)
            if not (state and (state["own_rule"] or state["override"])):
                raise FactorError(tr("برای این کلاینت ضریب اختصاصی ثبت نشده است (ممکن است فقط زیر ضریب اینباند باشد)."), 404)
            self.tick()
            removed = []
            if state["override"]:
                self.cli_strict("remove-override", "--email", mail, "--inbound-id", str(iid))
                removed.append("override")
            if state["own_rule"]:
                self.cli_strict("disable", "--email", mail, "--inbound-id", str(iid))
                removed.append("rule")
        return {"email": mail, "inbound_id": iid, "removed": removed}

    # -- bulk helpers
    def bulk(self, items: Iterable[Any], fn) -> Dict[str, Any]:
        ok, failed = [], []
        try:
            for item in items:
                try:
                    ok.append(fn(item))
                except FactorError as exc:
                    failed.append({"item": item, "error": exc.message})
        finally:
            self.reader.invalidate()
        result: Dict[str, Any] = {"ok": len(ok), "failed": failed}
        warnings = [w for done in ok if isinstance(done, dict) for w in done.get("warnings") or []]
        if warnings:
            result["warnings"] = warnings
        return result

    # -- global actions
    @_invalidates
    def clear_all(self) -> Dict[str, Any]:
        """Remove every factor: all rules, scopes and overrides."""
        with self._lock:
            self.tick()
            res = self.cli("disable-all")
            if not res.ok and "not found" not in (res.err + res.out).lower():
                raise FactorError(friendly_error(res.err, res.out), 422)
            removed_overrides, warnings = 0, []
            for email, iid in self.reader.active_override_targets():
                r = self.cli("remove-override", "--email", email, "--inbound-id", str(iid))
                if r.ok:
                    removed_overrides += 1
                else:
                    warnings.append("{}: {}".format(email, friendly_error(r.err, r.out)))
        return {"overrides_removed": removed_overrides, "warnings": warnings}

    @_invalidates
    def disable_factor(self) -> Dict[str, Any]:
        """Master switch off: pause every rule and stop the daemon."""
        with self._lock:
            self.tick()
            res = self.cli("pause-all")
            if not res.ok and "not found" not in (res.err + res.out).lower():
                raise FactorError(friendly_error(res.err, res.out), 422)
            stop = self._systemctl("disable", "--now", settings.FACTOR_SERVICE)
        return {"service_stopped": stop.ok or stop.rc == 127, "detail": (stop.err or "").strip()}

    @_invalidates
    def enable_factor(self) -> Dict[str, Any]:
        """Master switch on: start the daemon and resume paused rules from current counters."""
        with self._lock:
            self._ensure_unit()
            start = self._systemctl("enable", "--now", settings.FACTOR_SERVICE)
            if not start.ok and start.rc != 127:
                raise FactorError(tr("راه‌اندازی سرویس ناموفق بود: {}", (start.err or start.out).strip()), 500)
            res = self.cli("resume-all")
            if not res.ok and "not found" not in (res.err + res.out).lower():
                raise FactorError(friendly_error(res.err, res.out), 422)
        return {"service_started": start.ok or start.rc == 127}

    @_invalidates
    def purge(self, remove_service: bool = True) -> Dict[str, Any]:
        """Stop the daemon and drop every ``xui_factor_*`` table from the panel database."""
        with self._lock:
            summary: Dict[str, Any] = {"dropped": [], "service_removed": False, "backup": ""}
            conn_ro = connect_ro()
            conn_ro.close()  # validates backend/path early
            from . import backup as backup_mod
            try:
                summary["backup"] = backup_mod.create_backup(self, history=False, tag="pre-purge")["path"]
            except FactorError:
                pass  # no factor tables yet: nothing worth saving
            self._systemctl("disable", "--now", settings.FACTOR_SERVICE)
            if remove_service:
                try:
                    if os.path.exists(settings.FACTOR_UNIT_PATH):
                        os.remove(settings.FACTOR_UNIT_PATH)
                        summary["service_removed"] = True
                except OSError as exc:
                    raise FactorError(tr("حذف فایل سرویس ناموفق بود: {}", exc), 500)
                self._systemctl("daemon-reload")
            summary["dropped"] = self._drop_tables()
        return summary

    @staticmethod
    def _drop_tables() -> List[str]:
        conn = sqlite3.connect(database_path(), timeout=30, isolation_level=None)
        dropped: List[str] = []
        try:
            conn.execute("PRAGMA busy_timeout = 30000")
            conn.execute("BEGIN IMMEDIATE")
            try:
                existing = [r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'xui\\_factor\\_%' ESCAPE '\\'")]
                for name in existing:
                    if not re.match(r"^xui_factor_[a-z_]+$", name):
                        continue  # never interpolate an unexpected identifier
                    conn.execute('DROP TABLE IF EXISTS "{}"'.format(name))
                    dropped.append(name)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        except sqlite3.Error as exc:
            raise FactorError(tr("حذف جدول‌ها ناموفق بود: {}", exc), 500)
        finally:
            conn.close()
        return dropped

    # -- web panel removal
    def schedule_uninstall(self, mode: str) -> Dict[str, Any]:
        """Hand the removal to a detached process: it must outlive (and stop) this very panel.

        ``web``  removes only the web panel; the xui-factor service keeps working.
        ``all``  also drops the factor records, removes the service and the binary."""
        if mode not in ("web", "all"):
            raise FactorError(tr("حالت حذف نامعتبر است."))
        self._spawn_manager(["uninstall", "--yes", "--all" if mode == "all" else "--web-only", "--delay", "3"], "xfp-uninstall")
        return {"mode": mode, "scheduled": True}

    def _spawn_manager(self, args: List[str], unit: str) -> None:
        """Run ``xfp <args>`` detached: it must outlive (and may restart) this very panel."""
        manager = settings.MANAGER_BIN
        if not os.path.isfile(manager):
            raise FactorError(tr("اسکریپت مدیریت xfp پیدا نشد: {}", manager), 500)
        cmd = [manager] + args
        if shutil.which("systemd-run"):
            cmd = ["systemd-run", "--unit={}-{}".format(unit, os.getpid()), "--collect", "--no-block"] + cmd
        try:
            subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True, close_fds=True)
        except OSError as exc:
            raise FactorError(tr("شروع فرایند حذف ناموفق بود: {}", exc), 500)

    def schedule_update(self, tag: str) -> Dict[str, Any]:
        from . import update
        if not update.valid_tag(tag):
            raise FactorError(tr("نسخه‌ی نامعتبر."))
        self._spawn_manager(["update", "--yes", "--tag", tag, "--delay", "3"], "xfp-update")
        return {"scheduled": True, "tag": tag}

    PRUNABLE_EVENTS = ("scope_auto_enroll_skipped",)

    def prune_events(self, event_type: str = "scope_auto_enroll_skipped") -> Dict[str, Any]:
        """Delete repeated audit events in small batches (never holds the database lock for long)."""
        if event_type not in self.PRUNABLE_EVENTS:
            raise FactorError(tr("نوع رویداد مجاز نیست."))
        if detect_backend() != "sqlite":
            raise FactorError(tr("پنل وب فعلاً فقط از دیتابیس SQLite پشتیبانی می‌کند (دستورات CLI برای PostgreSQL کار می‌کنند)."), 501)
        deleted = 0
        conn = sqlite3.connect(database_path(), timeout=30, isolation_level=None)
        try:
            conn.execute("PRAGMA busy_timeout = 30000")
            if "xui_factor_events" not in table_names(conn):
                return {"deleted": 0}
            for _ in range(200):  # at most ~4 million rows per call
                cur = conn.execute("DELETE FROM xui_factor_events WHERE id IN "
                                   "(SELECT id FROM xui_factor_events WHERE event_type = ? LIMIT 20000)", (event_type,))
                deleted += cur.rowcount
                if cur.rowcount < 20000:
                    break
                time.sleep(0.15)  # let 3x-ui write in between
        except sqlite3.Error as exc:
            raise FactorError(tr("حذف جدول‌ها ناموفق بود: {}", exc), 500)
        finally:
            conn.close()
            self.reader.invalidate()
        return {"deleted": deleted}

    # -- master / node role
    _DOCTOR_FIELD = re.compile(r"^\s*(role|nodes|factoring)\s*[:=]?\s+(.+?)\s*$", re.I | re.M)

    def node_info(self) -> Dict[str, Any]:
        """Panel role reported by the engine (standalone / master / node) and the node-factoring switch."""
        def compute() -> Dict[str, Any]:
            fields: Dict[str, str] = {}
            res = self.cli("doctor", timeout=30)
            for key, value in self._DOCTOR_FIELD.findall(res.out + "\n" + res.err):
                fields.setdefault(key.lower(), value)
            role = fields.get("role", "").split()[0].lower() if fields.get("role") else "unknown"
            if role not in ("standalone", "master", "node"):
                role = "unknown"
            try:
                nodes = int(fields.get("nodes", "0").split()[0])
            except ValueError:
                nodes = 0
            return {"role": role, "nodes": nodes,
                    "factor_on_managed_node": bool(_factor_config().get("factor_on_managed_node", False))}
        return self.reader._cached("node-info", 20.0, compute)

    def set_node_factoring(self, enabled: Any) -> Dict[str, Any]:
        """Switch ``factor_on_managed_node`` in the engine config and restart the service so it takes effect."""
        if not isinstance(enabled, bool):
            raise FactorError(tr("مقدار نامعتبر است."))
        role = self.node_info().get("role")
        if enabled and role != "node":
            raise FactorError(tr("فعال‌سازی ضریب روی پنل اصلی مجاز نیست؛ در ساختار Master/Node فاکتور فقط روی Master اجرا شود."), 409)
        path = settings.FACTOR_CONFIG_PATH
        with self._lock:
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
            except OSError:
                raise FactorError(tr("فایل تنظیمات فاکتور پیدا نشد: {}", path), 500)
            except ValueError:
                raise FactorError(tr("فایل تنظیمات فاکتور خراب است: {}", path), 500)
            if not isinstance(data, dict):
                raise FactorError(tr("فایل تنظیمات فاکتور خراب است: {}", path), 500)
            changed = bool(data.get("factor_on_managed_node", False)) != enabled
            if changed:
                data["factor_on_managed_node"] = enabled
                self._write_config(path, data)
            restarted = False
            if changed and self.service_status()["active"] == "active":
                restarted = self._systemctl("restart", settings.FACTOR_SERVICE).ok
            self.reader.invalidate()
        info = dict(self.node_info())
        info.update({"changed": changed, "restarted": restarted})
        return info

    # -- multi-inbound conflict policy
    MULTI_INBOUND_POLICIES = ("skip", "min", "max", "legacy_owner")

    def multi_inbound_policy_status(self) -> Dict[str, Any]:
        """Return the engine's configured policy, defaulting to XuiFactor's documented skip."""
        cfg = _factor_config()
        policy = str(cfg.get("multi_inbound_policy", "skip")).strip().lower()
        return {
            "policy": policy,
            "valid": policy in self.MULTI_INBOUND_POLICIES,
            "allowed": list(self.MULTI_INBOUND_POLICIES),
            "default": "skip",
        }

    def set_multi_inbound_policy(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """Safely update multi_inbound_policy and restart only the factor sidecar.

        This setting changes the engine's conflict resolution for a client attached
        to multiple inbounds with different effective factors on the same host.
        min/max select one factor for aggregated host traffic; legacy_owner restores
        deterministic v0.6 first-scope ownership. Exact per-inbound attribution uses
        the optional local Xray gRPC shim instead.
        """
        policy = body.get("policy") if isinstance(body, dict) else None
        if not isinstance(policy, str):
            raise FactorError(tr("سیاست تداخل چند اینباند نامعتبر است؛ یکی از گزینه‌های مجاز را انتخاب کنید."))
        policy = policy.strip().lower()
        if policy not in self.MULTI_INBOUND_POLICIES:
            raise FactorError(tr("سیاست تداخل چند اینباند نامعتبر است؛ یکی از گزینه‌های مجاز را انتخاب کنید."))

        path = settings.FACTOR_CONFIG_PATH
        with self._lock:
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    previous = json.load(fh)
            except OSError:
                raise FactorError(tr("فایل تنظیمات فاکتور پیدا نشد: {}", path), 500)
            except ValueError:
                raise FactorError(tr("فایل تنظیمات فاکتور خراب است: {}", path), 500)
            if not isinstance(previous, dict):
                raise FactorError(tr("فایل تنظیمات فاکتور خراب است: {}", path), 500)

            old_policy = str(previous.get("multi_inbound_policy", "skip")).strip().lower()
            changed = old_policy != policy
            restarted = False
            if changed:
                updated = dict(previous)
                updated["multi_inbound_policy"] = policy
                self._write_config(path, updated)
                if self.service_status().get("active") == "active":
                    restart = self._systemctl("restart", settings.FACTOR_SERVICE)
                    if not restart.ok:
                        # Restore the entire previous config and attempt to resume it.
                        self._write_config(path, previous)
                        rollback = self._systemctl("restart", settings.FACTOR_SERVICE)
                        detail = (restart.err or restart.out or "systemctl restart failed").strip()
                        if not rollback.ok:
                            detail += "; rollback restart also failed"
                        raise FactorError(tr("اعمال سیاست ناموفق بود؛ تنظیمات قبلی بازیابی شد: {}", detail), 500)
                    restarted = True
            self.reader.invalidate()

        result = self.multi_inbound_policy_status()
        result.update({"changed": changed, "restarted": restarted})
        return result

    # -- factor storage and audit retention
    STORAGE_POLL_INTERVALS = ("5s", "10s", "15s", "30s")
    STORAGE_AUDIT_RETENTIONS = ("6h", "12h", "24h", "3d", "7d", "30d")

    def factor_storage_status(self, include_metrics: bool = False) -> Dict[str, Any]:
        """Return current engine settings and cheap file sizes; scan audit rows only on request."""
        cfg = _factor_config()
        result: Dict[str, Any] = {
            "poll_interval": str(cfg.get("poll_interval", "5s")),
            "audit_retention": str(cfg.get("audit_retention", "30d")),
            "auto_cleanup": bool(cfg.get("auto_cleanup", False)),
            "db_main_bytes": 0,
            "db_wal_bytes": 0,
            "db_shm_bytes": 0,
            "db_total_bytes": 0,
            "events_total": 0,
            "traffic_applied_events": 0,
            "events_bytes": None,
            "oldest_event": None,
            "newest_event": None,
            "metrics_available": False,
        }
        if detect_backend() != "sqlite":
            return result
        path = database_path()
        for suffix, key in (("", "db_main_bytes"), ("-wal", "db_wal_bytes"), ("-shm", "db_shm_bytes")):
            try:
                result[key] = os.path.getsize(path + suffix)
            except OSError:
                result[key] = 0
        result["db_total_bytes"] = sum(result[k] for k in ("db_main_bytes", "db_wal_bytes", "db_shm_bytes"))
        if not include_metrics:
            return result
        conn = connect_ro()
        try:
            conn.execute("PRAGMA busy_timeout = 3000")
            if "xui_factor_events" in table_names(conn):
                row = conn.execute(
                    "SELECT COUNT(*), "
                    "COALESCE(SUM(CASE WHEN event_type='traffic_applied' THEN 1 ELSE 0 END),0), "
                    "MIN(created_at), MAX(created_at) FROM xui_factor_events"
                ).fetchone()
                result["events_total"] = int(row[0] or 0)
                result["traffic_applied_events"] = int(row[1] or 0)
                result["oldest_event"] = int(row[2]) if row[2] is not None else None
                result["newest_event"] = int(row[3]) if row[3] is not None else None
                try:
                    size = conn.execute(
                        "SELECT COALESCE(SUM(pgsize),0) FROM dbstat WHERE name='xui_factor_events'"
                    ).fetchone()[0]
                    result["events_bytes"] = int(size or 0)
                except sqlite3.Error:
                    result["events_bytes"] = None
            result["metrics_available"] = True
        except sqlite3.Error as exc:
            raise FactorError(tr("خواندن آمار حجم دیتابیس ناموفق بود: {}", exc), 503)
        finally:
            conn.close()
        return result

    def set_factor_storage_settings(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """Safely tune polling and audit retention without touching factor rules or traffic counters."""
        poll = body.get("poll_interval") if isinstance(body, dict) else None
        retention = body.get("audit_retention") if isinstance(body, dict) else None
        if poll not in self.STORAGE_POLL_INTERVALS:
            raise FactorError(tr("فاصله بررسی نامعتبر است؛ یکی از گزینه‌های مجاز را انتخاب کنید."))
        if retention not in self.STORAGE_AUDIT_RETENTIONS:
            raise FactorError(tr("مدت نگهداری رویداد نامعتبر است؛ یکی از گزینه‌های مجاز را انتخاب کنید."))
        path = settings.FACTOR_CONFIG_PATH
        with self._lock:
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    previous = json.load(fh)
            except OSError:
                raise FactorError(tr("فایل تنظیمات فاکتور پیدا نشد: {}", path), 500)
            except ValueError:
                raise FactorError(tr("فایل تنظیمات فاکتور خراب است: {}", path), 500)
            if not isinstance(previous, dict):
                raise FactorError(tr("فایل تنظیمات فاکتور خراب است: {}", path), 500)
            updated = dict(previous)
            updated["poll_interval"] = poll
            updated["audit_retention"] = retention
            # Cleanup must stay enabled for bounded metadata retention.
            updated["auto_cleanup"] = True
            changed = updated != previous
            restarted = False
            if changed:
                self._write_config(path, updated)
                if self.service_status().get("active") == "active":
                    restart = self._systemctl("restart", settings.FACTOR_SERVICE)
                    if not restart.ok:
                        # Restore the exact previous config and try to resume its service.
                        self._write_config(path, previous)
                        rollback = self._systemctl("restart", settings.FACTOR_SERVICE)
                        detail = (restart.err or restart.out or "systemctl restart failed").strip()
                        if not rollback.ok:
                            detail += "; rollback restart also failed"
                        raise FactorError(tr("اعمال تنظیمات ناموفق بود؛ تنظیمات قبلی بازیابی شد: {}", detail), 500)
                    restarted = True
            self.reader.invalidate()
        info = self.factor_storage_status()
        info.update({"changed": changed, "restarted": restarted})
        return info

    @staticmethod
    def _write_config(path: str, data: Dict[str, Any]) -> None:
        """Atomic rewrite that keeps the owner and the strict file mode (the config can hold a DB password)."""
        try:
            st = os.stat(path)
            mode, uid, gid = st.st_mode & 0o777, st.st_uid, st.st_gid
        except OSError:
            mode, uid, gid = 0o600, None, None
        tmp = "{}.tmp-{}".format(path, os.getpid())
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2)
                fh.write("\n")
            os.chmod(tmp, mode)
            if uid is not None and hasattr(os, "chown"):
                try:
                    os.chown(tmp, uid, gid)
                except OSError:
                    pass
            os.replace(tmp, path)
        except OSError as exc:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise FactorError(tr("نوشتن فایل تنظیمات ناموفق بود: {}", exc), 500)

    # -- diagnostics
    def doctor(self) -> str:
        res = self.cli("doctor")
        return (res.out + res.err).strip()

    def backup(self) -> str:
        return self.cli_strict("backup").out.strip()

    def cleanup(self, dry_run: bool = True) -> str:
        args = ["cleanup"] + (["--dry-run"] if dry_run else [])
        return self.cli_strict(*args).out.strip()
