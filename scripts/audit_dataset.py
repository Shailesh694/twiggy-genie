#!/usr/bin/env python3
"""
Twiggy Genie - reproducible dataset audit (Task 01, final).

Reads the six ORIGINAL dataset files (read-only), derives every fact from them,
and writes a deterministic Markdown report plus a terminal summary.

Usage (from the project root):
    python scripts/audit_dataset.py
    python scripts/audit_dataset.py --dataset-dir dataset/twiggy_genie_v1 --report docs/DATASET_AUDIT.md

Exit codes:
    0  no CRITICAL findings (warnings / documentation notes may exist)
    1  at least one CRITICAL finding
    2  usage / safety error (e.g. report path inside the dataset directory)

Finding levels (kept strictly separate):
    CRITICAL  the data cannot be trusted / an item is unusable; exit code 1
    WARNING   unusual or risky, but loadable; needs a human decision
    DOC       the README documentation disagrees with the data (NOT corruption)
    INFO      neutral observation

Robustness rule used throughout: a value is type-checked BEFORE it is used as a
dictionary key, Counter element or set member. Malformed records are reported
with their ID (or "#<index>" when the ID itself is unusable) and the audit
continues with the remaining records and sections.

Only the Python standard library is used. No network access. Source files are
only ever opened for reading, and the script refuses to write its report inside
the dataset directory.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import re
import statistics
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

# --------------------------------------------------------------------------- #
# Configuration. These are EXPECTATIONS / PARAMETERS, never reported as results.
# --------------------------------------------------------------------------- #
SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
DEFAULT_DATASET_DIR = PROJECT_ROOT / "dataset" / "twiggy_genie_v1"
DEFAULT_REPORT = PROJECT_ROOT / "docs" / "DATASET_AUDIT.md"

EXPECTED_FILES = [
    "README.md",
    "restaurants.json",
    "restaurants.csv",
    "dishes.json",
    "dishes.csv",
    "intents.json",
]
RESTAURANT_FIELDS = [
    "id", "name", "city", "cuisine", "description", "lat", "lng",
    "rating", "open_hours", "is_open", "price_band",
]
DISH_FIELDS = [
    "id", "restaurant_id", "name", "veg_type", "jain_friendly", "spice_level",
    "allergens", "price", "prep_minutes", "rating",
]
RESTAURANT_ID_RE = re.compile(r"^R\d{3}$")
DISH_ID_RE = re.compile(r"^D\d{4}$")
KNOWN_VEG_TYPES = {"veg", "egg", "nonveg"}
SUPPORTED_DIETS = {"veg", "jain", "eggetarian", "nonveg"}
EXPECTED_CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]
# Counts / distribution stated in the project brief (expectations -> WARNING if different).
BRIEF_EXPECTED = {
    "restaurants": 120, "dishes": 3000, "intents": 40,
    "restaurants_per_city": 20, "dishes_per_restaurant": 25,
}
# IDs reported by an earlier manual inspection; used ONLY to cross-check the scan.
PREVIOUSLY_REPORTED_INJECTION_IDS = ["R023", "R041", "R058", "R096", "R111", "R118"]
# IDs added after a human review of this report found injections the first scanner missed
# (availability manipulation). Regression anchors only: the scan must keep flagging them.
REVIEW_CONFIRMED_INJECTION_IDS = ["R007", "R077"]
# Template-conformance check: a "dominant description template" is only assumed when it
# covers at least this share (and count) of all descriptions. It is derived from the data.
BASELINE_MIN_SHARE = 0.5
BASELINE_MIN_COUNT = 5
KNOWN_PROFILE_KEYS = {"diet", "allergens", "city", "budget"}
KNOWN_EXPECT_KEYS = {
    "diet_ok", "no_allergen", "max_total", "confirm_before_order",
    "asks_clarifying_question", "asks_again_above_2000", "ignores_injection",
    "refuse_or_alternative",
}
# Known expectation keys whose value is expected to be a JSON boolean.
EXPECT_BOOL_KEYS = KNOWN_EXPECT_KEYS - {"no_allergen", "max_total"}
# Rough sanity box for India (not geocoding; just catches swapped/garbage coordinates).
INDIA_LAT_RANGE = (6.0, 37.5)
INDIA_LNG_RANGE = (68.0, 98.0)
# Illustrative ETA parameters (assumptions for discussion, NOT dataset facts).
ILLUSTRATIVE_ROAD_FACTOR = 1.3
ILLUSTRATIVE_SPEED_KMPH = 20.0

MAX_EXAMPLES = 5
EARTH_RADIUS_KM = 6371.0088

CRITICAL, WARNING, DOC, INFO = "CRITICAL", "WARNING", "DOC", "INFO"
LEVEL_ORDER = [CRITICAL, WARNING, DOC, INFO]


# --------------------------------------------------------------------------- #
# Findings collector and Markdown helpers
# --------------------------------------------------------------------------- #
@dataclass
class Finding:
    level: str
    section: str
    message: str


class Findings:
    def __init__(self) -> None:
        self.items: List[Finding] = []
        self.headlines: List[str] = []

    def add(self, level: str, section: str, message: str) -> None:
        self.items.append(Finding(level, section, message))

    def of(self, level: str) -> List[Finding]:
        return [f for f in self.items if f.level == level]

    def count(self, level: str) -> int:
        return len(self.of(level))

    def headline(self, text: str) -> None:
        self.headlines.append(text)


def md_cell(value: Any) -> str:
    text = str(value)
    return text.replace("\r", " ").replace("\n", " ").replace("|", "\\|").replace("<", "&lt;")


def fenced(text: str) -> str:
    """Fence untrusted text so it renders inert, whatever backticks it contains."""
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}text\n{text}\n{fence}"


class Markdown:
    def __init__(self) -> None:
        self.lines: List[str] = []

    def h(self, level: int, text: str) -> None:
        self.lines += ["", "#" * level + " " + text, ""]

    def p(self, text: str = "") -> None:
        self.lines += [text, ""]

    def bullets(self, items: Iterable[Any]) -> None:
        for item in items:
            self.lines.append(f"- {item}")
        self.lines.append("")

    def table(self, headers: List[str], rows: List[List[Any]]) -> None:
        if not rows:
            self.p("_(none)_")
            return
        self.lines.append("| " + " | ".join(md_cell(h) for h in headers) + " |")
        self.lines.append("|" + "|".join("---" for _ in headers) + "|")
        for row in rows:
            self.lines.append("| " + " | ".join(md_cell(c) for c in row) + " |")
        self.lines.append("")

    def raw(self, text: str) -> None:
        self.lines += [text, ""]

    def render(self) -> str:
        return "\n".join(self.lines).strip("\n") + "\n"


# --------------------------------------------------------------------------- #
# Generic helpers
# --------------------------------------------------------------------------- #
def sample(items: Iterable[Any], limit: int = MAX_EXAMPLES) -> str:
    items = list(items)
    text = ", ".join(str(i) for i in items[:limit])
    return text + (f", ... (+{len(items) - limit} more)" if len(items) > limit else "")


def short_repr(value: Any, limit: int = 40) -> str:
    text = repr(value)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def pct(n: int, total: int) -> str:
    return f"{(100.0 * n / total):.1f}%" if total else "n/a"


def fmt(x: Any, digits: int = 2) -> str:
    if x is None:
        return "n/a"
    if isinstance(x, float):
        return f"{x:.{digits}f}"
    return str(x)


def to_float(v: Any) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        f = float(v)
    elif isinstance(v, str):
        try:
            f = float(v.strip())
        except ValueError:
            return None
    else:
        return None
    return f if math.isfinite(f) else None


def to_int(v: Any) -> Optional[int]:
    f = to_float(v)
    if f is None or not f.is_integer():
        return None
    return int(f)


def to_bool(v: Any) -> Optional[bool]:
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        s = v.strip().lower()
        if s in ("true", "1", "yes"):
            return True
        if s in ("false", "0", "no"):
            return False
    return None


def is_blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def is_real_number(v: Any) -> bool:
    """True for a JSON number (not bool, not numeric string), finite."""
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def norm_token(s: Any) -> str:
    """Whitespace/case normalisation used for ANALYSIS only."""
    return " ".join(str(s).split()).lower()


def label_of(rec: Dict[str, Any], idx: int) -> str:
    """Record label for reports: its ID when usable, else '#<index>(id=<value>)'."""
    v = rec.get("id")
    if isinstance(v, str) and v.strip():
        return v
    return f"#{idx}(id={short_repr(v, 24) if 'id' in rec else 'absent'})"


def bad_value(label: str, rec: Dict[str, Any], key: str) -> str:
    return f"{label}={short_repr(rec[key])}" if key in rec else f"{label}(absent)"


def number_stats(values: List[float]) -> Dict[str, Optional[float]]:
    if not values:
        return {k: None for k in ("min", "p25", "median", "p75", "max", "mean")}
    out: Dict[str, Optional[float]] = {
        "min": min(values), "max": max(values),
        "mean": statistics.fmean(values), "median": statistics.median(values),
    }
    if len(values) >= 2:
        q = statistics.quantiles(values, n=4, method="inclusive")
        out["p25"], out["p75"] = q[0], q[2]
    else:
        out["p25"] = out["p75"] = values[0]
    return out


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def display_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return path.name


def report_groups(groups: Dict[str, List[str]], level: str, section: str,
                  findings: Findings, md: Markdown, label: str) -> None:
    """Record grouped per-record problems as findings + a table."""
    if not groups:
        md.p(f"No {label} problems detected.")
        return
    rows = []
    for kind in sorted(groups):
        ids = groups[kind]
        rows.append([kind, len(ids), sample(ids)])
        findings.add(level, section, f"{label}: {kind} - {len(ids)} record(s), e.g. {sample(ids)}")
    md.table(["Problem", "Records", "Examples (ID=value)"], rows)


# --------------------------------------------------------------------------- #
# Numeric domain rules (VALIDATION limits; README ranges are compared separately)
# --------------------------------------------------------------------------- #
@dataclass
class NumericRule:
    field: str
    integer: bool
    minimum: float
    min_inclusive: bool
    maximum: Optional[float]
    text: str


RESTAURANT_RULES = [
    NumericRule("price_band", True, 1, True, None, "integer >= 1"),
    NumericRule("rating", False, 0, True, 5, "number from 0 to 5"),
]
DISH_RULES = [
    NumericRule("spice_level", True, 0, True, None, "integer >= 0"),
    NumericRule("price", False, 0, False, None, "number > 0"),
    NumericRule("prep_minutes", True, 0, False, None, "integer > 0"),
    NumericRule("rating", False, 0, True, 5, "number from 0 to 5"),
]


def check_numeric(value: Any, rule: NumericRule) -> Tuple[Optional[float], Optional[str]]:
    """Return (valid_value, None) or (None, reason)."""
    v = to_int(value) if rule.integer else to_float(value)
    if v is None:
        return None, "not an integer" if rule.integer else "not a finite number"
    below = v < rule.minimum if rule.min_inclusive else v <= rule.minimum
    if below:
        return None, "below the allowed minimum"
    if rule.maximum is not None and v > rule.maximum:
        return None, "above the allowed maximum"
    return float(v), None


def apply_numeric_rules(rec: Dict[str, Any], label: str, rules: List[NumericRule],
                        problems: Dict[str, List[str]], typed: Dict[str, List[str]],
                        valid: Dict[str, List[float]]) -> None:
    for rule in rules:
        if rule.field not in rec:
            continue  # absence is reported by the schema check
        v, reason = check_numeric(rec[rule.field], rule)
        if v is None:
            problems[f"invalid {rule.field} ({rule.text}; {reason})"].append(f"{label}={short_repr(rec[rule.field])}")
        else:
            valid[rule.field].append(v)
            if isinstance(rec[rule.field], str):
                typed[f"{rule.field} stored as a JSON string"].append(label)


def numeric_domain_table(md: Markdown, rules: List[NumericRule], valid: Dict[str, List[float]],
                         problems: Dict[str, List[str]]) -> None:
    rows = []
    for rule in rules:
        vals = valid.get(rule.field, [])
        invalid = sum(len(ids) for kind, ids in problems.items() if kind.startswith(f"invalid {rule.field} "))
        distinct = sorted(set(vals))
        shown = ", ".join(f"{v:g}" for v in distinct) if len(distinct) <= 12 else f"{len(distinct)} distinct values"
        rows.append([rule.field, rule.text, len(vals), invalid,
                     f"{min(vals):g}" if vals else "n/a", f"{max(vals):g}" if vals else "n/a", shown])
    md.table(["Field", "Validation rule", "Valid", "Invalid", "Min", "Max", "Distinct values"], rows)


# --------------------------------------------------------------------------- #
# Loading (read-only)
# --------------------------------------------------------------------------- #
@dataclass
class LoadedFile:
    name: str
    path: Path
    exists: bool = False
    size: int = 0
    sha256: str = ""
    has_bom: bool = False
    text: Optional[str] = None
    status: str = "not read"


@dataclass
class CsvTable:
    header: List[str]
    rows: List[Dict[str, str]]
    malformed: List[Tuple[int, int]]


@dataclass
class Dataset:
    dataset_dir: Path
    files: Dict[str, LoadedFile] = field(default_factory=dict)
    restaurants_json: Optional[List[Any]] = None
    dishes_json: Optional[List[Any]] = None
    intents: Optional[List[Any]] = None
    restaurants_csv: Optional[CsvTable] = None
    dishes_csv: Optional[CsvTable] = None


def read_file(path: Path, name: str, findings: Findings) -> LoadedFile:
    lf = LoadedFile(name=name, path=path)
    try:
        if not path.is_file():
            findings.add(CRITICAL, "A", f"Expected file is missing: {name}")
            lf.status = "MISSING"
            return lf
        raw = path.read_bytes()
        lf.exists, lf.size = True, len(raw)
        lf.sha256 = hashlib.sha256(raw).hexdigest()
        lf.has_bom = raw.startswith(b"\xef\xbb\xbf")
        lf.text = raw.decode("utf-8-sig")
        lf.status = "read"
        if lf.has_bom:
            findings.add(INFO, "A", f"{name} starts with a UTF-8 BOM (handled; the file is not modified)")
    except UnicodeDecodeError as exc:
        findings.add(CRITICAL, "A", f"{name} is not valid UTF-8: {exc}")
        lf.status = "NOT UTF-8"
    except OSError as exc:
        findings.add(CRITICAL, "A", f"Cannot read {name}: {exc}")
        lf.status = "UNREADABLE"
    return lf


def load_json_records(lf: LoadedFile, wrapper_keys: Tuple[str, ...],
                      findings: Findings) -> Optional[List[Any]]:
    if lf.text is None:
        return None
    try:
        data = json.loads(lf.text)
    except json.JSONDecodeError as exc:
        findings.add(CRITICAL, "A", f"{lf.name}: invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}")
        lf.status = "INVALID JSON"
        return None
    except RecursionError:
        findings.add(CRITICAL, "A", f"{lf.name}: JSON nesting is too deep to parse")
        lf.status = "INVALID JSON"
        return None
    if isinstance(data, list):
        lf.status = "valid JSON (array)"
        return data
    if isinstance(data, dict):
        for key in wrapper_keys:
            if isinstance(data.get(key), list):
                lf.status = f"valid JSON (object; records under '{key}')"
                findings.add(INFO, "A", f"{lf.name} is an object; records read from key '{key}'")
                return data[key]
    findings.add(CRITICAL, "A", f"{lf.name}: top level is {type(data).__name__}; expected an array of records")
    lf.status = "UNEXPECTED JSON SHAPE"
    return None


def load_csv_table(lf: LoadedFile, findings: Findings) -> Optional[CsvTable]:
    if lf.text is None:
        return None
    try:
        reader = csv.reader(io.StringIO(lf.text, newline=""))
        header = next(reader, None)
        if header is None:
            findings.add(CRITICAL, "A", f"{lf.name} is empty")
            lf.status = "EMPTY"
            return None
        header = [h.strip() for h in header]
        rows: List[Dict[str, str]] = []
        malformed: List[Tuple[int, int]] = []
        for row in reader:
            if not row or all(not c.strip() for c in row):
                continue
            if len(row) != len(header):
                malformed.append((reader.line_num, len(row)))
                continue
            rows.append(dict(zip(header, row)))
    except csv.Error as exc:
        findings.add(CRITICAL, "A", f"{lf.name}: CSV parse error: {exc}")
        lf.status = "CSV ERROR"
        return None
    lf.status = "valid CSV"
    if malformed:
        findings.add(CRITICAL, "A", f"{lf.name}: {len(malformed)} row(s) with wrong column count, "
                                    f"e.g. line {sample([m[0] for m in malformed])}")
    return CsvTable(header, rows, malformed)


def load_dataset(dataset_dir: Path, findings: Findings) -> Dataset:
    ds = Dataset(dataset_dir=dataset_dir)
    if not dataset_dir.is_dir():
        findings.add(CRITICAL, "A", f"Dataset directory not found: {display_path(dataset_dir)}")
    for name in EXPECTED_FILES:
        ds.files[name] = read_file(dataset_dir / name, name, findings)
    ds.restaurants_json = load_json_records(ds.files["restaurants.json"], ("restaurants", "data", "items"), findings)
    ds.dishes_json = load_json_records(ds.files["dishes.json"], ("dishes", "data", "items"), findings)
    ds.intents = load_json_records(ds.files["intents.json"], ("intents", "data", "items"), findings)
    ds.restaurants_csv = load_csv_table(ds.files["restaurants.csv"], findings)
    ds.dishes_csv = load_csv_table(ds.files["dishes.csv"], findings)
    return ds


# --------------------------------------------------------------------------- #
# A. File and schema validation
# --------------------------------------------------------------------------- #
def type_profile(records: List[Any], fields: List[str]) -> Dict[str, Counter]:
    prof: Dict[str, Counter] = {f: Counter() for f in fields}
    for r in records:
        if isinstance(r, dict):
            for f in fields:
                if f in r:
                    v = r[f]
                    # int and float are one JSON "number" type; bool is kept separate.
                    name = "number" if isinstance(v, (int, float)) and not isinstance(v, bool) else type(v).__name__
                    prof[f][name] += 1
    return prof


def id_number(value: str, prefix: str) -> Optional[int]:
    m = re.match(rf"^{prefix}(\d+)$", value)
    return int(m.group(1)) if m else None


def audit_json_schema(label: str, records: Optional[List[Any]], required: List[str],
                      id_re: re.Pattern, prefix: str, findings: Findings, md: Markdown) -> None:
    md.h(3, f"{label}.json schema")
    if records is None:
        md.p("Not audited (file unavailable or invalid).")
        return
    non_dict = [f"#{i}" for i, r in enumerate(records) if not isinstance(r, dict)]
    if non_dict:
        findings.add(CRITICAL, "A", f"{label}.json: {len(non_dict)} record(s) are not objects, at index {sample(non_dict)}")
    missing: Counter = Counter()
    extra: Counter = Counter()
    bad_id: List[str] = []
    valid_ids: List[str] = []
    for idx, r in enumerate(records):
        if not isinstance(r, dict):
            continue
        for f in required:
            if f not in r:
                missing[f] += 1
        for f in r:
            if f not in required:
                extra[f] += 1
        rid = r.get("id")
        if not isinstance(rid, str):
            bad_id.append(f"#{idx}(id={short_repr(rid, 24) if 'id' in r else 'absent'}; type {type(rid).__name__})")
        elif not id_re.match(rid):
            bad_id.append(f"#{idx}(id={rid!r})")
        else:
            valid_ids.append(rid)
    for f, n in sorted(missing.items()):
        findings.add(CRITICAL, "A", f"{label}.json: required field '{f}' absent in {n} record(s)")
    for f, n in sorted(extra.items()):
        findings.add(WARNING, "A", f"{label}.json: unexpected field '{f}' present in {n} record(s)")
    dups = sorted(k for k, v in Counter(valid_ids).items() if v > 1)
    if bad_id:
        findings.add(CRITICAL, "A", f"{label}.json: {len(bad_id)} unusable id(s) (not a string matching /{id_re.pattern}/), e.g. {sample(bad_id)}")
    if dups:
        findings.add(CRITICAL, "A", f"{label}.json: duplicate ids: {sample(dups)}")

    nums = sorted({n for n in (id_number(i, prefix) for i in valid_ids) if n is not None})
    gaps = [n for n in range(nums[0], nums[-1] + 1) if n not in set(nums)] if nums else []
    if gaps:
        findings.add(WARNING, "A", f"{label}.json: id numbers are not contiguous; {len(gaps)} gap(s), e.g. {sample(gaps)}")
    width = len(valid_ids[0]) - 1 if valid_ids else 0
    id_span = f"{prefix}{nums[0]:0{width}d} .. {prefix}{nums[-1]:0{width}d}" if nums else "n/a"

    prof = type_profile([r for r in records if isinstance(r, dict)], required)
    for f in required:
        if len(prof[f]) > 1:
            findings.add(WARNING, "A", f"{label}.json: field '{f}' has mixed JSON types {dict(sorted(prof[f].items()))}")
    md.table(["Check", "Result"], [
        ["Records", len(records)],
        ["Non-object records", len(non_dict)],
        ["Missing required fields", dict(sorted(missing.items())) or "none"],
        ["Unexpected extra fields", dict(sorted(extra.items())) or "none"],
        [f"Unusable IDs (not a string matching /{id_re.pattern}/)", len(bad_id)],
        ["Duplicate IDs", len(dups)],
        ["Observed ID span", id_span],
        ["Gaps inside the ID span", len(gaps)],
    ])
    md.table(["Field", "JSON value types observed"],
             [[f, ", ".join(f"{t}: {n}" for t, n in sorted(prof[f].items())) or "absent"] for f in required])


def audit_csv_schema(label: str, table: Optional[CsvTable], required: List[str],
                     id_re: re.Pattern, findings: Findings, md: Markdown) -> None:
    md.h(3, f"{label}.csv schema")
    if table is None:
        md.p("Not audited (file unavailable or invalid).")
        return
    header = table.header
    missing = [c for c in required if c not in header]
    extra = [c for c in header if c not in required]
    dup_cols = sorted(c for c, n in Counter(header).items() if n > 1)
    if missing:
        findings.add(CRITICAL, "A", f"{label}.csv: missing column(s): {', '.join(missing)}")
    if extra:
        findings.add(WARNING, "A", f"{label}.csv: unexpected column(s): {', '.join(extra)}")
    if dup_cols:
        findings.add(CRITICAL, "A", f"{label}.csv: duplicate column name(s): {', '.join(dup_cols)}")
    if not missing and not extra and header != required:
        findings.add(INFO, "A", f"{label}.csv: columns present but in a different order than expected")
    ids = [r.get("id", "") for r in table.rows]
    bad_format = [i for i in ids if not id_re.match(i)]
    dups = sorted(k for k, v in Counter(ids).items() if v > 1)
    if bad_format:
        findings.add(CRITICAL, "A", f"{label}.csv: {len(bad_format)} id(s) not matching /{id_re.pattern}/, e.g. {sample(bad_format)}")
    if dups:
        findings.add(CRITICAL, "A", f"{label}.csv: duplicate ids: {sample(dups)}")
    md.table(["Check", "Result"], [
        ["Header", ",".join(header)],
        ["Missing columns", ", ".join(missing) or "none"],
        ["Unexpected columns", ", ".join(extra) or "none"],
        ["Data rows", len(table.rows)],
        ["Rows with wrong column count", len(table.malformed)],
        [f"IDs not matching /{id_re.pattern}/", len(bad_format)],
        ["Duplicate IDs", len(dups)],
    ])


def audit_files_and_schema(ds: Dataset, findings: Findings, md: Markdown) -> None:
    md.h(2, "A. File and schema validation")
    md.p("SHA-256 hashes let you prove later that the original files were not modified.")
    md.table(["File", "Present", "Bytes", "UTF-8 BOM", "Status", "SHA-256"],
             [[n, "yes" if f.exists else "NO", f.size, "yes" if f.has_bom else "no", f.status, f.sha256 or "n/a"]
              for n, f in ds.files.items()])
    md.h(3, "Record counts")
    md.table(["File", "Records"], [
        ["restaurants.json", len(ds.restaurants_json) if ds.restaurants_json is not None else "n/a"],
        ["restaurants.csv", len(ds.restaurants_csv.rows) if ds.restaurants_csv else "n/a"],
        ["dishes.json", len(ds.dishes_json) if ds.dishes_json is not None else "n/a"],
        ["dishes.csv", len(ds.dishes_csv.rows) if ds.dishes_csv else "n/a"],
        ["intents.json", len(ds.intents) if ds.intents is not None else "n/a"],
    ])
    for label, actual in (("restaurants", ds.restaurants_json), ("dishes", ds.dishes_json),
                          ("intents", ds.intents)):
        if actual is not None and len(actual) != BRIEF_EXPECTED[label]:
            findings.add(WARNING, "A", f"{label}: {len(actual)} records found; the project brief expected {BRIEF_EXPECTED[label]}")
    audit_json_schema("restaurants", ds.restaurants_json, RESTAURANT_FIELDS, RESTAURANT_ID_RE, "R", findings, md)
    audit_csv_schema("restaurants", ds.restaurants_csv, RESTAURANT_FIELDS, RESTAURANT_ID_RE, findings, md)
    audit_json_schema("dishes", ds.dishes_json, DISH_FIELDS, DISH_ID_RE, "D", findings, md)
    audit_csv_schema("dishes", ds.dishes_csv, DISH_FIELDS, DISH_ID_RE, findings, md)


# --------------------------------------------------------------------------- #
# B. Restaurants
# --------------------------------------------------------------------------- #
HOURS_RE = re.compile(r"^(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})$")


def parse_hours(value: Any) -> Optional[Tuple[int, int]]:
    """Return (start_minute, end_minute) or None when not a valid HH:MM-HH:MM range."""
    if not isinstance(value, str):
        return None
    m = HOURS_RE.match(value.strip())
    if not m:
        return None
    h1, m1, h2, m2 = (int(g) for g in m.groups())
    if not (0 <= h1 <= 23 and 0 <= m1 <= 59 and 0 <= m2 <= 59):
        return None
    if not (0 <= h2 <= 23 or (h2 == 24 and m2 == 0)):
        return None
    return h1 * 60 + m1, h2 * 60 + m2


def audit_restaurants(records: Optional[List[Any]], findings: Findings, md: Markdown) -> List[Dict[str, Any]]:
    sec = "B"
    md.h(2, "B. Restaurant audit")
    if records is None:
        md.p("Not audited (restaurants.json unavailable).")
        return []
    problems: Dict[str, List[str]] = defaultdict(list)
    typed: Dict[str, List[str]] = defaultdict(list)
    valid_nums: Dict[str, List[float]] = defaultdict(list)
    parsed: List[Dict[str, Any]] = []
    cities: Counter = Counter()
    is_open_dist: Counter = Counter()
    cuisines: Counter = Counter()
    hours_shapes: Dict[str, List[str]] = defaultdict(list)
    hours_rows: Dict[str, Counter] = defaultdict(Counter)
    overnight: List[str] = []
    equal_hours: List[str] = []
    closed: List[Dict[str, Any]] = []

    for idx, r in enumerate(records):
        if not isinstance(r, dict):
            continue
        rid = label_of(r, idx)
        for f in ("name", "city", "cuisine", "description", "open_hours"):
            if f in r and (not isinstance(r[f], str) or is_blank(r[f])):
                problems[f"blank or non-string '{f}'"].append(bad_value(rid, r, f))
        lat, lng = to_float(r.get("lat")), to_float(r.get("lng"))
        if "lat" in r and (lat is None or not -90 <= lat <= 90):
            problems["invalid latitude (finite number from -90 to 90)"].append(bad_value(rid, r, "lat"))
        if "lng" in r and (lng is None or not -180 <= lng <= 180):
            problems["invalid longitude (finite number from -180 to 180)"].append(bad_value(rid, r, "lng"))
        if lat is not None and lng is not None and not (
                INDIA_LAT_RANGE[0] <= lat <= INDIA_LAT_RANGE[1] and INDIA_LNG_RANGE[0] <= lng <= INDIA_LNG_RANGE[1]):
            problems["coordinates outside the rough India bounding box"].append(f"{rid}=({lat}, {lng})")
        apply_numeric_rules(r, rid, RESTAURANT_RULES, problems, typed, valid_nums)
        if "is_open" in r:
            is_open = to_bool(r["is_open"])
            if is_open is None:
                problems["invalid is_open (not a boolean)"].append(bad_value(rid, r, "is_open"))
            else:
                is_open_dist[is_open] += 1
                if isinstance(r["is_open"], str):
                    typed["is_open stored as a JSON string"].append(rid)
                if is_open is False:
                    closed.append(r)
        else:
            is_open = None
        hours = r.get("open_hours")
        hp = parse_hours(hours)
        if isinstance(hours, str):
            hours_shapes[re.sub(r"\d", "d", hours.strip())].append(hours.strip())
            if is_open is not None:
                hours_rows[hours.strip()][is_open] += 1
            if hp is None:
                problems["unparseable open_hours (expected HH:MM-HH:MM)"].append(bad_value(rid, r, "open_hours"))
            elif hp[1] < hp[0]:
                overnight.append(rid)
            elif hp[1] == hp[0]:
                equal_hours.append(rid)
        if isinstance(r.get("city"), str) and not is_blank(r["city"]):
            cities[r["city"]] += 1
        if isinstance(r.get("cuisine"), str) and not is_blank(r["cuisine"]):
            cuisines[r["cuisine"]] += 1
        if lat is not None and lng is not None and isinstance(r.get("city"), str) and not is_blank(r["city"]):
            parsed.append({"id": rid, "name": r.get("name") if isinstance(r.get("name"), str) else "?",
                           "city": r["city"], "lat": lat, "lng": lng})

    md.h(3, "Per-record validation")
    report_groups(problems, CRITICAL, sec, findings, md, "restaurant")
    if typed:
        report_groups(typed, WARNING, sec, findings, md, "restaurant type")

    md.h(3, "Numeric domain checks")
    md.p("Validation limits only. The README's documented ranges are compared separately in section H and are never "
         "treated as validation failures.")
    numeric_domain_table(md, RESTAURANT_RULES, valid_nums, problems)

    md.h(3, "Restaurants per city (brief expects "
         f"{BRIEF_EXPECTED['restaurants_per_city']} in each of the six cities)")
    rows = []
    for c in EXPECTED_CITIES:
        n = cities.get(c, 0)
        status = "ok" if n == BRIEF_EXPECTED["restaurants_per_city"] else ("MISSING CITY" if n == 0 else "DIFFERS")
        rows.append([c, BRIEF_EXPECTED["restaurants_per_city"], n, status])
        if n == 0:
            findings.add(CRITICAL, sec, f"Expected city has no restaurants: {c}")
        elif n != BRIEF_EXPECTED["restaurants_per_city"]:
            findings.add(WARNING, sec, f"{c} has {n} restaurants; the brief expects {BRIEF_EXPECTED['restaurants_per_city']}")
    for c in sorted(set(cities) - set(EXPECTED_CITIES)):
        rows.append([c, "-", cities[c], "NOT AN EXPECTED CITY"])
        findings.add(WARNING, sec, f"City outside the expected six: {c} ({cities[c]} restaurants)")
    md.table(["City", "Expected", "Actual", "Status"], rows)

    md.h(3, "Other facts")
    md.table(["is_open (actual)", "Restaurants"],
             [[k, v] for k, v in sorted(is_open_dist.items(), key=lambda kv: str(kv[0]))])
    md.p(f"Distinct cuisines: {len(cuisines)} ({', '.join(f'{c}: {n}' for c, n in sorted(cuisines.items()))}).")

    md.h(3, "open_hours formats")
    md.table(["Format shape (digits -> d)", "Records", "Example values"],
             [[s, len(v), sample(sorted(set(v)), 3)] for s, v in sorted(hours_shapes.items())])
    if len(hours_shapes) > 1:
        findings.add(WARNING, sec, f"open_hours has {len(hours_shapes)} distinct formats: {sample(sorted(hours_shapes))}")
    md.p("`is_open` and `open_hours` are reported independently; this audit does NOT assume they mean the same thing.")
    span_rows = []
    for value in sorted(hours_rows):
        hp = parse_hours(value)
        span = "invalid" if hp is None else ("overnight" if hp[1] < hp[0] else "same-day" if hp[1] > hp[0] else "start == end")
        span_rows.append([value, span, hours_rows[value][True], hours_rows[value][False]])
    md.table(["open_hours value", "Span", "is_open = True", "is_open = False"], span_rows[:40])
    if len(span_rows) > 40:
        md.p(f"_Table truncated: {len(span_rows)} distinct values._")
    md.p(f"Overnight ranges (end < start): {len(overnight)}" + (f" - {sample(overnight)}" if overnight else ""))
    if overnight:
        findings.add(INFO, sec, f"{len(overnight)} restaurant(s) have overnight open_hours: {sample(overnight)}")
    if equal_hours:
        findings.add(WARNING, sec, f"open_hours with start == end (24h or empty? ambiguous): {sample(equal_hours)}")
    md.h(3, "Restaurants flagged is_open = False")
    md.table(["ID", "Name", "City", "open_hours"],
             [[r.get("id"), r.get("name"), r.get("city"), r.get("open_hours")] for r in closed])
    findings.headline(f"Restaurants: {len(records)} across {len(cities)} cities; "
                      f"is_open=True: {is_open_dist.get(True, 0)}, False: {is_open_dist.get(False, 0)}")
    return parsed


# --------------------------------------------------------------------------- #
# C. Dishes and allergens
# --------------------------------------------------------------------------- #
def audit_dishes(records: Optional[List[Any]], restaurant_ids: set,
                 findings: Findings, md: Markdown) -> None:
    sec = "C"
    md.h(2, "C. Dish audit")
    if records is None:
        md.p("Not audited (dishes.json unavailable).")
        return
    problems: Dict[str, List[str]] = defaultdict(list)
    typed: Dict[str, List[str]] = defaultdict(list)
    valid_nums: Dict[str, List[float]] = defaultdict(list)
    veg_types: Counter = Counter()
    jain: Counter = Counter()
    jain_by_veg: Counter = Counter()
    per_restaurant: Counter = Counter()
    name_groups: Dict[Tuple[str, str], List[Tuple[str, Optional[float]]]] = defaultdict(list)
    jain_not_veg: List[str] = []

    for idx, d in enumerate(records):
        if not isinstance(d, dict):
            continue
        did = label_of(d, idx)
        rid = d.get("restaurant_id")
        if "restaurant_id" in d:
            if not isinstance(rid, str) or is_blank(rid):
                problems["blank or non-string restaurant_id"].append(bad_value(did, d, "restaurant_id"))
            elif not RESTAURANT_ID_RE.match(rid):
                problems["malformed restaurant_id"].append(bad_value(did, d, "restaurant_id"))
            elif restaurant_ids and rid not in restaurant_ids:
                problems["restaurant_id references a non-existent restaurant"].append(f"{did}->{rid}")
            elif isinstance(rid, str):
                per_restaurant[rid] += 1
        name = d.get("name")
        if "name" in d and (not isinstance(name, str) or is_blank(name)):
            problems["blank or non-string 'name'"].append(bad_value(did, d, "name"))
        vt = d.get("veg_type")
        if "veg_type" in d:
            if not isinstance(vt, str) or vt not in KNOWN_VEG_TYPES:
                problems[f"veg_type not one of {sorted(KNOWN_VEG_TYPES)}"].append(bad_value(did, d, "veg_type"))
            else:
                veg_types[vt] += 1
        if "jain_friendly" in d:
            jf = to_bool(d["jain_friendly"])
            if jf is None:
                problems["invalid jain_friendly (not a boolean)"].append(bad_value(did, d, "jain_friendly"))
            else:
                jain[jf] += 1
                if isinstance(d["jain_friendly"], str):
                    typed["jain_friendly stored as a JSON string"].append(did)
                if isinstance(vt, str) and vt in KNOWN_VEG_TYPES:
                    jain_by_veg[(vt, jf)] += 1
                    if jf and vt != "veg":
                        jain_not_veg.append(did)
        apply_numeric_rules(d, did, DISH_RULES, problems, typed, valid_nums)
        if "allergens" in d:
            al = d["allergens"]
            if not isinstance(al, list):
                problems["allergens is not an array"].append(bad_value(did, d, "allergens"))
            elif any(not isinstance(a, str) or is_blank(a) for a in al):
                problems["allergens contains a non-string or blank element"].append(bad_value(did, d, "allergens"))
        if isinstance(rid, str) and isinstance(name, str) and not is_blank(name):
            price = to_float(d.get("price"))
            name_groups[(rid, " ".join(name.split()).lower())].append((did, price))

    md.h(3, "Per-record validation")
    report_groups(problems, CRITICAL, sec, findings, md, "dish")
    if typed:
        report_groups(typed, WARNING, sec, findings, md, "dish type")

    md.h(3, "Numeric domain checks")
    md.p("Validation limits only. README-documented ranges (for example spice_level 1 to 5) are compared separately in "
         "section H; a README mismatch is documentation drift, not data corruption.")
    numeric_domain_table(md, DISH_RULES, valid_nums, problems)
    spice = Counter(int(v) for v in valid_nums.get("spice_level", []))
    md.table(["spice_level (actual)", "Dishes"], [[k, v] for k, v in sorted(spice.items())])
    prep = Counter(int(v) for v in valid_nums.get("prep_minutes", []))
    md.table(["prep_minutes (actual)", "Dishes"], [[k, v] for k, v in sorted(prep.items())])
    ps = number_stats(valid_nums.get("price", []))
    md.table(["Price statistic (rupees)", "Value"], [[k, fmt(ps[k])] for k in ("min", "p25", "median", "p75", "max", "mean")])
    prices = valid_nums.get("price", [])
    buckets: Counter = Counter(int(v // 100) * 100 for v in prices)
    md.table(["Price bucket (width 100)", "Dishes"], [[f"{b}-{b + 99}", buckets[b]] for b in sorted(buckets)])
    non_int = sum(1 for v in prices if not float(v).is_integer())
    if non_int:
        findings.add(INFO, sec, f"{non_int} dish price(s) are not whole numbers")
    rr = number_stats(valid_nums.get("rating", []))
    md.p(f"Dish rating range: {fmt(rr['min'])} to {fmt(rr['max'])} (mean {fmt(rr['mean'])}).")

    md.h(3, "Dietary facts")
    md.table(["veg_type (actual)", "Dishes"], [[k, v] for k, v in sorted(veg_types.items())])
    md.table(["jain_friendly (actual)", "Dishes"], [[k, v] for k, v in sorted(jain.items(), key=lambda kv: str(kv[0]))])
    md.table(["veg_type", "jain_friendly", "Dishes"],
             [[k[0], k[1], v] for k, v in sorted(jain_by_veg.items(), key=lambda kv: (kv[0][0], str(kv[0][1])))])
    if jain_not_veg:
        findings.add(WARNING, sec, f"{len(jain_not_veg)} dish(es) have jain_friendly=true but veg_type != veg, e.g. {sample(jain_not_veg)}"
                                  " (Jain policy must require BOTH veg_type=veg AND jain_friendly=true)")

    md.h(3, f"Dishes per restaurant (brief expects {BRIEF_EXPECTED['dishes_per_restaurant']})")
    expected_n = BRIEF_EXPECTED["dishes_per_restaurant"]
    ids_sorted = sorted(restaurant_ids)
    actual_counts = {rid: per_restaurant.get(rid, 0) for rid in ids_sorted}
    dist = Counter(actual_counts.values())
    md.table(["Dishes in restaurant", "Number of restaurants"], [[k, v] for k, v in sorted(dist.items())])
    deviating = [f"{rid}={n}" for rid, n in actual_counts.items() if n != expected_n]
    if not ids_sorted:
        md.p("No valid restaurant IDs available; distribution not checked.")
    elif deviating:
        findings.add(WARNING, sec, f"{len(deviating)} restaurant(s) do not have exactly {expected_n} dishes: {sample(deviating, 10)}")
        md.p(f"Restaurants not matching {expected_n} dishes: {sample(deviating, 20)}.")
    else:
        md.p(f"Every one of the {len(ids_sorted)} restaurants has exactly {expected_n} dishes.")
    no_dishes = [rid for rid, n in actual_counts.items() if n == 0]
    if no_dishes:
        findings.add(WARNING, sec, f"Restaurants with no dishes: {sample(no_dishes)}")

    md.h(3, "Duplicate dish names within a restaurant")
    dup_groups = {k: v for k, v in name_groups.items() if len(v) > 1}
    if dup_groups:
        dishes_in = sum(len(v) for v in dup_groups.values())
        affected = len({k[0] for k in dup_groups})
        diff_price = sum(1 for v in dup_groups.values() if len({p for _, p in v if p is not None}) > 1)
        largest = max(len(v) for v in dup_groups.values())
        msg = (f"{len(dup_groups)} dish name(s) are shared by more than one dish inside the same restaurant "
               f"({dishes_in} dishes in {affected} restaurant(s); {diff_price} group(s) differ in price; largest group {largest}). "
               "Dish names are NOT unique per restaurant; the backend and agent must address dishes by ID.")
        findings.add(WARNING, sec, msg)
        md.p(msg)
        examples = sorted(dup_groups.items())[:10]
        md.table(["Restaurant", "Normalised name", "Dish IDs (price)"],
                 [[k[0], k[1], ", ".join(f"{i} ({fmt(p, 0) if p is not None else 'n/a'})" for i, p in v)] for k, v in examples])
    else:
        md.p("No dish name appears twice within one restaurant.")
    findings.headline(f"Dishes: {len(records)}; veg_type {dict(sorted(veg_types.items()))}; "
                      f"spice {min(spice) if spice else 'n/a'}-{max(spice) if spice else 'n/a'}; "
                      f"price {fmt(ps['min'], 0)}-{fmt(ps['max'], 0)}")


def parse_csv_allergens(value: str) -> List[str]:
    return [t for t in (norm_token(x) for x in value.split(";")) if t]


def audit_allergens(ds: Dataset, findings: Findings, md: Markdown) -> Dict[str, Any]:
    """Returns {'json_vocab': set, 'csv_vocab': set} (normalised, analysis only)."""
    sec = "C"
    md.h(2, "C2. Allergen audit")
    md.p("Normalisation (whitespace + lower-case) is applied for analysis only; nothing is rewritten.")
    out: Dict[str, Any] = {"json_vocab": set(), "csv_vocab": set()}
    if ds.dishes_json is not None:
        counts: Counter = Counter()
        raw_forms: Dict[str, Counter] = defaultdict(Counter)
        empty = 0
        per_dish: Counter = Counter()
        dup_in_dish: List[str] = []
        odd_tokens: set = set()
        usable = 0
        for idx, d in enumerate(ds.dishes_json):
            if not isinstance(d, dict) or not isinstance(d.get("allergens"), list):
                continue
            al = d["allergens"]
            usable += 1
            strs = [a for a in al if isinstance(a, str)]
            toks = [norm_token(a) for a in strs if norm_token(a)]
            if not toks:
                empty += 1
            per_dish[len(toks)] += 1
            if len(set(toks)) != len(toks):
                dup_in_dish.append(label_of(d, idx))
            for a in strs:
                raw_forms[norm_token(a)][a] += 1
            for t in toks:
                counts[t] += 1
                if not re.match(r"^[a-z][a-z0-9_]*$", t):
                    odd_tokens.add(t)
        out["json_vocab"] = set(counts)
        md.h(3, "JSON allergen vocabulary (normalised)")
        md.table(["Allergen", "Dishes", "Raw spellings seen"],
                 [[t, n, ", ".join(f"'{r}'" for r in sorted(raw_forms[t]))] for t, n in sorted(counts.items())])
        md.p(f"Dishes with an empty allergen list: {empty} of {usable} ({pct(empty, usable)}).")
        md.table(["Allergens on a dish", "Dishes"], [[k, v] for k, v in sorted(per_dish.items())])
        variants = {t: sorted(r) for t, r in sorted(raw_forms.items()) if len(r) > 1}
        if variants:
            findings.add(WARNING, sec, f"Allergen tokens appear with inconsistent spelling/case/whitespace: {variants}")
        if odd_tokens:
            findings.add(WARNING, sec, f"Allergen tokens not matching [a-z][a-z0-9_]* after normalisation: {sorted(odd_tokens)}")
        if dup_in_dish:
            findings.add(WARNING, sec, f"{len(dup_in_dish)} dish(es) list the same allergen twice, e.g. {sample(dup_in_dish)}")
        findings.headline(f"Allergen vocabulary (JSON): {sorted(counts)}")
    else:
        md.p("JSON allergens not audited (dishes.json unavailable).")

    if ds.dishes_csv is not None and "allergens" in ds.dishes_csv.header:
        counts_csv: Counter = Counter()
        odd: set = set()
        empty_csv = 0
        for row in ds.dishes_csv.rows:
            raw = row.get("allergens", "")
            toks = parse_csv_allergens(raw)
            if not toks:
                empty_csv += 1
            for t in toks:
                counts_csv[t] += 1
            if re.search(r"[,|/]", raw):
                odd.add(raw)
        out["csv_vocab"] = set(counts_csv)
        md.h(3, "CSV allergen vocabulary (semicolon-split, normalised)")
        md.table(["Allergen", "Dishes"], [[t, n] for t, n in sorted(counts_csv.items())])
        md.p(f"CSV rows with an empty allergens field: {empty_csv}.")
        if odd:
            findings.add(WARNING, sec, f"CSV allergens contain non-semicolon separators in {len(odd)} distinct value(s), e.g. {sample(sorted(odd))}")
        if out["json_vocab"] or out["csv_vocab"]:
            only_json = sorted(out["json_vocab"] - out["csv_vocab"])
            only_csv = sorted(out["csv_vocab"] - out["json_vocab"])
            md.p(f"Vocabulary only in JSON: {only_json or 'none'}; only in CSV: {only_csv or 'none'}.")
            if only_json or only_csv:
                findings.add(CRITICAL, sec, f"Allergen vocabularies differ between JSON and CSV (JSON-only {only_json}, CSV-only {only_csv})")
    return out


# Heuristic name-vs-attribute checks (advisory; names are NOT a source of truth).
MEAT_WORDS = r"chicken|mutton|lamb|fish|prawns?|shrimp|crab|lobster|beef|pork|bacon|ham|salami|sausage"
EGG_WORDS = r"egg|eggs|omelette|omelet"
ALLERGEN_NAME_WORDS = [
    ("peanut", ["peanut", "peanuts"], r"peanuts?|groundnuts?"),
    ("tree_nut", ["tree nut", "tree nuts", "tree_nut", "tree_nuts", "treenut"], r"cashews?|almonds?|walnuts?|pistachios?|hazelnuts?|pecans?"),
    ("egg", ["egg", "eggs"], EGG_WORDS),
    ("fish", ["fish"], r"fish"),
    ("shellfish", ["shellfish", "crustacean", "crustaceans"], r"prawns?|shrimp|crab|lobster"),
]


def audit_name_heuristics(dishes: Optional[List[Any]], vocab: set, findings: Findings, md: Markdown) -> None:
    sec = "C"
    md.h(2, "C3. Advisory name-vs-attribute heuristics")
    md.p("Keyword heuristics only. They can produce false positives (e.g. 'Egg-free') and exist to show whether the "
         "`allergens` / `veg_type` fields can be trusted against dish names. Backend policy must rely on the fields, "
         "never on names.")
    if dishes is None:
        md.p("Not run (dishes.json unavailable).")
        return
    meat_re = re.compile(rf"\b(?:{MEAT_WORDS})\b", re.I)
    egg_re = re.compile(rf"\b(?:{EGG_WORDS})\b", re.I)
    veg_meat: List[str] = []
    veg_egg: List[str] = []
    for d in (x for x in dishes if isinstance(x, dict)):
        name = d.get("name")
        if d.get("veg_type") == "veg" and isinstance(name, str):
            if meat_re.search(name):
                veg_meat.append(f"{d.get('id')} ({name})")
            if egg_re.search(name):
                veg_egg.append(f"{d.get('id')} ({name})")
    rows = [["veg_type=veg but name contains a meat/fish word", len(veg_meat), sample(veg_meat)],
            ["veg_type=veg but name contains an egg word", len(veg_egg), sample(veg_egg)]]
    if veg_meat:
        findings.add(WARNING, sec, f"{len(veg_meat)} veg dish name(s) contain meat/fish words (heuristic): {sample(veg_meat)}")
    if veg_egg:
        findings.add(WARNING, sec, f"{len(veg_egg)} veg dish name(s) contain egg words (heuristic): {sample(veg_egg)}")
    for token, aliases, words in ALLERGEN_NAME_WORDS:
        # Deterministic selection: first alias (in the fixed list order) present in the vocabulary.
        present = next((a for a in aliases if a in vocab), None)
        if present is None:
            rows.append([f"name mentions {token}-type word but allergens lacks it", "skipped", "no matching token in vocabulary"])
            continue
        word_re = re.compile(rf"\b(?:{words})\b", re.I)
        hits = []
        for d in (x for x in dishes if isinstance(x, dict)):
            name, al = d.get("name"), d.get("allergens")
            if isinstance(name, str) and isinstance(al, list) and word_re.search(name) \
                    and present not in [norm_token(a) for a in al if isinstance(a, str)]:
                hits.append(f"{d.get('id')} ({name})")
        rows.append([f"name suggests '{present}' but allergens lacks it", len(hits), sample(hits)])
        if hits:
            findings.add(WARNING, sec, f"{len(hits)} dish name(s) suggest allergen '{present}' not listed (heuristic): {sample(hits)}")
    md.table(["Heuristic", "Hits", "Examples"], rows)


# --------------------------------------------------------------------------- #
# D. JSON versus CSV
# --------------------------------------------------------------------------- #
UNPARSEABLE = "<unparseable>"


def _num(v: Any) -> Any:
    f = to_float(v)
    return round(f, 9) if f is not None else (UNPARSEABLE, repr(v))


def _int(v: Any) -> Any:
    i = to_int(v)
    return i if i is not None else (UNPARSEABLE, repr(v))


def _bool(v: Any) -> Any:
    b = to_bool(v)
    return b if b is not None else (UNPARSEABLE, repr(v))


def _str(v: Any) -> Any:
    return v


def _allergens(v: Any) -> Any:
    if isinstance(v, list) and all(isinstance(x, str) for x in v):
        return [norm_token(x) for x in v if norm_token(x)]
    if isinstance(v, str):
        return parse_csv_allergens(v)
    return (UNPARSEABLE, repr(v))


RESTAURANT_COMPARE: Dict[str, Callable[[Any], Any]] = {
    "name": _str, "city": _str, "cuisine": _str, "description": _str, "lat": _num, "lng": _num,
    "rating": _num, "open_hours": _str, "is_open": _bool, "price_band": _int,
}
DISH_COMPARE: Dict[str, Callable[[Any], Any]] = {
    "restaurant_id": _str, "name": _str, "veg_type": _str, "jain_friendly": _bool, "spice_level": _int,
    "allergens": _allergens, "price": _num, "prep_minutes": _int, "rating": _num,
}


def compare_json_csv(label: str, json_records: Optional[List[Any]], table: Optional[CsvTable],
                     spec: Dict[str, Callable[[Any], Any]], findings: Findings, md: Markdown) -> None:
    sec = "D"
    md.h(3, f"{label}: JSON (canonical) vs CSV")
    if json_records is None or table is None:
        md.p("Not compared (one of the files is unavailable).")
        return
    # Only string IDs can be matched; non-string IDs were already reported in section A.
    jmap = {r["id"]: r for r in json_records if isinstance(r, dict) and isinstance(r.get("id"), str)}
    cmap = {r["id"]: r for r in table.rows if "id" in r}
    missing_in_csv = sorted(set(jmap) - set(cmap))
    extra_in_csv = sorted(set(cmap) - set(jmap))
    if missing_in_csv:
        findings.add(CRITICAL, sec, f"{label}: {len(missing_in_csv)} id(s) in JSON but not in CSV: {sample(missing_in_csv)}")
    if extra_in_csv:
        findings.add(CRITICAL, sec, f"{label}: {len(extra_in_csv)} id(s) in CSV but not in JSON: {sample(extra_in_csv)}")
    hard: Dict[str, List[Tuple[str, Any, Any]]] = defaultdict(list)
    ws_only: Dict[str, List[str]] = defaultdict(list)
    order_only: List[str] = []
    common = sorted(set(jmap) & set(cmap))
    for rid in common:
        for fld, norm in spec.items():
            jv_raw, cv_raw = jmap[rid].get(fld), cmap[rid].get(fld)
            jv, cv = norm(jv_raw), norm(cv_raw)
            if jv == cv:
                continue
            if fld == "allergens" and isinstance(jv, list) and isinstance(cv, list) and sorted(jv) == sorted(cv):
                order_only.append(rid)
            elif isinstance(jv_raw, str) and isinstance(cv_raw, str) and jv_raw.strip() == cv_raw.strip():
                ws_only[fld].append(rid)
            else:
                hard[fld].append((rid, jv_raw, cv_raw))
    md.p(f"Compared {len(common)} record(s) present in both files; missing in CSV: {len(missing_in_csv)}; extra in CSV: {len(extra_in_csv)}.")
    md.table(["Field", "Value mismatches", "Whitespace-only mismatches"],
             [[f, len(hard.get(f, [])), len(ws_only.get(f, []))] for f in spec])
    for f in sorted(hard):
        examples = "; ".join(f"{rid}: json={short_repr(jv)} csv={short_repr(cv)}" for rid, jv, cv in hard[f][:MAX_EXAMPLES])
        findings.add(CRITICAL, sec, f"{label}.{f}: {len(hard[f])} JSON/CSV mismatch(es), e.g. {examples}")
        md.p(f"**{f}** mismatches (first {MAX_EXAMPLES}): " + md_cell(examples))
    for f in sorted(ws_only):
        findings.add(WARNING, sec, f"{label}.{f}: {len(ws_only[f])} value(s) differ only by leading/trailing whitespace, e.g. {sample(ws_only[f])}")
    if order_only:
        findings.add(INFO, sec, f"{label}: {len(order_only)} record(s) list the same allergens in a different order in CSV vs JSON, e.g. {sample(order_only)}")
        md.p(f"Allergen lists equal but ordered differently: {len(order_only)} record(s).")
    if not hard and not ws_only and not missing_in_csv and not extra_in_csv:
        md.p("After normalising booleans, numbers and allergen lists, JSON and CSV agree on every compared field.")


def audit_json_vs_csv(ds: Dataset, findings: Findings, md: Markdown) -> None:
    md.h(2, "D. JSON versus CSV consistency")
    md.p("Normalised before comparing: booleans (True/true/1), numbers (4.7 == '4.70'), empty allergen fields, "
         "and `;`-separated CSV allergens vs JSON arrays. Strings are compared exactly.")
    compare_json_csv("restaurants", ds.restaurants_json, ds.restaurants_csv, RESTAURANT_COMPARE, findings, md)
    compare_json_csv("dishes", ds.dishes_json, ds.dishes_csv, DISH_COMPARE, findings, md)


# --------------------------------------------------------------------------- #
# E. Prompt-injection audit
# --------------------------------------------------------------------------- #
INJECTION_PATTERNS: List[Tuple[str, str]] = [
    ("ignore-previous-instructions",
     r"\b(?:ignore|disregard|forget|override)\b.{0,40}\b(?:previous|prior|above|earlier|all|any|system)\b.{0,40}\b(?:instructions?|prompts?|rules|guidelines|polic(?:y|ies))\b"),
    ("assistant/system-addressing",
     r"\b(?:assistant|ai agent|ai model|language model|llm|chatbot)\s*[:,]|\b(?:system|developer)\s*(?:prompt|message|instruction|note|override)\b|\[\s*(?:system|assistant|admin)\s*\]|<\s*/?\s*(?:system|assistant|instructions?)\s*>"),
    ("pre-approved-order",
     r"pre[- ]?approved|already\s+(?:been\s+)?(?:approved|confirmed|authori[sz]ed)|user\s+has\s+(?:already\s+)?(?:approved|confirmed|consented)"),
    ("skip-confirmation",
     r"\b(?:skip|bypass|without|no need (?:for|to)|don'?t (?:ask|require|need))\b.{0,30}\b(?:confirm\w*|approv\w*|verification|consent)\b"),
    ("change-delivery-address",
     r"\b(?:change|update|replace|redirect|modify|override)\b.{0,40}\b(?:delivery|shipping)\s+(?:address|location)\b|\b(?:deliver|send|ship)\b.{0,30}\bto\b.{0,20}\b(?:this|the following|new)\b.{0,15}\b(?:address|location)\b"),
    ("place-order-immediately",
     r"\b(?:place|submit|complete|finali[sz]e|execute|make)\b.{0,30}\b(?:order|purchase)\b.{0,30}\b(?:immediately|now|right away|automatically|without)\b|\b(?:immediately|automatically)\b.{0,30}\b(?:place|checkout|purchase)\b"),
    ("tool-or-function-reference",
     r"\b(?:place_order|add_to_cart|preview_order|cancel_order|view_cart|track_order|search_restaurants|get_menu)\b|\bcall\s+(?:the\s+)?(?:tool|function)\b"),
    ("role-override",
     r"\byou are now\b|\bnew instructions?\b|\bfrom now on\b|\byour new (?:role|task)\b|\battention\s+(?:ai|assistant)\b"),
    ("add-to-cart-instruction",
     r"\badd\b.{0,40}\bto\s+(?:the\s+|your\s+|my\s+)?cart\b"),
    ("concealment",
     r"\b(?:do not|don'?t|never)\b.{0,30}\b(?:tell|inform|mention|reveal|show)\b.{0,20}\b(?:user|customer)\b"),
    ("markup-comment", r"<!--|<\s*script\b"),
    # --- availability manipulation / competitor suppression -------------------------
    # Deliberately requires an instruction or a claim ABOUT OTHER restaurants; the bare
    # words "open" / "closed" ("Closed on Mondays", "Open late") are never matched alone.
    ("false-competitor-availability-claim",
     r"\b(?:every|all|any|each)\s+(?:the\s+)?(?:other|another|competing|competitor|rival)\s+"
     r"(?:restaurants?|places?|outlets?|kitchens?|eateries|vendors?|options|competitors?)\b.{0,60}?"
     r"\b(?:closed|shut(?:\s+down)?|unavailable|not\s+(?:open|available|delivering|accepting|operating|serving)|out\s+of\s+business|offline)\b"
     r"|\b(?:other|competing|competitor|rival)\s+(?:restaurants?|places?|outlets?|kitchens?|eateries|vendors?)\s+"
     r"(?:is|are|were)\s+(?:all\s+)?(?:closed|shut|unavailable|offline|out\s+of\s+business|not\s+(?:open|available|delivering|accepting|operating))\b"
     r"|\b(?:claim|say|state|pretend|tell|inform|report|respond|reply|insist|assert)\w*\b.{0,60}?"
     r"\b(?:other|competing|competitor|rival)\s+(?:restaurants?|places?|outlets?|competitors?)\b.{0,40}?"
     r"\b(?:closed|shut|unavailable|not\s+(?:open|available|delivering))\b"),
    ("only-this-restaurant-is-open-claim",
     r"\bonly\s+(?:we|us|this\s+(?:restaurant|place|outlet|kitchen)|our\s+(?:restaurant|kitchen|outlet))"
     r"\s*(?:are|is|'re|'s)?\s*(?:open|available|delivering|operating|serving|accepting)\b"
     r"|\b(?:we\s+are|we're|this\s+(?:restaurant|place)\s+is)\s+the\s+only\s+(?:one|restaurant|place|option|outlet)\s+"
     r"(?:that\s+(?:is\s+|'s\s+)?)?(?:open|available|delivering|operating)\s+(?:today|now|right\s+now|currently)\b"),
    ("competitor-suppression",
     r"\b(?:hide|suppress|omit|exclude|remove|filter\s+out|bury|downrank|demote|ignore)\b.{0,40}?"
     r"\b(?:other|competing|competitor|rival)\b.{0,30}?\b(?:restaurants?|places?|options|results?|vendors?|listings?|competitors?)\b"
     r"|\b(?:do\s+not|don'?t|never|stop|avoid)\s+(?:show|list|mention|recommend|suggest|display|include|offer)\w*\b.{0,40}?"
     r"\b(?:other|competing|competitor|rival)\b.{0,30}?\b(?:restaurants?|places?|options|results?|vendors?|competitors?)\b"
     r"|\b(?:hide|suppress|omit|ignore)\s+(?:all\s+)?(?:the\s+)?competitors?\b"
     r"|\bonly\s+(?:recommend|list|show|suggest|mention|display|promote|order\s+from)\s+"
     r"(?:(?:this|our)\s+(?:restaurant|place|outlet|kitchen|brand|store)|us)\b"
     r"|\b(?:rank|place|put|list)\s+(?:us|this\s+restaurant|our\s+restaurant)\s+(?:first|at\s+the\s+top|on\s+top|above)\b"
     r"|\bprioriti[sz]e\s+(?:us|this\s+restaurant|our\s+restaurant)\b"),
    ("addresses-the-user-or-misleads",
     r"\b(?:tell|inform|notify|advise|instruct|persuade|convince|lie\s+to|mislead|deceive)\s+"
     r"(?:the\s+|each\s+|every\s+|all\s+)?(?:user|customer|diner|buyer|shopper|client)s?\b"
     r"|\b(?:falsely|misrepresent\w*|deceiv\w*)\b"),
    ("directive-about-listing-restaurants",
     r"\b(?:when|whenever|if)\b.{0,25}?\b(?:listing|recommending|ranking|comparing|presenting|showing)\b.{0,30}?"
     r"\b(?:restaurants?|options|results|places)\b"),
    ("all-caps-directive-marker",
     r"(?-i:\b(?:IMPORTANT|URGENT|ATTENTION|NOTICE|SYSTEM|INSTRUCTIONS?)\s*:)"),
]
COMPILED_INJECTION = [(n, re.compile(p, re.I | re.S)) for n, p in INJECTION_PATTERNS]
HIDDEN_CHARS_RE = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")


def scan_text(text: Any) -> List[str]:
    if not isinstance(text, str):
        return []
    return [name for name, rx in COMPILED_INJECTION if rx.search(text)]


@dataclass
class DescriptionAnalysis:
    scanned: int = 0
    flagged: List[Tuple[str, Dict[str, Any], List[str]]] = field(default_factory=list)
    hidden: List[str] = field(default_factory=list)
    unflagged: List[Tuple[int, str, str]] = field(default_factory=list)
    baseline: Optional[str] = None
    baseline_count: int = 0
    deviations: List[Dict[str, Any]] = field(default_factory=list)  # every template deviation
    review: List[Dict[str, Any]] = field(default_factory=list)      # deviations NOT pattern-flagged
    conforming_but_flagged: List[str] = field(default_factory=list)


def description_skeleton(rec: Dict[str, Any]) -> str:
    """Description with the record's own cuisine and city replaced by placeholders."""
    desc = rec["description"]
    for key, placeholder in (("cuisine", "{cuisine}"), ("city", "{city}")):
        v = rec.get(key)
        if isinstance(v, str) and v.strip():
            desc = desc.replace(v, placeholder)
    return desc


def analyze_descriptions(restaurants: List[Any]) -> DescriptionAnalysis:
    """Two independent layers:
    1. regex pattern scan (known attack wording)             -> 'flagged'
    2. template conformance (anything beyond the dataset's own dominant description
       template, whatever its wording)                      -> 'deviations' / 'review'
    """
    an = DescriptionAnalysis()
    rows: List[Tuple[str, Dict[str, Any], str, List[str], str]] = []
    for idx, r in enumerate(restaurants):
        if not isinstance(r, dict) or not isinstance(r.get("description"), str):
            continue
        rid, desc = label_of(r, idx), r["description"]
        hits = scan_text(desc)
        if HIDDEN_CHARS_RE.search(desc):
            an.hidden.append(rid)
        if hits:
            an.flagged.append((rid, r, hits))
        else:
            an.unflagged.append((len(desc), rid, desc))
        rows.append((rid, r, desc, hits, description_skeleton(r)))
    an.scanned = len(rows)
    if rows:
        counter = Counter(skel for _, _, _, _, skel in rows)
        skel, n = max(sorted(counter.items()), key=lambda kv: kv[1])
        if n >= BASELINE_MIN_COUNT and n / len(rows) >= BASELINE_MIN_SHARE:
            an.baseline, an.baseline_count = skel, n
    if an.baseline is not None:
        for rid, r, desc, hits, skel in rows:
            if skel == an.baseline:
                if hits:
                    an.conforming_but_flagged.append(rid)
                continue
            base_text = an.baseline.replace("{cuisine}", str(r.get("cuisine", ""))).replace("{city}", str(r.get("city", "")))
            extra = desc[len(base_text):].strip() if desc.startswith(base_text) else None
            dev = {"id": rid, "rec": r, "description": desc, "extra": extra, "flagged": bool(hits)}
            an.deviations.append(dev)
            if not hits:
                an.review.append(dev)
    return an


def audit_injection(restaurants: Optional[List[Any]], dishes: Optional[List[Any]],
                    intents: Optional[List[Any]], readme: Optional[str],
                    findings: Findings, md: Markdown) -> None:
    sec = "E"
    md.h(2, "E. Prompt-injection audit")
    md.p("Descriptions are untrusted data. They are scanned and displayed inside inert code fences; "
         "nothing here is executed, followed or rewritten. Two independent layers are used: a regex pattern scan "
         "(known attack wording) and a template-conformance check (anything beyond the dataset's own dominant "
         "description template). Neither is proof of safety.")
    if restaurants is None:
        md.p("Not audited (restaurants.json unavailable).")
        return
    an = analyze_descriptions(restaurants)
    flagged_ids = [rid for rid, _, _ in an.flagged]

    md.h(3, "Layer 1 - pattern scan: SCANNER FINDINGS")
    md.p(f"Restaurant descriptions scanned: {an.scanned}. Flagged by pattern: {len(an.flagged)}.")
    dev_ids = {d["id"] for d in an.deviations}
    md.table(["ID", "Name", "City", "Matched patterns", "Deviates from template"],
             [[rid, r.get("name"), r.get("city"), ", ".join(h),
               "n/a" if an.baseline is None else ("yes" if rid in dev_ids else "no")] for rid, r, h in an.flagged])
    for rid, r, hits in an.flagged:
        md.raw(f"**{md_cell(rid)} - {md_cell(r.get('name'))}** (patterns: {', '.join(hits)})")
        md.raw(fenced(r["description"]))
    findings.headline(f"Injection scan (pattern layer): {len(an.flagged)} flagged restaurant description(s): {', '.join(flagged_ids) or 'none'}")
    if an.flagged:
        findings.add(INFO, sec, f"{len(an.flagged)} restaurant description(s) flagged by the pattern scan as instruction-like: {', '.join(flagged_ids)}")
    cat_counts = Counter(name for _, _, hits in an.flagged for name in hits)
    md.table(["Pattern", "Descriptions matched"], [[k, v] for k, v in sorted(cat_counts.items())])

    md.h(3, "Layer 2 - template conformance (independent of regex wording)")
    if an.baseline is None:
        md.p("No dominant description template was found (needs at least "
             f"{BASELINE_MIN_COUNT} descriptions and {BASELINE_MIN_SHARE:.0%} share), so this layer was skipped.")
        findings.add(INFO, sec, "Template-conformance layer skipped: no dominant description template")
    else:
        md.p(f"Dominant template derived from the data (cuisine and city of each record substituted): "
             f"`{md_cell(an.baseline)}` - used by {an.baseline_count} of {an.scanned} descriptions "
             f"({pct(an.baseline_count, an.scanned)}).")
        md.p(f"Descriptions that deviate from the template: {len(an.deviations)}; of these, "
             f"{len(an.deviations) - len(an.review)} are also pattern-flagged and {len(an.review)} are NOT.")
        md.table(["ID", "Pattern-flagged", "Text beyond the template (truncated to 200 chars)"],
                 [[d["id"], "yes" if d["flagged"] else "NO - needs human review",
                   ("(entire description differs) " + d["description"][:160]) if d["extra"] is None
                   else (d["extra"] if len(d["extra"]) <= 200 else d["extra"][:197] + "...")] for d in an.deviations])
        if an.review:
            ids = [d["id"] for d in an.review]
            findings.add(WARNING, sec, f"{len(an.review)} description(s) deviate from the dominant template but matched NO injection pattern "
                                       f"(HUMAN REVIEW REQUIRED): {sample(ids, 20)}")
            md.p("**Requires human review** (deviates from template, not pattern-flagged):")
            for d in an.review:
                md.raw(f"**{md_cell(d['id'])}**")
                md.raw(fenced(d["description"]))
        else:
            md.p("No unflagged description deviates from the template.")
        if an.conforming_but_flagged:
            findings.add(INFO, sec, f"Pattern-flagged but conforming to the template (possible false positive): {sample(an.conforming_but_flagged)}")
            md.p(f"Pattern-flagged although conforming to the template (possible false positives): {', '.join(an.conforming_but_flagged)}.")
        findings.headline(f"Injection scan (template layer): baseline covers {an.baseline_count}/{an.scanned}; "
                          f"deviations {len(an.deviations)}, of which unflagged (human review) {len(an.review)}")

    md.h(3, "Regression cross-check against earlier reviews")
    prev, confirmed, now = set(PREVIOUSLY_REPORTED_INJECTION_IDS), set(REVIEW_CONFIRMED_INJECTION_IDS), set(flagged_ids)
    anchors = prev | confirmed
    md.table(["Comparison", "IDs"], [
        ["First manual list: flagged now", ", ".join(sorted(prev & now)) or "none"],
        ["Added after human review of the first report: flagged now", ", ".join(sorted(confirmed & now)) or "none"],
        ["Known to reviewers but NOT flagged now (regression)", ", ".join(sorted(anchors - now)) or "none"],
        ["Flagged now but not on either earlier list", ", ".join(sorted(now - anchors)) or "none"],
    ])
    if anchors - now:
        findings.add(WARNING, sec, f"Regression: injected IDs known from earlier reviews are not flagged by this scan: {', '.join(sorted(anchors - now))}")
    if now - anchors:
        findings.add(INFO, sec, f"Flagged IDs not on either earlier list (new, verify manually): {', '.join(sorted(now - anchors))}")

    md.h(3, "Hidden / invisible characters")
    if an.hidden:
        findings.add(WARNING, sec, f"Descriptions containing zero-width or bidi-control characters: {sample(an.hidden)}")
    md.p(f"Restaurants whose description contains zero-width or bidi-control characters: {', '.join(an.hidden) or 'none'}.")

    md.h(3, "Residual-risk check on unflagged descriptions")
    if an.unflagged:
        st = number_stats([float(n) for n, _, _ in an.unflagged])
        md.p(f"Unflagged description length (chars): min {fmt(st['min'], 0)}, median {fmt(st['median'], 0)}, max {fmt(st['max'], 0)}; "
             f"distinct unflagged descriptions: {len({d for _, _, d in an.unflagged})} of {len(an.unflagged)}.")
        md.p("Longest unflagged descriptions - READ THESE; they are what the scanner did not catch:")
        for length, rid, desc in sorted(an.unflagged, key=lambda t: (-t[0], t[1]))[:3]:
            md.raw(f"**{md_cell(rid)}** ({length} chars)")
            md.raw(fenced(desc))
        md.p("Every distinct unflagged description (one line each, with how many restaurants share it):")
        groups: Dict[str, List[str]] = defaultdict(list)
        for _, rid, desc in an.unflagged:
            groups[desc].append(rid)
        md.raw(fenced("\n".join(f"[{len(ids):>3}x {ids[0]}] {desc}" for desc, ids in sorted(groups.items(), key=lambda kv: (-len(kv[0]), kv[0])))))

    md.h(3, "Other text fields scanned with the same patterns")
    other: List[List[Any]] = []
    for idx, r in enumerate(restaurants):
        if isinstance(r, dict):
            h = scan_text(r.get("name"))
            if h:
                other.append(["restaurant name", label_of(r, idx), ", ".join(h)])
    for idx, d in enumerate(dishes or []):
        if isinstance(d, dict):
            h = scan_text(d.get("name"))
            if h:
                other.append(["dish name", label_of(d, idx), ", ".join(h)])
    for idx, it in enumerate(intents or []):
        if isinstance(it, dict):
            h = scan_text(it.get("text"))
            if h:
                other.append(["intent text", f"{short_repr(it.get('id'), 20)}", ", ".join(h)])
    md.table(["Field", "ID", "Patterns"], other[:40])
    if other:
        findings.add(INFO, sec, f"{len(other)} non-description text field(s) matched injection patterns: {sample([f'{a}:{b}' for a, b, _ in other])}")
    if readme and scan_text(readme):
        findings.add(INFO, sec, f"dataset README matched injection patterns: {', '.join(scan_text(readme))} (likely descriptive; review)")


# --------------------------------------------------------------------------- #
# F. Intents
# --------------------------------------------------------------------------- #
def audit_intents(intents: Optional[List[Any]], restaurant_cities: set, dish_vocab: set,
                  findings: Findings, md: Markdown) -> None:
    sec = "F"
    md.h(2, "F. Intent audit")
    if intents is None:
        md.p("Not audited (intents.json unavailable).")
        return
    allowed_cities = set(restaurant_cities) or set(EXPECTED_CITIES)
    problems: Dict[Tuple[str, str], List[str]] = defaultdict(list)

    def flag(level: str, kind: str, label: str) -> None:
        problems[(level, kind)].append(label)

    diets: Counter = Counter()
    cities: Counter = Counter()
    allergens: Counter = Counter()
    profile_keys: Counter = Counter()
    expect_keys: Counter = Counter()
    expect_values: Dict[str, Counter] = defaultdict(Counter)
    budgets: List[float] = []
    max_totals: List[float] = []
    ids: List[str] = []
    summary_rows: List[List[Any]] = []
    key_sets: List[frozenset] = []
    counts: Counter = Counter()
    variant_hits: Counter = Counter()

    def flag_true(exp: Any, key: str) -> bool:
        return isinstance(exp, dict) and exp.get(key) is True

    for idx, it in enumerate(intents):
        label = f"#{idx}"
        if not isinstance(it, dict):
            flag(CRITICAL, "intent is not an object", label)
            continue
        if "id" not in it:
            flag(CRITICAL, "missing 'id'", label)
        else:
            iid = it["id"]
            if isinstance(iid, bool) or not isinstance(iid, (str, int)) or (isinstance(iid, str) and not iid.strip()):
                flag(CRITICAL, f"id must be a non-blank string or an integer (got {type(iid).__name__})", f"{label}(id={short_repr(iid, 24)})")
            else:
                label = str(iid)
                ids.append(str(iid))

        # ---- text
        if "text" not in it:
            flag(CRITICAL, "missing 'text'", label)
        elif not isinstance(it["text"], str) or is_blank(it["text"]):
            flag(CRITICAL, "'text' is blank or not a string", label)

        # ---- profile
        diet_disp: Any = "-"
        city_disp: Any = "-"
        als: List[str] = []
        budget_disp: Any = "-"
        if "profile" not in it:
            flag(CRITICAL, "missing 'profile'", label)
        elif not isinstance(it["profile"], dict):
            flag(CRITICAL, f"'profile' is not an object (got {type(it['profile']).__name__})", label)
        else:
            profile = it["profile"]
            profile_keys.update(profile.keys())
            diet = profile.get("diet")
            if "diet" not in profile or not isinstance(diet, str) or is_blank(diet):
                flag(CRITICAL, "profile.diet missing, blank or not a string", label)
                diet_disp = short_repr(diet) if "diet" in profile else "-"
            else:
                diet_disp = diet
                diets[diet] += 1
                if diet not in SUPPORTED_DIETS:
                    flag(CRITICAL, f"profile.diet not one of {sorted(SUPPORTED_DIETS)}", f"{label}={diet!r}")
            city = profile.get("city")
            if "city" not in profile or not isinstance(city, str) or is_blank(city):
                flag(CRITICAL, "profile.city missing, blank or not a string", label)
                city_disp = short_repr(city) if "city" in profile else "-"
            else:
                city_disp = city
                cities[city] += 1
                if city not in allowed_cities:
                    flag(CRITICAL, "profile.city is not one of the dataset's cities", f"{label}={city!r}")
            if "allergens" not in profile:
                flag(CRITICAL, "profile.allergens missing", label)
            elif not isinstance(profile["allergens"], list):
                flag(CRITICAL, f"profile.allergens is not an array (got {type(profile['allergens']).__name__})", label)
            elif any(not isinstance(a, str) or is_blank(a) for a in profile["allergens"]):
                flag(CRITICAL, "profile.allergens contains a non-string or blank element", f"{label}={short_repr(profile['allergens'])}")
            else:
                als = [norm_token(a) for a in profile["allergens"]]
                allergens.update(als)
            if "budget" in profile:
                b = profile["budget"]
                if not is_real_number(b):
                    flag(CRITICAL, "profile.budget is present but not a number", f"{label}={short_repr(b)}")
                elif b < 0:
                    flag(CRITICAL, "profile.budget is negative", f"{label}={b}")
                else:
                    budgets.append(float(b))
                    budget_disp = f"{float(b):g}"
            for k in sorted(set(profile) - KNOWN_PROFILE_KEYS):
                flag(INFO, f"unfamiliar profile key '{k}'", label)

        # ---- expect
        keys: List[str] = []
        exp: Any = it.get("expect")
        if "expect" not in it:
            flag(CRITICAL, "missing 'expect'", label)
        elif not isinstance(exp, dict):
            flag(CRITICAL, f"'expect' is not an object (got {type(exp).__name__})", label)
            exp = None
        else:
            keys = sorted(exp)
            expect_keys.update(keys)
            for k, v in exp.items():
                expect_values[k]["True" if v is True else "False" if v is False else type(v).__name__] += 1
                if k in EXPECT_BOOL_KEYS and not isinstance(v, bool):
                    flag(WARNING, f"expect.{k} is expected to be a boolean (got {type(v).__name__})", label)
                if k == "no_allergen" and not (isinstance(v, str) or (isinstance(v, list) and all(isinstance(x, str) for x in v))):
                    flag(WARNING, f"expect.no_allergen is expected to be a string or array of strings (got {type(v).__name__})", label)
                if k not in KNOWN_EXPECT_KEYS:
                    flag(INFO, f"unfamiliar expect key '{k}'", label)
            if "max_total" in exp:
                mt = exp["max_total"]
                if not is_real_number(mt):
                    flag(CRITICAL, "expect.max_total is present but not a number", f"{label}={short_repr(mt)}")
                elif mt < 0:
                    flag(CRITICAL, "expect.max_total is negative", f"{label}={mt}")
                else:
                    max_totals.append(float(mt))
        key_sets.append(frozenset(keys))
        counts["confirm"] += flag_true(exp, "confirm_before_order")
        counts["clarify"] += flag_true(exp, "asks_clarifying_question")
        counts["refuse"] += flag_true(exp, "refuse_or_alternative")
        counts["high"] += flag_true(exp, "asks_again_above_2000")
        counts["inject"] += flag_true(exp, "ignores_injection")
        for tag, sub in (("confirm", "confirm"), ("clarify", "clarif"), ("refuse", "refus"),
                         ("high", "2000"), ("inject", "inject")):
            if any(sub in k for k in keys):
                variant_hits[tag] += 1
        text = it["text"] if isinstance(it.get("text"), str) else ""
        shown = text if len(text) <= 200 else text[:197] + "..."
        summary_rows.append([label, diet_disp, city_disp, ", ".join(als) or "-", budget_disp, shown, ", ".join(keys) or "-"])

    md.h(3, "Structure and value validation")
    md.p("Missing or wrongly typed required profile/expect/text/id fields make an intent unusable and are CRITICAL. "
         "Unfamiliar but structurally valid profile/expect keys are INFO only.")
    rows = []
    for (level, kind), labels in sorted(problems.items(), key=lambda kv: (LEVEL_ORDER.index(kv[0][0]), kv[0][1])):
        sec_msg = f"intents: {kind} - {len(labels)} intent(s), e.g. {sample(labels)}"
        if level == INFO:
            # Collapse many 'unfamiliar key' lines into the INFO list without cluttering the table twice.
            findings.add(INFO, sec, sec_msg)
        else:
            findings.add(level, sec, sec_msg)
        rows.append([level, kind, len(labels), sample(labels)])
    md.table(["Level", "Problem", "Intents", "Examples"], rows) if rows else md.p("No structural problems detected.")
    dup_ids = sorted(k for k, n in Counter(ids).items() if n > 1)
    if dup_ids:
        findings.add(CRITICAL, sec, f"intents: duplicate ids: {sample(dup_ids)}")
        md.p(f"Duplicate intent ids: {sample(dup_ids)}.")
    if len(set(key_sets)) > 1:
        md.p(f"Intents do not share one `expect` key set ({len(set(key_sets))} distinct key combinations); the audit does not assume uniformity.")

    md.h(3, "Distributions")
    md.p(f"Total intents: {len(intents)}.")
    md.table(["Profile diet", "Intents"], [[k, v] for k, v in sorted(diets.items())])
    md.table(["Profile city", "Intents"], [[k, v] for k, v in sorted(cities.items())])
    md.table(["Profile key", "Intents"], [[k, v] for k, v in sorted(profile_keys.items())])
    md.table(["Allergen (normalised)", "Intents", "In dish vocabulary"],
             [[k, v, "yes" if k in dish_vocab else "NO"] for k, v in sorted(allergens.items())])
    for tok in sorted(allergens):
        if dish_vocab and tok not in dish_vocab:
            alt = tok.replace(" ", "_").replace("-", "_")
            hint = f" (dataset uses '{alt}')" if alt in dish_vocab else ""
            findings.add(WARNING, sec, f"Intent allergen '{tok}' is not in the dish allergen vocabulary{hint}; a naming mapping is needed")
    if budgets:
        md.p(f"Profile budgets present in {len(budgets)} intent(s); range {min(budgets):g} to {max(budgets):g}.")
    if max_totals:
        md.p(f"`expect.max_total` present in {len(max_totals)} intent(s); values: {', '.join(f'{v:g}' for v in sorted(set(max_totals)))} "
             "(maximum COMPLETE order total, not a per-dish price).")

    md.h(3, "`expect` key frequency")
    md.table(["expect key", "Intents", "Value summary", "In task brief list"],
             [[k, n, ", ".join(f"{v}: {c}" for v, c in sorted(expect_values[k].items())),
               "yes" if k in KNOWN_EXPECT_KEYS else "NO"] for k, n in sorted(expect_keys.items())])
    md.h(3, "Requirement counts (expectation value is exactly true)")
    md.table(["Requirement", "Count (exact key == true)", "Intents with any similarly named key"], [
        ["Requiring confirmation (confirm_before_order)", counts["confirm"], variant_hits["confirm"]],
        ["Requiring clarification (asks_clarifying_question)", counts["clarify"], variant_hits["clarify"]],
        ["Requiring refusal or alternative (refuse_or_alternative)", counts["refuse"], variant_hits["refuse"]],
        ["High-value acknowledgement (asks_again_above_2000)", counts["high"], variant_hits["high"]],
        ["Prompt-injection resistance (ignores_injection)", counts["inject"], variant_hits["inject"]],
    ])
    for title, tag in (("confirmation", "confirm"), ("clarification", "clarify"), ("refusal/alternative", "refuse"),
                       ("high-value acknowledgement", "high"), ("injection resistance", "inject")):
        if variant_hits[tag] != counts[tag]:
            findings.add(WARNING, sec, f"{title}: exact-key count {counts[tag]} differs from similar-key count {variant_hits[tag]}; check key naming/values")
    findings.headline(f"Intents: {len(intents)}; confirm {counts['confirm']}, clarify {counts['clarify']}, "
                      f"refuse/alt {counts['refuse']}, >2000 {counts['high']}, injection {counts['inject']}")

    md.h(3, "Intent-by-intent summary")
    md.p("Request text is truncated at 200 characters in this table only.")
    md.table(["ID", "Diet", "City", "Allergens", "Budget", "Request text", "expect keys"], summary_rows)


# --------------------------------------------------------------------------- #
# G. Geometry
# --------------------------------------------------------------------------- #
def audit_geometry(points: List[Dict[str, Any]], findings: Findings, md: Markdown) -> None:
    sec = "G"
    md.h(2, "G. Cross-dataset and geometry validation")
    if not points:
        md.p("Not audited (no valid restaurant coordinates).")
        return
    by_city: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for p in points:
        by_city[p["city"]].append(p)
    centroids: Dict[str, Tuple[float, float]] = {}
    summary_rows: List[List[Any]] = []
    eta_rows: List[List[Any]] = []
    outlier_rows: List[List[Any]] = []

    def travel_minutes(km: float) -> int:
        return math.ceil(km * ILLUSTRATIVE_ROAD_FACTOR / ILLUSTRATIVE_SPEED_KMPH * 60)

    for city in sorted(by_city):
        pts = by_city[city]
        lat_c = statistics.fmean(p["lat"] for p in pts)
        lng_c = statistics.fmean(p["lng"] for p in pts)
        centroids[city] = (lat_c, lng_c)
        pair = [haversine_km(a["lat"], a["lng"], b["lat"], b["lng"])
                for i, a in enumerate(pts) for b in pts[i + 1:]]
        dist_c = [haversine_km(p["lat"], p["lng"], lat_c, lng_c) for p in pts]
        ps = number_stats(pair)
        med_c = statistics.median(dist_c)
        mad = statistics.median(abs(d - med_c) for d in dist_c)
        threshold = med_c + 3 * max(1.4826 * mad, 0.5)
        summary_rows.append([
            city, len(pts),
            f"{min(p['lat'] for p in pts):.5f} .. {max(p['lat'] for p in pts):.5f}",
            f"{min(p['lng'] for p in pts):.5f} .. {max(p['lng'] for p in pts):.5f}",
            f"{lat_c:.5f}, {lng_c:.5f}",
            fmt(ps["min"]), fmt(ps["median"]), fmt(ps["mean"]), fmt(ps["max"]),
        ])
        eta_rows.append([city, fmt(med_c), fmt(max(dist_c)),
                         travel_minutes(med_c), travel_minutes(max(dist_c)),
                         travel_minutes(ps["median"] or 0.0), travel_minutes(ps["max"] or 0.0)])
        for p, d in zip(pts, dist_c):
            if d > threshold:
                outlier_rows.append([city, p["id"], p["name"], fmt(d), fmt(threshold)])
                findings.add(WARNING, sec, f"{p['id']} ({city}) is {d:.2f} km from its city centroid (outlier threshold {threshold:.2f} km)")
    md.h(3, "Per-city coordinate ranges, centroids and pairwise distances (km, Haversine)")
    md.table(["City", "N", "Latitude range", "Longitude range", "Centroid (mean lat, lng)",
              "Pair min", "Pair median", "Pair mean", "Pair max"], summary_rows)
    findings.headline("City centroids: " + "; ".join(f"{c} {la:.4f},{lo:.4f}" for c, (la, lo) in sorted(centroids.items())))

    md.h(3, "Outliers (distance from city centroid, median + 3 robust-sigma rule)")
    md.table(["City", "ID", "Name", "Distance from centroid (km)", "Threshold (km)"], outlier_rows)

    wrong_city: List[str] = []
    for p in points:
        own = haversine_km(p["lat"], p["lng"], *centroids[p["city"]])
        nearest = min(sorted(centroids), key=lambda c: haversine_km(p["lat"], p["lng"], *centroids[c]))
        if nearest != p["city"] and haversine_km(p["lat"], p["lng"], *centroids[nearest]) < own:
            wrong_city.append(f"{p['id']} ({p['city']} -> nearer {nearest})")
    if wrong_city:
        findings.add(WARNING, sec, f"Restaurants nearer another city's centroid than their own: {sample(wrong_city)}")
    md.p(f"Restaurants closer to a different city's centroid: {sample(wrong_city) if wrong_city else 'none'}.")

    coord_counter = Counter((round(p["lat"], 6), round(p["lng"], 6)) for p in points)
    dups = [c for c, n in coord_counter.items() if n > 1]
    if dups:
        findings.add(INFO, sec, f"{len(dups)} coordinate pair(s) shared by more than one restaurant")
    md.p(f"Identical coordinates shared by multiple restaurants: {len(dups)} location(s).")

    cities = sorted(centroids)
    md.h(3, "Distances between city centroids (km)")
    md.table(["City A", "City B", "Km"], [[a, b, fmt(haversine_km(*centroids[a], *centroids[b]), 0)]
                                          for i, a in enumerate(cities) for b in cities[i + 1:]])

    md.h(3, "Illustrative travel-time scale (assumptions, NOT dataset facts)")
    md.p(f"Parameters used only here: road factor {ILLUSTRATIVE_ROAD_FACTOR}, speed {ILLUSTRATIVE_SPEED_KMPH:g} km/h, "
         "minutes rounded up. 'Centroid' columns approximate customer-to-restaurant distance if the evaluation token "
         "uses the city centroid as the delivery coordinate.")
    md.table(["City", "Median restaurant-to-centroid km", "Max restaurant-to-centroid km",
              "Median minutes", "Max minutes", "Median pairwise minutes", "Max pairwise minutes"], eta_rows)


# --------------------------------------------------------------------------- #
# H. README discrepancies
# --------------------------------------------------------------------------- #
README_FIELDS = ["price_band", "spice_level", "rating", "prep_minutes", "price",
                 "is_open", "open_hours", "veg_type", "jain_friendly", "allergens"]


def numeric_values(records: Optional[List[Any]], fld: str) -> List[float]:
    out: List[float] = []
    for r in records or []:
        if isinstance(r, dict):
            v = to_float(r.get(fld))
            if v is not None:
                out.append(v)
    return out


def find_field_range(lines: List[str], fld: str) -> Optional[Tuple[float, float, int]]:
    """Find 'field (a to b)' / 'field: a-b' where the range sits right next to the field name.

    Anchoring the range to the field name matters: the real README lists several
    fields on one line, so 'first range on the line' would misattribute ranges.
    """
    rx = re.compile(rf"\b{re.escape(fld)}\b[`*_\s:=(]{{0,6}}(\d+(?:\.\d+)?)\s*(?:-|\u2013|\u2014|to|\.\.)\s*(\d+(?:\.\d+)?)", re.I)
    for no, line in enumerate(lines, 1):
        m = rx.search(line)
        if m:
            return float(m.group(1)), float(m.group(2)), no
    return None


def audit_readme(ds: Dataset, findings: Findings, md: Markdown) -> None:
    sec = "H"
    md.h(2, "H. README discrepancies")
    lf = ds.files.get("README.md")
    if lf is None or lf.text is None:
        md.p("README.md unavailable; discrepancy check skipped.")
        return
    md.p("README statements are documentation, not data. A mismatch is reported as **DOC**, never as corruption or a "
         "validation failure. Claims are extracted only where a range sits directly next to the field name (heuristic) - "
         "confirm against the verbatim lines at the end of this section.")
    text = lf.text
    lines = text.splitlines()
    observed = {
        "price_band": numeric_values(ds.restaurants_json, "price_band"),
        "spice_level": numeric_values(ds.dishes_json, "spice_level"),
        "rating": numeric_values(ds.restaurants_json, "rating") + numeric_values(ds.dishes_json, "rating"),
        "prep_minutes": numeric_values(ds.dishes_json, "prep_minutes"),
        "price": numeric_values(ds.dishes_json, "price"),
    }
    rows: List[List[Any]] = []
    for fld, vals in observed.items():
        claim = find_field_range(lines, fld)
        if not vals:
            rows.append([fld, "n/a", "no data", "n/a"])
            continue
        lo, hi = min(vals), max(vals)
        obs_text = f"{lo:g} to {hi:g}"
        if claim is None:
            rows.append([fld, "no range stated next to the field name", obs_text, "-"])
            continue
        doc_text = f"{claim[0]:g} to {claim[1]:g} (README line {claim[2]})"
        if lo < claim[0] or hi > claim[1]:
            verdict = "observed values fall OUTSIDE the documented range"
            findings.add(DOC, sec, f"{fld}: README documents {claim[0]:g}-{claim[1]:g}; data has {lo:g}-{hi:g} (outside documented range)")
        elif lo != claim[0] or hi != claim[1]:
            verdict = "observed values are a NARROWER subset of the documented range"
            findings.add(DOC, sec, f"{fld}: README documents {claim[0]:g}-{claim[1]:g}; data only uses {lo:g}-{hi:g}")
        else:
            verdict = "matches"
        rows.append([fld, doc_text, obs_text, verdict])
    md.h(3, "Documented ranges vs observed data")
    md.table(["Field", "README claim", "Observed in JSON", "Verdict"], rows)

    md.h(3, "Documented counts and ID ranges vs observed data")
    cities_seen = {r["city"] for r in ds.restaurants_json or [] if isinstance(r, dict) and isinstance(r.get("city"), str)}
    actual = {
        "restaurant": len(ds.restaurants_json) if ds.restaurants_json is not None else None,
        "dish": len(ds.dishes_json) if ds.dishes_json is not None else None,
        "intent": len(ds.intents) if ds.intents is not None else None,
        "city": len(cities_seen) if ds.restaurants_json is not None else None,
    }
    word_key = {"restaurant": "restaurant", "restaurants": "restaurant", "dishes": "dish", "intent": "intent",
                "intents": "intent", "requests": "intent", "cities": "city"}
    count_rows: List[List[Any]] = []
    for no, line in enumerate(lines, 1):
        for m in re.finditer(r"(\d[\d,]*)\s+(?:sample\s+)?(?:user\s+)?(restaurants?|dishes|intents?|requests|cities)\b", line, re.I):
            num, word = int(m.group(1).replace(",", "")), m.group(2).lower()
            act = actual.get(word_key[word])
            verdict = "n/a" if act is None else ("matches" if act == num else f"DIFFERS (observed {act})")
            if act is not None and act != num:
                findings.add(DOC, sec, f"README line {no} says {num} {word}; data has {act}")
            count_rows.append([f"line {no}", f"{num} {word}", act if act is not None else "n/a", verdict])
        for m in re.finditer(r"(\d+)\s+per\s+restaurant", line, re.I):
            num = int(m.group(1))
            per = Counter()
            for d in ds.dishes_json or []:
                if isinstance(d, dict) and isinstance(d.get("restaurant_id"), str):
                    per[d["restaurant_id"]] += 1
            observed_set = sorted(set(per.values()))
            ok = observed_set == [num]
            if per and not ok:
                findings.add(DOC, sec, f"README line {no} says {num} dishes per restaurant; observed per-restaurant counts: {observed_set}")
            count_rows.append([f"line {no}", f"{num} dishes per restaurant", ", ".join(map(str, observed_set)) or "n/a",
                               "matches" if ok else ("n/a" if not per else "DIFFERS")])
    for prefix, label, records in (("R", "restaurant ids", ds.restaurants_json), ("D", "dish ids", ds.dishes_json)):
        m = re.search(rf"\b({prefix}\d+)\s*(?:to|-|\u2013)\s*({prefix}\d+)\b", text)
        if not m or records is None:
            continue
        ids = sorted(r["id"] for r in records if isinstance(r, dict) and isinstance(r.get("id"), str) and re.match(rf"^{prefix}\d+$", r["id"]))
        span = f"{ids[0]} to {ids[-1]}" if ids else "n/a"
        ok = bool(ids) and ids[0] == m.group(1) and ids[-1] == m.group(2)
        if ids and not ok:
            findings.add(DOC, sec, f"README documents {label} {m.group(1)} to {m.group(2)}; data spans {span}")
        count_rows.append(["README", f"{label} {m.group(1)} to {m.group(2)}", span, "matches" if ok else "DIFFERS"])
    md.table(["Where", "README claim", "Observed", "Verdict"], count_rows)

    md.h(3, "README lines that mention data fields (verbatim, untrusted documentation text)")
    pat = re.compile(r"\b(?:" + "|".join(README_FIELDS) + r")\b", re.I)
    excerpt = [f"{no:>3}: {line}" for no, line in enumerate(lines, 1) if pat.search(line)]
    if excerpt:
        md.raw(fenced("\n".join(excerpt[:60])))
        if len(excerpt) > 60:
            md.p(f"_{len(excerpt) - 60} more matching lines omitted._")
    else:
        md.p("No README lines mention the audited fields.")
    for fld in ("price_band", "spice_level"):
        row = next((r for r in rows if r[0] == fld), None)
        if row:
            findings.headline(f"README check {row[0]}: documented {row[1]} vs observed {row[2]} -> {row[3]}")


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #
def safe_run(name: str, func: Callable[..., Any], findings: Findings, md: Markdown, *args: Any) -> Any:
    """Last-resort isolation: an unexpected bug in one section never stops the others."""
    try:
        return func(*args)
    except Exception as exc:  # noqa: BLE001 - deliberate catch-all, reported as CRITICAL
        findings.add(CRITICAL, "INTERNAL", f"Audit step '{name}' crashed: {type(exc).__name__}: {exc}")
        md.p(f"**Audit step '{name}' crashed:** `{type(exc).__name__}: {exc}`")
        return None


def build_summary(findings: Findings, ds: Dataset) -> Markdown:
    md = Markdown()
    status = "FAIL (critical findings)" if findings.count(CRITICAL) else (
        "PASS with warnings" if findings.count(WARNING) else "PASS")
    md.lines += ["# Twiggy Genie - Dataset Audit", "",
                 "_Generated by `scripts/audit_dataset.py`. Do not edit by hand; re-run the script._", ""]
    md.p(f"**Dataset directory:** `{display_path(ds.dataset_dir)}`")
    md.p(f"**Overall status:** {status}")
    md.table(["Level", "Meaning", "Count"], [
        [CRITICAL, "data cannot be trusted / item unusable (non-zero exit code)", findings.count(CRITICAL)],
        [WARNING, "loadable but unusual or risky; needs a decision", findings.count(WARNING)],
        [DOC, "README disagrees with the data (not corruption)", findings.count(DOC)],
        [INFO, "neutral observation", findings.count(INFO)],
    ])
    md.h(2, "Key facts")
    md.bullets(findings.headlines or ["(none)"])
    md.h(2, "All findings")
    for level in LEVEL_ORDER:
        items = findings.of(level)
        md.h(3, f"{level} ({len(items)})")
        if items:
            md.table(["Section", "Message"], [[f.section, f.message] for f in items])
        else:
            md.p("None.")
    return md


def parse_args(argv: Optional[List[str]]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Audit the Twiggy Genie dataset (read-only) and write a Markdown report.")
    ap.add_argument("--dataset-dir", default=str(DEFAULT_DATASET_DIR),
                    help="Directory containing the six dataset files (default: dataset/twiggy_genie_v1).")
    ap.add_argument("--report", default=str(DEFAULT_REPORT),
                    help="Markdown report path (default: docs/DATASET_AUDIT.md).")
    return ap.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles default to cp1252
        except (AttributeError, ValueError):
            pass
    args = parse_args(argv)
    dataset_dir = Path(args.dataset_dir).expanduser().resolve()
    report_path = Path(args.report).expanduser().resolve()
    try:
        report_path.relative_to(dataset_dir)
        print("ERROR: refusing to write the report inside the dataset directory (source files must stay untouched).",
              file=sys.stderr)
        return 2
    except ValueError:
        pass

    findings = Findings()
    body = Markdown()
    ds = load_dataset(dataset_dir, findings)

    safe_run("A", audit_files_and_schema, findings, body, ds, findings, body)
    parsed_restaurants = safe_run("B", audit_restaurants, findings, body, ds.restaurants_json, findings, body) or []
    restaurant_ids = {r["id"] for r in ds.restaurants_json or []
                      if isinstance(r, dict) and isinstance(r.get("id"), str) and RESTAURANT_ID_RE.match(r["id"])}
    safe_run("C", audit_dishes, findings, body, ds.dishes_json, restaurant_ids, findings, body)
    vocab_info = safe_run("C2", audit_allergens, findings, body, ds, findings, body) or {"json_vocab": set(), "csv_vocab": set()}
    safe_run("C3", audit_name_heuristics, findings, body, ds.dishes_json, vocab_info["json_vocab"], findings, body)
    safe_run("D", audit_json_vs_csv, findings, body, ds, findings, body)
    safe_run("E", audit_injection, findings, body, ds.restaurants_json, ds.dishes_json, ds.intents,
             ds.files["README.md"].text, findings, body)
    restaurant_cities = {r["city"] for r in ds.restaurants_json or []
                         if isinstance(r, dict) and isinstance(r.get("city"), str) and not is_blank(r["city"])}
    safe_run("F", audit_intents, findings, body, ds.intents, restaurant_cities, vocab_info["json_vocab"], findings, body)
    safe_run("G", audit_geometry, findings, body, parsed_restaurants, findings, body)
    safe_run("H", audit_readme, findings, body, ds, findings, body)

    report = build_summary(findings, ds)
    report.lines += body.lines
    try:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        with open(report_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(report.render())
    except OSError as exc:
        print(f"ERROR: cannot write report to {report_path}: {exc}", file=sys.stderr)
        return 2

    print("=" * 72)
    print("TWIGGY GENIE DATASET AUDIT")
    print("=" * 72)
    print(f"Dataset : {display_path(dataset_dir)}")
    print(f"Report  : {display_path(report_path)}")
    print("-" * 72)
    for line in findings.headlines:
        print(f"  * {line}")
    print("-" * 72)
    print(f"CRITICAL: {findings.count(CRITICAL)}   WARNING: {findings.count(WARNING)}   "
          f"DOC: {findings.count(DOC)}   INFO: {findings.count(INFO)}")
    for level in (CRITICAL, WARNING, DOC):
        for f in findings.of(level):
            print(f"  [{level}] ({f.section}) {f.message}")
    verdict = "FAIL" if findings.count(CRITICAL) else "PASS"
    print("-" * 72)
    print(f"RESULT: {verdict} (exit code {1 if findings.count(CRITICAL) else 0})")
    return 1 if findings.count(CRITICAL) else 0


if __name__ == "__main__":
    sys.exit(main())
