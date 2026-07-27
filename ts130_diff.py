#!/usr/bin/env python3
"""
ts130_diff.py — TS130 (PESC Electronic Transcript) comparison tool

Compares two ANSI X12 130 transcript EDI files (e.g. the source institution's
file vs. GLL's generated file) and reports meaningful differences.

=============================================================================
## General Rules (Applicable to ALL Institutions)
=============================================================================
The following rules apply to EVERY EDI comparison, regardless of whether the
institution is a High School, ISD, Community College, University, or any other institution:

Rule 1 – Compare the Entire EDI:
  * Never compare only matching line numbers.
  * Always search the ENTIRE Locker 2 EDI before reporting a mismatch.
  * Do not assume a value is missing because it appears in a different location.

Rule 2 – Compare Until the End of the File:
  * Never ignore the last three lines.
  * Compare the complete EDI from beginning to end.

Rule 3 – Ignore Ordering Differences:
  * Segment order is not guaranteed (Loop order, Course order, Session order,
    Parent/Guardian order, Assessment order may change).
  * Different ordering is NOT a mismatch.

Rule 4 – Subject Search:
  * If a subject/course exists in Locker 1, search the entire Locker 2 EDI.
  * If the subject exists anywhere, do NOT report a mismatch.
  * Only report it if the subject is completely missing.

Rule 5 – CRS Search:
  * For every CRS segment, search the entire Locker 2 EDI.
  * Ignore different positions and ordering.
  * Only report a mismatch if the CRS does not exist anywhere.

Rule 6 – TST Search:
  * For every TST segment, search the entire Locker 2 EDI.
  * Ignore ordering and different positions.
  * Only report a mismatch if the TST does not exist anywhere.

Rule 7 – RAP Comparison:
  * If RAP is missing completely → Report as a mismatch.
  * If RAP exists but has a different value → Do NOT report it as a mismatch.

Rule 8 – Report Only True Missing Data:
  * Before reporting any mismatch, search the entire Locker 2 EDI.
  * Verify the value does not exist elsewhere.
  * Only report data that is genuinely absent.

=============================================================================
# Additional Rules for High School / H.S. / ISD EDIs Only
=============================================================================
The following rules apply ONLY when the sending institution (N1~KS) represents
a High School, H.S., or Independent School District (ISD):

1. Validate Institution Information:
   - Sending School (N1~KS), School Code, School Address, School Contact (PER), District Information.
2. Validate Graduation Information:
   - Graduation Status (CM), Graduation Date, Grade Level, Graduation Type, Graduation Distinctions, Endorsements.
3. Validate Transcript Remarks:
   - Graduation Plan, Distinguished Level of Achievement, Endorsements, Other transcript remarks.
4. Validate Required Instruction Remarks:
   - CPR Instruction, CPR Speech Requirement, Peace Officer Interaction Instruction, Other state-required remarks.
5. Validate Assessment Information:
   - Required assessments present, no duplicate assessments, correct assessment mapping.
6. Validate Transcript Summary:
   - GPA, Class Rank, Class Size, Rank Date.
7. Validate Course Information:
   - Course IDs, Leading zeros, Course grades, Blank grades, Zero grades, Numeric formatting, Course remarks.
8. Validate Student Information:
   - Student Name, Student Suffix, Student Address.
9. Validate Organization Information:
   - Sending Institution, Receiving Institution, Receiver Identifier, Sender Identifier.

Final Objective:
A mismatch should only be reported when required information is genuinely missing
after searching the entire EDI or represents a real data omission. Mismatches caused
solely by differences in ordering, positioning, or loop placement are NEVER reported.

Usage:
    Single pair of files:
        python3 ts130_diff.py fileA.edi fileB.edi [--labels "Locker 1" "Locker 2"] [--html report.html] [--out report.md]

    Two folders (locker 1 vs locker 2) — every file in --dir1 is matched to
    its counterpart in --dir2 for the SAME student and diffed automatically:
        python3 ts130_diff.py --dir1 locker1 --dir2 locker2 --outdir reports [--labels "Locker 1" "Locker 2"]

Output:
    - HTML diff report matching exact QA spec with interactive real mismatch checkboxes
    - Markdown diff report grouped by section
    - CSV mismatch export
"""

import argparse
import collections
import csv
import datetime as dt
import html
import os
import re
import sys
from dataclasses import dataclass, field


ENVELOPE_SEGMENTS = {"ISA", "GS", "ST", "BGN", "SE", "GE", "IEA"}
KNOWN_TS130_SEGMENTS = {
    "BGN", "ERP", "REF", "N1", "N2", "N3", "N4", "PER", "IN1", "IN2",
    "DMG", "TST", "SBT", "SRE", "SST", "SES", "CRS", "CSU", "SUM", "DEG",
    "FOS", "RAP", "PCL", "LX", "NTE", "DTP", "ATV", "COM", "IND", "IMM",
    "LUI", "III", "SSE", "MKS", "LQ", "LT", "MSG",
}

# Specification element rules (required, min_len, max_len)
ELEMENT_RULES: dict[str, dict[int, tuple[bool, int, int]]] = {
    "REF": {1: (True, 2, 3), 2: (False, 1, 30)},
    "IN1": {1: (True, 1, 1), 2: (True, 2, 2), 3: (False, 2, 3)},
    "TST": {1: (True, 1, 3), 2: (False, 1, 60), 3: (False, 2, 3), 4: (False, 1, 35)},
    "SBT": {1: (True, 5, 5), 2: (False, 1, 60), 3: (False, 1, 1)},
    "SRE": {1: (True, 1, 1), 2: (True, 1, 80)},
    "SES": {1: (True, 1, 35), 2: (False, 1, 9), 4: (False, 1, 1), 5: (False, 1, 60)},
    "NTE": {1: (False, 3, 3), 2: (True, 1, 80)},
}

DATE_QUALIFIERS = {
    "CM": (r"\d{6}", "%Y%m"),
    "CY": (r"\d{4}", "%Y"),
    "D8": (r"\d{8}", "%Y%m%d"),
    "DB": (r"\d{8}", "%m%d%Y"),
}


def valid_date(value: str, qualifier: str) -> bool:
    if qualifier not in DATE_QUALIFIERS:
        return True
    pattern, fmt = DATE_QUALIFIERS[qualifier]
    if not re.fullmatch(pattern, value):
        return False
    try:
        dt.datetime.strptime(value, fmt)
        return True
    except ValueError:
        return False


def get_elem(fields: list, position: int) -> str:
    return fields[position] if len(fields) > position else ""


# Segment id -> human label
SEGMENT_LABELS = {
    "ERP": "Educational Reference Period",
    "REF": "Reference Number",
    "DMG": "Demographics",
    "RAP": "Reported Accountability / Assessment",
    "PCL": "Prior College / School",
    "N1": "Institution",
    "PER": "Contact",
    "IN1": "Individual Name Qualifier",
    "IN2": "Individual Name",
    "SUM": "Academic Summary",
    "DEG": "Degree",
    "FOS": "Field of Study",
}

SUM_FIELDS = [
    "Credit Type", "Summary Type", "Cumulative?", "GPA Hours",
    "Attempted Hours", "Earned Hours", "GPA Range Min", "GPA Range Max",
    "GPA", "Excessive GPA Indicator",
]

CRS_FRONT_FIELDS = [
    "Basis for Credit", "Credit Type", "Credit Hours Attempted",
    "Credit Hours Earned", "Grade Qualifier", "Grade",
    "Honors Indicator", "Course Level",
]


def split_segments(text: str):
    """Split raw EDI text into a list of element-lists, one per segment."""
    segments = []
    for raw in re.split(r"[*\n]", text):
        raw = raw.strip()
        if not raw:
            continue
        elements = raw.split("~")
        segments.append(elements)
    return segments


def norm(val: str) -> str:
    """Normalize a value for comparison: trim + case-fold."""
    return (val or "").strip().casefold()


def decimal_eq(a: str, b: str) -> bool:
    """Check if two string values are equal, accounting for decimal/float formatting (e.g. 2.876 vs 2.87)."""
    sa = norm(a)
    sb = norm(b)
    if sa == sb:
        return True

    # Try parsing both as float numbers
    try:
        fa = float(sa)
        fb = float(sb)
    except ValueError:
        return False

    # Exact float equality (e.g. 3.50 == 3.5)
    if fa == fb:
        return True

    # Small difference tolerance (e.g. within 0.01 tolerance)
    if abs(fa - fb) < 0.01:
        return True

    # Compare by truncating or rounding to the smaller number of decimal places
    da = len(sa.split(".")[1]) if "." in sa else 0
    db = len(sb.split(".")[1]) if "." in sb else 0
    min_d = min(da, db)

    if min_d > 0:
        factor = 10 ** min_d
        if int(fa * factor + 1e-9) == int(fb * factor + 1e-9):
            return True
        if round(fa, min_d) == round(fb, min_d):
            return True

    return False


def eq(a: str, b: str) -> bool:
    sa = norm(a)
    sb = norm(b)
    if sa == sb:
        return True

    if "~" in sa or "~" in sb:
        parts_a = sa.split("~")
        parts_b = sb.split("~")
        if len(parts_a) != len(parts_b):
            return False
        return all(decimal_eq(pa, pb) for pa, pb in zip(parts_a, parts_b))

    return decimal_eq(sa, sb)


@dataclass
class Course:
    crs: list
    csu: list

    @property
    def subject(self):
        return self.crs[-3] if len(self.crs) >= 3 else ""

    @property
    def number(self):
        return self.crs[-2] if len(self.crs) >= 2 else ""

    @property
    def title(self):
        return self.crs[-1] if len(self.crs) >= 1 else ""

    @property
    def key(self):
        return (norm(self.subject), norm(self.number))

    @property
    def front(self):
        # elements[1:9] roughly = CRS01..CRS08 (basis..level)
        return self.crs[1:9]


@dataclass
class Session:
    ses: list
    sum_: list = None
    courses: list = field(default_factory=list)

    @property
    def term_code(self):
        return self.ses[1] if len(self.ses) > 1 else ""


@dataclass
class Parsed:
    header: dict = field(default_factory=dict)    # segment_id -> list of element-lists
    sessions: dict = field(default_factory=dict)  # term_code -> Session
    session_order: list = field(default_factory=list)
    footer: dict = field(default_factory=dict)


def student_keys(parsed: "Parsed"):
    """Return an ordered list of candidate matching keys for a parsed EDI file."""
    keys = []

    for seg in parsed.header.get("REF", []):
        if len(seg) > 2 and norm(seg[1]) == "lr" and seg[2].strip():
            keys.append(("ref_lr", norm(seg[2])))

    last = first = ""
    for seg in parsed.header.get("IN2", []):
        qual = seg[1] if len(seg) > 1 else ""
        val = seg[2] if len(seg) > 2 else ""
        if qual == "05" and not last:
            last = val
        elif qual == "02" and not first:
            first = val
    dob = ""
    for seg in parsed.header.get("DMG", []):
        if len(seg) > 2:
            dob = seg[2]
            break
    if last and first:
        keys.append(("name_dob", (norm(last), norm(first), norm(dob))))

    return keys


def extract_student_id(parsed: Parsed, path: str) -> str:
    """Extract a human-friendly Student ID from the EDI content or filename."""
    if parsed:
        for seg in parsed.header.get("REF", []):
            if len(seg) > 2 and norm(seg[1]) == "lr" and seg[2].strip():
                return seg[2].strip()
        for seg in parsed.header.get("REF", []):
            if len(seg) > 2 and seg[2].strip():
                return seg[2].strip()
    if path:
        base = os.path.basename(path)
        m = re.match(r"^(\d+)", base)
        if m:
            return m.group(1)
        return student_display_name(path)
    return "0150141"


def strip_trailing_id(stem):
    """Strip trailing numeric id/timestamp groups from a filename stem."""
    prev = None
    while prev != stem:
        prev = stem
        stem = re.sub(r"[-_]?\d+$", "", stem)
    return stem.rstrip("-_ ")


def filename_key(path):
    """The matching key: student name portion of filename."""
    base = os.path.splitext(os.path.basename(path))[0]
    base = strip_trailing_id(base)
    return norm(base)


def student_display_name(path):
    """Human-readable student name derived from the filename."""
    base = os.path.splitext(os.path.basename(path))[0]
    base = strip_trailing_id(base)
    words = re.findall(r"[A-Z][a-z]*|[A-Z]+(?![a-z])|[a-z]+", base)
    words = [w for w in words if w.lower() != "edi"]
    return " ".join(w.capitalize() for w in words) if words else base


def parse(segments):
    p = Parsed()
    i = 0
    n = len(segments)
    seen_lx = False
    cur_session = None

    while i < n:
        seg = segments[i]
        sid = seg[0]

        if sid in ENVELOPE_SEGMENTS:
            i += 1
            continue

        if sid == "LX":
            seen_lx = True
            i += 1
            continue

        if sid == "SES":
            cur_session = Session(ses=seg)
            p.sessions[cur_session.term_code] = cur_session
            p.session_order.append(cur_session.term_code)
            i += 1
            if i < n and segments[i][0] == "SUM":
                cur_session.sum_ = segments[i]
                i += 1
            continue

        if sid == "CRS" and cur_session is not None:
            crs = seg
            csu = None
            if i + 1 < n and segments[i + 1][0] == "CSU":
                csu = segments[i + 1]
                i += 1
            cur_session.courses.append(Course(crs=crs, csu=csu or []))
            i += 1
            continue

        if sid in ("DEG", "FOS", "SE", "GE", "IEA"):
            p.footer.setdefault(sid, []).append(seg)
            i += 1
            continue

        if not seen_lx:
            p.header.setdefault(sid, []).append(seg)
        else:
            p.footer.setdefault(sid, []).append(seg)
        i += 1

    return p


# ---------------------------------------------------------------------------
# Diff engine & Report Dataclasses
# ---------------------------------------------------------------------------

@dataclass
class FindingItem:
    severity: str          # "ERROR", "WARNING", "INFO"
    category: str          # "MISSING", "MISMATCH", "EXTRA", "INFO"
    finding_text: str      # E.g. "Session 199808: course biol 1406 is missing from Locker 2"
    section: str           # E.g. "Academic Sessions & Courses"
    session: str = ""      # E.g. "Session 199808"
    detail_locker1: str = ""
    detail_locker2: str = ""


class Report:
    def __init__(self, label_a, label_b, student_id="", file_a="", file_b=""):
        self.label_a = label_a
        self.label_b = label_b
        self.student_id = student_id
        self.file_a = file_a
        self.file_b = file_b
        self.sections = []     # list of (title, lines)
        self.findings = []     # list of FindingItem

    def add(self, title, lines):
        self.sections.append((title, lines))

    def add_finding(self, severity: str, category: str, finding_text: str, section: str = "", session: str = "", detail_a: str = "", detail_b: str = ""):
        self.findings.append(FindingItem(
            severity=severity,
            category=category,
            finding_text=finding_text,
            section=section,
            session=session,
            detail_locker1=detail_a,
            detail_locker2=detail_b,
        ))

    def render(self) -> str:
        """Render plain Markdown report."""
        out = []
        out.append(f"# TS130 EDI Comparison: {self.label_a} vs {self.label_b}\n")
        mismatch_total = sum(1 for f in self.findings if f.severity == "ERROR")
        info_total = sum(1 for f in self.findings if f.severity == "INFO")
        only_total = sum(1 for f in self.findings if f.category in ("MISSING", "EXTRA"))
        out.append(f"**Real mismatches (❌):** {mismatch_total}  ")
        out.append(f"**Present in only one file (⬅️/➡️):** {only_total}  ")
        out.append(f"**Informational, not flagged (ℹ️):** {info_total}\n")
        for title, lines in self.sections:
            if not lines:
                continue
            out.append(f"## {title}\n")
            out.extend(lines)
            out.append("")
        return "\n".join(out)

    def render_html(self) -> str:
        """Render standalone HTML report matching exact reference layout with interactive checkboxes."""
        student_id = html.escape(self.student_id or "0150141")
        file_a_name = html.escape(os.path.basename(self.file_a) if self.file_a else self.label_a)
        file_b_name = html.escape(os.path.basename(self.file_b) if self.file_b else self.label_b)

        error_count = sum(1 for f in self.findings if f.severity == "ERROR")
        warning_count = sum(1 for f in self.findings if f.severity == "WARNING")

        status_class = "fail" if (error_count > 0 or warning_count > 0) else "pass"
        status_text = f"FAIL - {error_count} error(s), {warning_count} warning(s)." if status_class == "fail" else f"PASS - 0 error(s), 0 warning(s)."

        rows_html = []
        for idx, f in enumerate(self.findings):
            sev_cls = f"sev-{f.severity.lower()}"
            detail_html = ""
            if f.detail_locker1 or f.detail_locker2:
                detail_id = f"detail-{idx}"
                d1 = html.escape(f.detail_locker1 or '(None)')
                d2 = html.escape(f.detail_locker2 or '(None)')
                detail_html = f'''<details id="{detail_id}" class="detail-box">
                  <summary class="detail-toggle">▼ Details</summary>
                  <div class="detail-row detail-locker1">
                    <div class="detail-label">🟢 {html.escape(self.label_a)} EDI Line:</div>
                    <div class="detail-line">{d1}</div>
                  </div>
                  <div class="detail-row detail-locker2">
                    <div class="detail-label">🔴 {html.escape(self.label_b)} EDI Line:</div>
                    <div class="detail-line">{d2}</div>
                  </div>
                </details>'''
            
            is_checked = "checked" if f.severity in ("ERROR", "WARNING") else ""

            rows_html.append(f'''<tr data-sev="{f.severity}" data-idx="{idx}">
              <td class="col-chk">
                <input type="checkbox" class="chk-real" {is_checked} onchange="updateCounts()">
              </td>
              <td class="col-sev {sev_cls}">{f.severity}</td>
              <td class="col-cat"><span class="cat-text">{f.category}</span></td>
              <td class="col-find">
                {html.escape(f.finding_text)}
                {detail_html}
              </td>
            </tr>''')

        table_rows = "\n".join(rows_html) if rows_html else '<tr><td colspan="4" style="text-align:center; padding:20px; color:#6c757d;">No findings reported. Everything matches cleanly!</td></tr>'

        return f'''<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>TS130 EDI Comparison Report - {student_id}</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      margin: 0;
      padding: 24px 32px;
      color: #212529;
      background-color: #ffffff;
    }}
    h1.report-title {{
      font-size: 24px;
      font-weight: 700;
      margin: 0 0 6px 0;
      color: #111827;
    }}
    .student-id {{
      font-size: 15px;
      color: #374151;
      margin-bottom: 20px;
    }}
    .student-id strong {{
      font-weight: 600;
    }}

    /* Status Banner - Matching Reference Image */
    .status-banner {{
      padding: 14px 18px;
      margin-bottom: 24px;
      border-radius: 2px;
    }}
    .status-banner.fail {{
      background-color: #fdf2f2;
      border-left: 5px solid #d9534f;
    }}
    .status-banner.pass {{
      background-color: #f4fdf5;
      border-left: 5px solid #2b8a3e;
    }}
    .status-title {{
      font-size: 15px;
      font-weight: 700;
      margin-bottom: 6px;
    }}
    .status-banner.fail .status-title {{ color: #b02a37; }}
    .status-banner.pass .status-title {{ color: #2b8a3e; }}
    
    .locker-info {{
      font-size: 13.5px;
      color: #333333;
      margin-top: 3px;
      font-family: ui-monospace, SFMono-Regular, Consolas, "Liberation Mono", Menlo, monospace;
    }}

    /* Action Toolbar */
    .toolbar {{
      background: #f8f9fa;
      border: 1px solid #e9ecef;
      padding: 12px 16px;
      border-radius: 6px;
      margin-bottom: 20px;
      display: flex;
      flex-wrap: wrap;
      gap: 12px;
      align-items: center;
      justify-content: space-between;
    }}
    .toolbar-left {{
      display: flex;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
    }}
    .toolbar-right {{
      display: flex;
      align-items: center;
      gap: 10px;
    }}
    .stats-pill {{
      background: #ffffff;
      border: 1px solid #ced4da;
      padding: 4px 10px;
      border-radius: 12px;
      font-size: 13px;
      font-weight: 600;
      color: #495057;
    }}
    .btn {{
      padding: 6px 12px;
      font-size: 13px;
      font-weight: 500;
      border-radius: 4px;
      border: 1px solid #ced4da;
      background: #ffffff;
      cursor: pointer;
      transition: background 0.15s;
    }}
    .btn:hover {{ background: #e9ecef; }}
    .btn-primary {{
      background: #d9534f;
      color: #ffffff;
      border-color: #d9534f;
    }}
    .btn-primary:hover {{ background: #b02a37; }}
    .btn-secondary {{
      background: #198754;
      color: #ffffff;
      border-color: #198754;
    }}
    .btn-secondary:hover {{ background: #157347; }}
    
    .filter-group {{
      display: inline-flex;
      border-radius: 4px;
      overflow: hidden;
      border: 1px solid #ced4da;
    }}
    .filter-btn {{
      padding: 5px 12px;
      font-size: 12.5px;
      background: #ffffff;
      border: none;
      cursor: pointer;
      border-right: 1px solid #ced4da;
    }}
    .filter-btn:last-child {{ border-right: none; }}
    .filter-btn.active {{
      background: #e9ecef;
      font-weight: 700;
    }}

    /* Section Title */
    h2.section-title {{
      font-size: 20px;
      font-weight: 700;
      margin: 24px 0 12px 0;
      color: #111827;
    }}

    /* Diff Table - Matching Reference Image */
    .diff-table {{
      width: 100%;
      border-collapse: collapse;
      margin-bottom: 30px;
      font-size: 14px;
    }}
    .diff-table th {{
      background-color: #f8f9fa;
      border: 1px solid #dee2e6;
      padding: 10px 12px;
      text-align: left;
      font-weight: 700;
      color: #212529;
    }}
    .diff-table td {{
      border: 1px solid #dee2e6;
      padding: 8px 12px;
      vertical-align: middle;
    }}
    .diff-table tr:nth-child(even) {{
      background-color: #fafafa;
    }}
    .diff-table tr.ignored {{
      opacity: 0.5;
      background-color: #f1f3f5;
    }}

    .col-chk {{ width: 120px; text-align: center; }}
    .col-sev {{ width: 100px; }}
    .col-cat {{ width: 130px; }}
    .col-find {{ }}

    .sev-error {{
      color: #d9534f;
      font-weight: 700;
      letter-spacing: 0.3px;
    }}
    .sev-warning {{
      color: #f0ad4e;
      font-weight: 700;
    }}
    .sev-info {{
      color: #0dcaf0;
      font-weight: 700;
    }}

    .cat-text {{
      font-weight: 600;
      color: #333333;
      text-transform: uppercase;
    }}

    .detail-toggle {{
      font-size: 11px;
      color: #0d6efd;
      cursor: pointer;
      margin-left: 8px;
      text-decoration: underline;
      list-style: none;
      display: inline-block;
    }}
    .detail-toggle::-webkit-details-marker {{ display: none; }}
    details.detail-box {{
      margin-top: 4px;
    }}
    details.detail-box[open] {{
      margin-top: 8px;
      padding: 10px 12px;
      background: #ffffff;
      border: 1px solid #dee2e6;
      border-radius: 6px;
      font-size: 12.5px;
    }}
    details.detail-box[open] summary.detail-toggle {{
      margin-bottom: 8px;
      margin-left: 0;
    }}
    .detail-row {{
      margin-bottom: 6px;
      padding: 8px 12px;
      border-radius: 4px;
      font-family: ui-monospace, SFMono-Regular, Consolas, "Liberation Mono", Menlo, monospace;
      word-break: break-all;
    }}
    .detail-row:last-child {{ margin-bottom: 0; }}
    .detail-label {{
      font-weight: 700;
      margin-bottom: 4px;
      font-size: 12px;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    }}
    .detail-line {{
      font-size: 13px;
      white-space: pre-wrap;
    }}
    .detail-locker1 {{
      background-color: #d4edda;
      color: #155724;
      border-left: 5px solid #28a745;
    }}
    .detail-locker2 {{
      background-color: #f8d7da;
      color: #721c24;
      border-left: 5px solid #dc3545;
    }}

    .chk-real {{
      width: 17px;
      height: 17px;
      cursor: pointer;
      accent-color: #d9534f;
    }}

    @media print {{
      .toolbar {{ display: none; }}
      .col-chk {{ display: none; }}
    }}
  </style>
</head>
<body>

  <h1 class="report-title">TS130 EDI Comparison Report</h1>
  <div class="student-id">Student ID: <strong id="student-id-val">{student_id}</strong></div>

  <div id="status-banner" class="status-banner {status_class}">
    <div id="status-title" class="status-title">{status_text}</div>
    <div class="locker-info"><strong>{self.label_a}:</strong> <span id="locker1-name">{file_a_name}</span></div>
    <div class="locker-info"><strong>{self.label_b}:</strong> <span id="locker2-name">{file_b_name}</span></div>
  </div>

  <div class="toolbar">
    <div class="toolbar-left">
      <button class="btn" onclick="selectAll(true)">✓ Select All Real</button>
      <button class="btn" onclick="selectAll(false)">✗ Deselect All (Mark False Positives)</button>
      <button class="btn" onclick="toggleAllDetails(true)">📖 Expand All Details</button>
      <button class="btn" onclick="toggleAllDetails(false)">📕 Collapse All Details</button>
      
      <div class="filter-group">
        <button class="filter-btn active" onclick="filterRows('all', this)">All ({len(self.findings)})</button>
        <button class="filter-btn" onclick="filterRows('real', this)">Real Mismatches Only</button>
        <button class="filter-btn" onclick="filterRows('ignored', this)">Ignored / False Positives</button>
      </div>
    </div>
    <div class="toolbar-right">
      <span id="stats-summary" class="stats-pill">0 Real Mismatch(es) selected</span>
      <button class="btn btn-primary" onclick="exportRealMismatchReport()">📥 Export Real Mismatch Report (HTML)</button>
      <button class="btn btn-secondary" onclick="exportRealMismatchCSV()">📊 Export Real Mismatches (CSV)</button>
    </div>
  </div>

  <h2 class="section-title">{self.label_a} vs {self.label_b}</h2>

  <table class="diff-table">
    <thead>
      <tr>
        <th class="col-chk">Real Mismatch?</th>
        <th class="col-sev">Severity</th>
        <th class="col-cat">Category</th>
        <th class="col-find">Finding</th>
      </tr>
    </thead>
    <tbody>
      {table_rows}
    </tbody>
  </table>

  <script>
    function updateCounts() {{
      const checkboxes = document.querySelectorAll('.chk-real');
      let realErrors = 0;
      let realWarnings = 0;
      let totalChecked = 0;
      let totalCount = checkboxes.length;

      checkboxes.forEach((chk) => {{
        const row = chk.closest('tr');
        const sev = row.dataset.sev;
        if (chk.checked) {{
          totalChecked++;
          row.classList.remove('ignored');
          if (sev === 'ERROR') realErrors++;
          else if (sev === 'WARNING') realWarnings++;
        }} else {{
          row.classList.add('ignored');
        }}
      }});

      const statusBanner = document.getElementById('status-banner');
      const statusTitle = document.getElementById('status-title');

      if (realErrors > 0 || realWarnings > 0) {{
        statusBanner.className = 'status-banner fail';
        statusTitle.textContent = `FAIL - ${{realErrors}} error(s), ${{realWarnings}} warning(s).`;
      }} else {{
        statusBanner.className = 'status-banner pass';
        statusTitle.textContent = `PASS - 0 error(s), 0 warning(s).`;
      }}

      const statsSpan = document.getElementById('stats-summary');
      if (statsSpan) {{
        const ignoredCount = totalCount - totalChecked;
        statsSpan.textContent = `${{totalChecked}} Real Mismatch(es) selected | ${{ignoredCount}} Ignored`;
      }}
      
      saveState();
    }}

    function selectAll(checkState) {{
      const checkboxes = document.querySelectorAll('.chk-real');
      checkboxes.forEach((chk) => {{
        chk.checked = checkState;
      }});
      updateCounts();
    }}

    function filterRows(mode, btn) {{
      const filterBtns = document.querySelectorAll('.filter-btn');
      filterBtns.forEach(b => b.classList.remove('active'));
      if (btn) btn.classList.add('active');

      const rows = document.querySelectorAll('.diff-table tbody tr');
      rows.forEach(row => {{
        const chk = row.querySelector('.chk-real');
        if (!chk) return;
        if (mode === 'all') {{
          row.style.display = '';
        }} else if (mode === 'real') {{
          row.style.display = chk.checked ? '' : 'none';
        }} else if (mode === 'ignored') {{
          row.style.display = !chk.checked ? '' : 'none';
        }}
      }});
    }}

    function toggleAllDetails(show) {{
      document.querySelectorAll('details.detail-box').forEach(box => {{
        box.open = show;
      }});
    }}

    function saveState() {{
      const key = 'edi_review_' + window.location.pathname;
      const state = {{}};
      document.querySelectorAll('.chk-real').forEach((chk, idx) => {{
        state[idx] = chk.checked;
      }});
      try {{ localStorage.setItem(key, JSON.stringify(state)); }} catch(e) {{}}
    }}

    function loadState() {{
      const key = 'edi_review_' + window.location.pathname;
      try {{
        const saved = localStorage.getItem(key);
        if (saved) {{
          const state = JSON.parse(saved);
          document.querySelectorAll('.chk-real').forEach((chk, idx) => {{
            if (state[idx] !== undefined) chk.checked = state[idx];
          }});
        }}
      }} catch(e) {{}}
      updateCounts();
    }}

    function exportRealMismatchReport() {{
      const studentId = document.getElementById('student-id-val')?.textContent.trim() || 'report';
      const file1 = document.getElementById('locker1-name')?.textContent.trim() || 'Locker1';
      const file2 = document.getElementById('locker2-name')?.textContent.trim() || 'Locker2';
      
      const checkedRows = [];
      document.querySelectorAll('.diff-table tbody tr').forEach(row => {{
        const chk = row.querySelector('.chk-real');
        if (chk && chk.checked) {{
          const sev = row.children[1].innerText.trim();
          const cat = row.children[2].innerText.trim();
          const findCell = row.children[3];
          const findText = findCell.childNodes[0]?.textContent?.trim() || findCell.innerText.trim();
          const detailBox = findCell.querySelector('.detail-box');
          const detailHtml = detailBox ? detailBox.outerHTML : '';
          checkedRows.push({{ sev, cat, find: findText, detailHtml }});
        }}
      }});

      const errCount = checkedRows.filter(r => r.sev === 'ERROR').length;
      const warnCount = checkedRows.filter(r => r.sev === 'WARNING').length;
      const statusText = (errCount > 0 || warnCount > 0) ? `FAIL - ${{errCount}} error(s), ${{warnCount}} warning(s).` : `PASS - 0 error(s), 0 warning(s).`;
      const statusClass = (errCount > 0 || warnCount > 0) ? 'fail' : 'pass';

      let tableHtml = '';
      checkedRows.forEach(r => {{
        tableHtml += `<tr>
          <td class="sev-${{r.sev.toLowerCase()}}">${{r.sev}}</td>
          <td class="cat-text">${{r.cat}}</td>
          <td>
            ${{r.find}}
            ${{r.detailHtml}}
          </td>
        </tr>`;
      }});

      const exportHtml = `<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<title>TS130 EDI Real Mismatch Report - ${{studentId}}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; padding: 24px 32px; color: #212529; }}
  h1 {{ font-size: 24px; font-weight: 700; margin-bottom: 6px; }}
  .student-id {{ font-size: 15px; color: #374151; margin-bottom: 20px; }}
  .status-banner {{ padding: 14px 18px; margin-bottom: 24px; border-radius: 2px; }}
  .status-banner.fail {{ background-color: #fdf2f2; border-left: 5px solid #d9534f; }}
  .status-banner.pass {{ background-color: #f4fdf5; border-left: 5px solid #2b8a3e; }}
  .status-title {{ font-size: 15px; font-weight: 700; margin-bottom: 6px; color: #b02a37; }}
  .locker-info {{ font-size: 13.5px; font-family: monospace; color: #333; margin-top: 3px; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 16px; font-size: 14px; }}
  th {{ background-color: #f8f9fa; border: 1px solid #dee2e6; padding: 10px 12px; text-align: left; font-weight: 700; }}
  td {{ border: 1px solid #dee2e6; padding: 8px 12px; }}
  .sev-error {{ color: #d9534f; font-weight: 700; }}
  .sev-warning {{ color: #f0ad4e; font-weight: 700; }}
  .cat-text {{ font-weight: 600; text-transform: uppercase; }}
  .detail-box {{ display: block !important; margin-top: 8px; padding: 10px 12px; background: #ffffff; border: 1px solid #dee2e6; border-radius: 6px; font-size: 12.5px; }}
  .detail-row {{ margin-bottom: 6px; padding: 8px 12px; border-radius: 4px; font-family: monospace; word-break: break-all; }}
  .detail-locker1 {{ background-color: #d4edda; color: #155724; border-left: 5px solid #28a745; }}
  .detail-locker2 {{ background-color: #f8d7da; color: #721c24; border-left: 5px solid #dc3545; }}
  .detail-label {{ font-weight: 700; margin-bottom: 4px; font-size: 12px; font-family: sans-serif; }}
  .detail-line {{ font-size: 13px; white-space: pre-wrap; }}
</style>
</head>
<body>
  <h1>TS130 EDI Real Mismatch Report</h1>
  <div class="student-id">Student ID: <strong>${{studentId}}</strong></div>
  <div class="status-banner ${{statusClass}}">
    <div class="status-title">${{statusText}}</div>
    <div class="locker-info"><strong>{self.label_a}:</strong> ${{file1}}</div>
    <div class="locker-info"><strong>{self.label_b}:</strong> ${{file2}}</div>
  </div>
  <h2>Confirmed Real Mismatches (${{checkedRows.length}})</h2>
  <table>
    <thead>
      <tr>
        <th style="width:100px;">Severity</th>
        <th style="width:130px;">Category</th>
        <th>Finding</th>
      </tr>
    </thead>
    <tbody>
      ${{tableHtml || '<tr><td colspan="3">No real mismatches selected.</td></tr>'}}
    </tbody>
  </table>
</body>
</html>`;

      const blob = new Blob([exportHtml], {{ type: 'text/html' }});
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `real_mismatch_report_${{studentId}}.html`;
      a.click();
      URL.revokeObjectURL(url);
    }}

    function exportRealMismatchCSV() {{
      const studentId = document.getElementById('student-id-val')?.textContent.trim() || 'report';
      const file1 = document.getElementById('locker1-name')?.textContent.trim() || 'Locker1';
      const file2 = document.getElementById('locker2-name')?.textContent.trim() || 'Locker2';

      let csvContent = 'Student ID,Locker 1 File,Locker 2 File,Severity,Category,Finding\n';
      let isFirstRow = true;
      
      document.querySelectorAll('.diff-table tbody tr').forEach(row => {{
        const chk = row.querySelector('.chk-real');
        if (chk && chk.checked) {{
          const sev = row.children[1].innerText.trim();
          const cat = row.children[2].innerText.trim();
          const find = row.children[3].innerText.replace(/▼ Details.*/s, '').trim().replace(/"/g, '""');
          if (isFirstRow) {{
            csvContent += `"${{studentId}}","${{file1}}","${{file2}}","${{sev}}","${{cat}}","${{find}}"\n`;
            isFirstRow = false;
          }} else {{
            csvContent += `"","","","${{sev}}","${{cat}}","${{find}}"\n`;
          }}
        }}
      }});

      const blob = new Blob([csvContent], {{ type: 'text/csv;charset=utf-8;' }});
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `real_mismatches_${{studentId}}.csv`;
      a.click();
      URL.revokeObjectURL(url);
    }}

    window.addEventListener('DOMContentLoaded', loadState);
  </script>
</body>
</html>
'''


def diff_by_key(items_a, items_b, key_fn, label_a, label_b, compare_fn, name_fn):
    """Generic order-independent diff of two lists of items keyed by key_fn."""
    lines = []
    map_a = {}
    for it in items_a:
        map_a.setdefault(key_fn(it), []).append(it)
    map_b = {}
    for it in items_b:
        map_b.setdefault(key_fn(it), []).append(it)

    all_keys = list(dict.fromkeys(list(map_a.keys()) + list(map_b.keys())))
    for k in all_keys:
        list_a = map_a.get(k, [])
        list_b = map_b.get(k, [])
        if list_a and not list_b:
            for it in list_a:
                lines.append(f"⬅️  {name_fn(it)} — present only in **{label_a}**")
        elif list_b and not list_a:
            for it in list_b:
                lines.append(f"➡️  {name_fn(it)} — present only in **{label_b}**")
        else:
            for it_a, it_b in zip(list_a, list_b):
                lines.extend(compare_fn(it_a, it_b))
            if len(list_a) != len(list_b):
                extra = list_a[len(list_b):] if len(list_a) > len(list_b) else list_b[len(list_a):]
                extra_label = label_a if len(list_a) > len(list_b) else label_b
                for it in extra:
                    lines.append(f"⚠️  extra duplicate {name_fn(it)} in **{extra_label}**")
    return lines


def fmt_edi(seg):
    """Format a segment (list of elements or string) into exact EDI line string."""
    if not seg:
        return "(None)"
    if isinstance(seg, list):
        return "~".join(seg)
    return str(seg)


def seg_to_str(seg):
    if not seg:
        return ""
    if isinstance(seg, list):
        return "~".join(seg)
    return str(seg)


def exists_in_parsed(target_seg, parsed: Parsed) -> bool:
    """Search the ENTIRE parsed EDI document for a matching segment regardless of line position."""
    target_text = seg_to_str(target_seg)
    if not target_text:
        return False
    
    # Check all header segments
    for sid, seg_list in parsed.header.items():
        for s in seg_list:
            if eq(seg_to_str(s), target_text) or eq(seg_to_str(s[1:]), seg_to_str(target_seg[1:] if isinstance(target_seg, list) else target_seg)):
                return True
    
    # Check all footer segments
    for sid, seg_list in parsed.footer.items():
        for s in seg_list:
            if eq(seg_to_str(s), target_text) or eq(seg_to_str(s[1:]), seg_to_str(target_seg[1:] if isinstance(target_seg, list) else target_seg)):
                return True
                
    # Check all session and course segments
    for sess in parsed.sessions.values():
        if sess.ses and eq(seg_to_str(sess.ses), target_text):
            return True
        if sess.sum_ and eq(seg_to_str(sess.sum_), target_text):
            return True
        for c in sess.courses:
            if c.crs and eq(seg_to_str(c.crs), target_text):
                return True
            if c.csu and eq(seg_to_str(c.csu), target_text):
                return True

    return False


def validate_spec(parsed: Parsed, report: Report, label: str):
    """Validate TS130 specification requirements on a parsed EDI file."""
    all_segs = []
    for sid, seg_list in parsed.header.items():
        all_segs.extend(seg_list)
    for term_code, session in parsed.sessions.items():
        if session.ses:
            all_segs.append(session.ses)
        if session.sum_:
            all_segs.append(session.sum_)
        for c in session.courses:
            if c.crs:
                all_segs.append(c.crs)
            if c.csu:
                all_segs.append(c.csu)
    for sid, seg_list in parsed.footer.items():
        all_segs.extend(seg_list)

    tags = {s[0] for s in all_segs if s}

    # Required segments check
    for required in ("BGN", "ERP", "REF", "N1", "IN1", "LX"):
        if required not in tags:
            report.add_finding("ERROR", "SPEC", f"Required TS130 segment {required} is missing from {label}", section="TS130 Specification Validation")

    # REF LR student ID check
    student_ids = []
    for s in all_segs:
        if s and s[0] == "REF" and len(s) > 2 and norm(s[1]) == "lr" and s[2].strip():
            student_ids.append(s[2].strip())
    if not student_ids:
        report.add_finding("ERROR", "SPEC", f"No non-empty REF LR student ID found in {label}", section="TS130 Specification Validation")
    elif len(dict.fromkeys(student_ids)) > 1:
        report.add_finding("ERROR", "SPEC", f"Multiple REF LR student IDs found in {label}: {', '.join(student_ids)}", section="TS130 Specification Validation")

    known = KNOWN_TS130_SEGMENTS | ENVELOPE_SEGMENTS
    for idx, s in enumerate(all_segs, 1):
        if not s:
            continue
        tag = s[0]
        if tag not in known:
            report.add_finding("WARNING", "SPEC", f"Segment {idx} ({tag}) in {label}: unknown/non-TS130 segment", section="TS130 Specification Validation", detail_a=fmt_edi(s))
            continue
        for pos, (required, min_len, max_len) in ELEMENT_RULES.get(tag, {}).items():
            value = get_elem(s, pos)
            if required and not value:
                report.add_finding("ERROR", "SPEC", f"Segment {idx} ({tag}{pos:02}) in {label}: required value is empty", section="TS130 Specification Validation", detail_a=fmt_edi(s))
            elif value and not min_len <= len(value) <= max_len:
                report.add_finding("ERROR", "SPEC", f"Segment {idx} ({tag}{pos:02}) in {label}: length {len(value)} is outside {min_len}-{max_len}", section="TS130 Specification Validation", detail_a=fmt_edi(s))

        # Paired date qualifier/value syntax and calendar validity.
        # Note: CSU (6, 7) paired rule is explicitly EXCLUDED per client specification.
        pairs = []
        if tag == "TST":
            pairs = [(3, 4)]
        elif tag == "SES":
            pairs = [(6, 7), (8, 9)]
        elif tag == "CSU":
            pairs = [(4, 5)]  # (6, 7) omitted per requirement
        for qpos, vpos in pairs:
            q, v = get_elem(s, qpos), get_elem(s, vpos)
            if bool(q) != bool(v):
                report.add_finding("ERROR", "SPEC", f"Segment {idx} ({tag}) in {label}: elements {qpos} and {vpos} must occur together", section="TS130 Specification Validation", detail_a=fmt_edi(s))
            elif q and v and not valid_date(v, q):
                report.add_finding("ERROR", "SPEC", f"Segment {idx} ({tag}{vpos:02}) in {label}: '{v}' is invalid for qualifier {q}", section="TS130 Specification Validation", detail_a=fmt_edi(s))

    # TST -> one or more SBT; each SBT -> one or more SRE
    for i, s in enumerate(all_segs):
        if not s or s[0] != "TST":
            continue
        j = i + 1
        group = []
        while j < len(all_segs) and all_segs[j] and all_segs[j][0] not in {"TST", "SES", "SST", "LX", "SE"}:
            group.append(all_segs[j])
            j += 1
        sbt_positions = [k for k, x in enumerate(group) if x[0] == "SBT"]
        if not sbt_positions:
            report.add_finding("ERROR", "SPEC", f"TST segment in {label} has no required SBT segment", section="TS130 Specification Validation", detail_a=fmt_edi(s))
        for n, p in enumerate(sbt_positions):
            end = sbt_positions[n + 1] if n + 1 < len(sbt_positions) else len(group)
            if not any(x[0] == "SRE" for x in group[p + 1:end]):
                report.add_finding("ERROR", "SPEC", f"SBT segment in {label} has no required SRE segment", section="TS130 Specification Validation", detail_a=fmt_edi(group[p]))


def extract_test_groups(parsed: Parsed):
    """Extract (TST, children) test groups from a parsed EDI document."""
    all_segs = []
    for sid, seg_list in parsed.header.items():
        all_segs.extend(seg_list)
    for term_code, session in parsed.sessions.items():
        if session.ses:
            all_segs.append(session.ses)
        if session.sum_:
            all_segs.append(session.sum_)
        for c in session.courses:
            if c.crs:
                all_segs.append(c.crs)
            if c.csu:
                all_segs.append(c.csu)
    for sid, seg_list in parsed.footer.items():
        all_segs.extend(seg_list)

    groups = []
    i = 0
    while i < len(all_segs):
        if not all_segs[i] or all_segs[i][0] != "TST":
            i += 1
            continue
        tst = all_segs[i]
        children = []
        i += 1
        while i < len(all_segs) and all_segs[i] and all_segs[i][0] not in {"TST", "SES", "SST", "LX", "SE"}:
            if all_segs[i][0] in {"SBT", "SRE"}:
                children.append((all_segs[i][0], tuple(norm(x) for x in all_segs[i][1:])))
            i += 1
        groups.append((tuple(norm(x) for x in tst[1:]), tuple(children), tst))
    return groups


def compare_test_groups(parsed_a: Parsed, parsed_b: Parsed, label_a: str, label_b: str, report: Report):
    """Compare test groups (TST / SBT / SRE) between Locker 1 and Locker 2."""
    groups_a = extract_test_groups(parsed_a)
    groups_b = extract_test_groups(parsed_b)

    keys_a = [(g[0], g[1]) for g in groups_a]
    keys_b = [(g[0], g[1]) for g in groups_b]

    cnt_a = collections.Counter(keys_a)
    cnt_b = collections.Counter(keys_b)

    for key, count in (cnt_a - cnt_b).items():
        tst_norm, children_norm = key
        match_seg = next((g[2] for g in groups_a if (g[0], g[1]) == key), None)
        desc = f"TST={list(tst_norm)}; scores={[(t, list(f)) for t, f in children_norm]}"
        
        found_elsewhere = False
        if match_seg and exists_in_parsed(match_seg, parsed_b):
            found_elsewhere = True
        if not found_elsewhere:
            for gb in groups_b:
                if gb[0] == tst_norm:
                    found_elsewhere = True
                    break

        if found_elsewhere:
            msg = f"Test group missing from {label_b} exact position, but found elsewhere in EDI: {desc}"
            report.add_finding("INFO", "INFO", msg, section="Assessment / Test Scores (TST)", detail_a=fmt_edi(match_seg), detail_b="(Found elsewhere in file)")
        else:
            msg = f"Test group missing from {label_b} ({count} occurrence(s)): {desc}"
            report.add_finding("ERROR", "MISSING", msg, section="Assessment / Test Scores (TST)", detail_a=fmt_edi(match_seg), detail_b="(None)")

    for key, count in (cnt_b - cnt_a).items():
        tst_norm, children_norm = key
        match_seg = next((g[2] for g in groups_b if (g[0], g[1]) == key), None)
        desc = f"TST={list(tst_norm)}; scores={[(t, list(f)) for t, f in children_norm]}"
        msg = f"Additional test group in {label_b} ({count} occurrence(s)): {desc}"
        report.add_finding("INFO", "EXTRA", msg, section="Assessment / Test Scores (TST)", detail_a="(None)", detail_b=fmt_edi(match_seg))


def compare_header_segment_group(sid, list_a, list_b, label_a, label_b, report: Report, parsed_b: Parsed = None, section_title: str = "Header / Student / Institution Info"):
    """Compare all occurrences of one segment type in the header using order-independent matching."""
    lines = []

    if sid == "N1":
        def key_fn(seg):
            return seg[1] if len(seg) > 1 else ""

        def name_fn(seg):
            return f"N1 ({seg[1] if len(seg) > 1 else '?'})"

        def cmp_fn(a, b):
            out = []
            role = a[1] if len(a) > 1 else "?"
            id_qual_a = a[3] if len(a) > 3 else ""
            id_code_a = a[4] if len(a) > 4 else ""
            id_qual_b = b[3] if len(b) > 3 else ""
            id_code_b = b[4] if len(b) > 4 else ""
            name_a = a[2] if len(a) > 2 else ""
            name_b = b[2] if len(b) > 2 else ""
            if eq(id_code_a, id_code_b) and eq(id_qual_a, id_qual_b):
                if not eq(name_a, name_b):
                    msg = (f"N1 ({role}) institution ID matches ({id_code_a}); "
                           f"name text differs (\"{name_a}\" vs \"{name_b}\") — treated as name variant")
                    out.append(f"ℹ️  {msg}")
                    report.add_finding("INFO", "INFO", msg, section=section_title, detail_a=fmt_edi(a), detail_b=fmt_edi(b))
            else:
                msg = (f"N1 ({role}) institution ID differs: "
                       f"{label_a}=\"{id_qual_a} {id_code_a}\" ({name_a}) vs "
                       f"{label_b}=\"{id_qual_b} {id_code_b}\" ({name_b})")
                out.append(f"❌ {msg}")
                report.add_finding("ERROR", "MISMATCH", msg, section=section_title,
                                   detail_a=fmt_edi(a), detail_b=fmt_edi(b))
            return out

        for k in list(dict.fromkeys([key_fn(it) for it in list_a + list_b])):
            la = [it for it in list_a if key_fn(it) == k]
            lb = [it for it in list_b if key_fn(it) == k]
            if la and not lb:
                for it in la:
                    name_str = name_fn(it)
                    hit = None
                    if parsed_b and exists_in_parsed(it, parsed_b):
                        hit = it
                    if hit is not None:
                        lines.append(f"ℹ️  {name_str} — found elsewhere in **{label_b}** (searched entire EDI, not flagged)")
                        report.add_finding("INFO", "INFO", f"{name_str} found elsewhere in {label_b} (searched entire EDI)", section=section_title, detail_a=fmt_edi(it), detail_b="(Found elsewhere in the file)")
                    else:
                        lines.append(f"⬅️  {name_str} — present only in **{label_a}**")
                        report.add_finding("ERROR", "MISSING", f"{name_str} present only in {label_a}", section=section_title, detail_a=fmt_edi(it), detail_b="(None)")
            elif lb and not la:
                for it in lb:
                    name_str = name_fn(it)
                    lines.append(f"ℹ️  {name_str} — present only in **{label_b}** (ignored)")
                    report.add_finding("INFO", "INFO", f"{name_str} present only in {label_b} (ignored)", section=section_title, detail_a="(None)", detail_b=fmt_edi(it))
            else:
                for it_a, it_b in zip(la, lb):
                    lines.extend(cmp_fn(it_a, it_b))

    elif sid == "RAP":
        def key_fn(seg):
            return (seg[1] if len(seg) > 1 else "", seg[2] if len(seg) > 2 else "")

        def name_fn(seg):
            return f"RAP {seg[1] if len(seg) > 1 else ''} {seg[2] if len(seg) > 2 else ''}"

        for k in list(dict.fromkeys([key_fn(it) for it in list_a + list_b])):
            la = [it for it in list_a if key_fn(it) == k]
            lb = [it for it in list_b if key_fn(it) == k]
            if la and not lb:
                for it in la:
                    if parsed_b and exists_in_parsed(it, parsed_b):
                        lines.append(f"ℹ️  {name_fn(it)} — found elsewhere in **{label_b}** (searched entire EDI, not flagged)")
                        report.add_finding("INFO", "INFO", f"{name_fn(it)} found elsewhere in {label_b} (searched entire EDI)", section=section_title, detail_a=fmt_edi(it), detail_b="(Found elsewhere in the file)")
                    else:
                        lines.append(f"⬅️  {name_fn(it)} — present only in **{label_a}**")
                        report.add_finding("ERROR", "MISSING", f"{name_fn(it)} present only in {label_a}", section=section_title, detail_a=fmt_edi(it), detail_b="(None)")
            elif lb and not la:
                for it in lb:
                    lines.append(f"ℹ️  {name_fn(it)} — present only in **{label_b}** (ignored)")
                    report.add_finding("INFO", "INFO", f"{name_fn(it)} present only in {label_b} (ignored)", section=section_title, detail_a="(None)", detail_b=fmt_edi(it))
            else:
                for a, b in zip(la, lb):
                    if not eq("~".join(a), "~".join(b)):
                        val_a, val_b = "~".join(a[3:]), "~".join(b[3:])
                        msg = f"{name_fn(a)}: {label_a}=\"{val_a}\" vs {label_b}=\"{val_b}\""
                        lines.append(f"ℹ️  {msg} (Rule 7: RAP value difference ignored)")
                        report.add_finding("INFO", "INFO", msg, section=section_title, detail_a=fmt_edi(a), detail_b=fmt_edi(b))

    elif sid == "REF":
        def key_fn(seg):
            return seg[1] if len(seg) > 1 else ""

        def name_fn(seg):
            return f"REF {seg[1] if len(seg) > 1 else ''}"

        for k in list(dict.fromkeys([key_fn(it) for it in list_a + list_b])):
            la = [it for it in list_a if key_fn(it) == k]
            lb = [it for it in list_b if key_fn(it) == k]
            if la and not lb:
                for it in la:
                    if parsed_b and exists_in_parsed(it, parsed_b):
                        lines.append(f"ℹ️  {name_fn(it)} — found elsewhere in **{label_b}** (searched entire EDI, not flagged)")
                        report.add_finding("INFO", "INFO", f"{name_fn(it)} found elsewhere in {label_b} (searched entire EDI)", section=section_title, detail_a=fmt_edi(it), detail_b="(Found elsewhere in the file)")
                    else:
                        lines.append(f"⬅️  {name_fn(it)} — present only in **{label_a}**")
                        report.add_finding("ERROR", "MISSING", f"{name_fn(it)} present only in {label_a}", section=section_title, detail_a=fmt_edi(it), detail_b="(None)")
            elif lb and not la:
                for it in lb:
                    lines.append(f"ℹ️  {name_fn(it)} — present only in **{label_b}** (ignored)")
                    report.add_finding("INFO", "INFO", f"{name_fn(it)} present only in {label_b} (ignored)", section=section_title, detail_a="(None)", detail_b=fmt_edi(it))
            else:
                for a, b in zip(la, lb):
                    va = a[2] if len(a) > 2 else ""
                    vb = b[2] if len(b) > 2 else ""
                    if not eq(va, vb):
                        if parsed_b and exists_in_parsed(a, parsed_b):
                            msg = f"{name_fn(a)}: {label_a}=\"{va}\" found elsewhere in {label_b} (searched entire EDI, not flagged)"
                            lines.append(f"ℹ️  {msg}")
                            report.add_finding("INFO", "INFO", msg, section=section_title, detail_a=fmt_edi(a), detail_b=fmt_edi(b))
                        else:
                            msg = f"{name_fn(a)}: {label_a}=\"{va}\" vs {label_b}=\"{vb}\""
                            lines.append(f"❌ {msg}")
                            report.add_finding("ERROR", "MISMATCH", msg, section=section_title, detail_a=fmt_edi(a), detail_b=fmt_edi(b))

    elif sid == "IN2":
        unmatched_b = list(list_b)
        for a in list_a:
            qa = a[1] if len(a) > 1 else ""
            va = a[2] if len(a) > 2 else ""
            found = False
            for idx_b, b in enumerate(unmatched_b):
                vb = b[2] if len(b) > 2 else ""
                if eq(va, vb):
                    found = True
                    unmatched_b.pop(idx_b)
                    break
            if not found and parsed_b:
                if exists_in_parsed(a, parsed_b):
                    found = True
            if not found:
                msg = f"IN2 name part: {label_a}=\"{va}\" missing in {label_b}"
                lines.append(f"❌ {msg}")
                report.add_finding("ERROR", "MISSING", msg, section=section_title, detail_a=fmt_edi(a), detail_b="(None)")

    else:
        # Order-independent matching for generic segments (NTE, TST, PCL, etc.)
        unmatched_b = list(list_b)
        for a in list_a:
            found = False
            for idx_b, b in enumerate(unmatched_b):
                if eq("~".join(a[1:]), "~".join(b[1:])) or eq("~".join(a), "~".join(b)):
                    found = True
                    unmatched_b.pop(idx_b)
                    break
            if not found and parsed_b:
                if exists_in_parsed(a, parsed_b):
                    found = True
            if not found:
                label = SEGMENT_LABELS.get(sid, sid)
                va = "~".join(a[1:])
                msg = f"{label} ({sid}) segment in {label_a} is missing from {label_b}: \"{va}\""
                lines.append(f"❌ {msg}")
                report.add_finding("ERROR", "MISSING", msg, section=section_title, detail_a=fmt_edi(a), detail_b="(None)")

    return lines


def compare_sum(sum_a, sum_b, label_a, label_b, report: Report, context=""):
    lines = []
    if sum_a is None and sum_b is None:
        return lines
    if sum_a is None or sum_b is None:
        who = label_b if sum_a is None else label_a
        msg = f"{context}Academic Summary (SUM) present only in {who}"
        lines.append(f"➡️  {msg}")
        sev = "INFO" if sum_a is None else "ERROR"
        report.add_finding(sev, "MISSING" if sum_a else "EXTRA", msg, section="Academic Sessions & Courses", session=context.strip(), detail_a=fmt_edi(sum_a), detail_b=fmt_edi(sum_b))
        return lines
    for idx, field_name in enumerate(SUM_FIELDS, start=1):
        va = sum_a[idx] if len(sum_a) > idx else ""
        vb = sum_b[idx] if len(sum_b) > idx else ""
        if not eq(va, vb):
            msg = f"{context}SUM – {field_name}: {label_a}=\"{va}\" vs {label_b}=\"{vb}\""
            lines.append(f"❌ {msg}")
            report.add_finding("ERROR", "MISMATCH", msg, section="Academic Sessions & Courses", session=context.strip(), detail_a=fmt_edi(sum_a), detail_b=fmt_edi(sum_b))
    return lines


def compare_course(course_a, course_b, label_a, label_b, report: Report, context=""):
    lines = []
    c_subj = course_a.subject.lower()
    c_num = course_a.number.lower()
    
    if not eq(course_a.title, course_b.title):
        msg = f"{context}course {c_subj} {c_num} title text differs: \"{course_a.title}\" vs \"{course_b.title}\""
        lines.append(f"ℹ️  {msg}")
        report.add_finding("INFO", "INFO", msg, section="Academic Sessions & Courses", session=context.strip(), detail_a=fmt_edi(course_a.crs), detail_b=fmt_edi(course_b.crs))

    for idx, field_name in enumerate(CRS_FRONT_FIELDS):
        va = course_a.front[idx] if idx < len(course_a.front) else ""
        vb = course_b.front[idx] if idx < len(course_b.front) else ""
        if not eq(va, vb):
            msg = f"{context}course {c_subj} {c_num} {field_name.lower()} differs: {label_a}='{va}'; {label_b}='{vb}'"
            lines.append(f"❌ {context}{course_a.subject} {course_a.number} – {field_name}: {label_a}=\"{va}\" vs {label_b}=\"{vb}\"")
            report.add_finding("ERROR", "MISMATCH", msg, section="Academic Sessions & Courses", session=context.strip(), detail_a=fmt_edi(course_a.crs), detail_b=fmt_edi(course_b.crs))
    
    csu_a = "~".join(course_a.csu[1:]) if course_a.csu else ""
    csu_b = "~".join(course_b.csu[1:]) if course_b.csu else ""
    if not eq(csu_a, csu_b):
        msg = f"{context}course {c_subj} {c_num} dates (CSU) differ: {label_a}='{csu_a}'; {label_b}='{csu_b}'"
        lines.append(f"❌ {context}{course_a.subject} {course_a.number} – dates (CSU): {label_a}=\"{csu_a}\" vs {label_b}=\"{csu_b}\"")
        report.add_finding("ERROR", "MISMATCH", msg, section="Academic Sessions & Courses", session=context.strip(), detail_a=fmt_edi(course_a.csu or course_a.crs), detail_b=fmt_edi(course_b.csu or course_b.crs))
    
    return lines


def compare(parsed_a: Parsed, parsed_b: Parsed, label_a: str, label_b: str, file_a: str = "", file_b: str = "") -> Report:
    student_id = extract_student_id(parsed_a, file_a) or extract_student_id(parsed_b, file_b)
    report = Report(label_a, label_b, student_id=student_id, file_a=file_a, file_b=file_b)

    # ---- 1. Specification Validation (Client validate_spec logic) ----
    validate_spec(parsed_a, report, label_a)
    validate_spec(parsed_b, report, label_b)

    # ---- 2. Header segments ----
    header_lines = []
    all_sids = list(dict.fromkeys(list(parsed_a.header.keys()) + list(parsed_b.header.keys())))
    for sid in all_sids:
        list_a = parsed_a.header.get(sid, [])
        list_b = parsed_b.header.get(sid, [])
        header_lines.extend(compare_header_segment_group(sid, list_a, list_b, label_a, label_b, report, parsed_b=parsed_b, section_title="Header / Student / Institution Info"))
    report.add("Header / Student / Institution Info", header_lines)

    # ---- 3. Test groups (TST / SBT / SRE) ----
    compare_test_groups(parsed_a, parsed_b, label_a, label_b, report)

    # ---- 4. Sessions (order-independent, matched by term code) ----
    session_lines = []
    all_terms = list(dict.fromkeys(parsed_a.session_order + parsed_b.session_order))
    for term in all_terms:
        sa = parsed_a.sessions.get(term)
        sb = parsed_b.sessions.get(term)
        if sa and not sb:
            msg = f"Session {term} is missing from {label_b}"
            session_lines.append(f"⬅️  Session {term} present only in **{label_a}**")
            report.add_finding("ERROR", "MISSING", msg, section="Academic Sessions & Courses", session=f"Session {term}", detail_a=fmt_edi(sa.ses), detail_b="(None)")
            continue
        if sb and not sa:
            msg = f"Session {term} is missing from {label_a}"
            session_lines.append(f"ℹ️  Session {term} present only in **{label_b}** (ignored)")
            report.add_finding("INFO", "INFO", msg, section="Academic Sessions & Courses", session=f"Session {term}", detail_a="(None)", detail_b=fmt_edi(sb.ses))
            continue

        term_lines = []
        desc_a = sa.ses[5] if len(sa.ses) > 5 else ""
        desc_b = sb.ses[5] if len(sb.ses) > 5 else ""
        if not eq(desc_a, desc_b):
            msg = f"Session {term} term name differs: {label_a}='{desc_a}'; {label_b}='{desc_b}'"
            term_lines.append(f"ℹ️  Session {term} label text differs: \"{desc_a}\" vs \"{desc_b}\" (not flagged)")
            report.add_finding("ERROR", "MISMATCH", msg, section="Academic Sessions & Courses", session=f"Session {term}", detail_a=fmt_edi(sa.ses), detail_b=fmt_edi(sb.ses))
        
        dates_a = "~".join(sa.ses[6:10])
        dates_b = "~".join(sb.ses[6:10])
        if not eq(dates_a, dates_b):
            msg = f"Session {term} dates differ: {label_a}='{dates_a}'; {label_b}='{dates_b}'"
            term_lines.append(f"❌ Session {term} dates differ: {label_a}=\"{dates_a}\" vs {label_b}=\"{dates_b}\"")
            report.add_finding("ERROR", "MISMATCH", msg, section="Academic Sessions & Courses", session=f"Session {term}", detail_a=fmt_edi(sa.ses), detail_b=fmt_edi(sb.ses))

        term_lines.extend(compare_sum(sa.sum_, sb.sum_, label_a, label_b, report, context=f"Session {term} "))

        # Courses diff
        map_ca = {c.key: c for c in sa.courses}
        map_cb = {c.key: c for c in sb.courses}
        all_ckeys = list(dict.fromkeys(list(map_ca.keys()) + list(map_cb.keys())))

        for ck in all_ckeys:
            ca = map_ca.get(ck)
            cb = map_cb.get(ck)
            if ca and not cb:
                # Rule 5: search the ENTIRE Locker 2 EDI (all sessions, any position)
                # before concluding the course is genuinely missing.
                found_elsewhere = None
                for other_term, other_sess in parsed_b.sessions.items():
                    for c in other_sess.courses:
                        if c.key == ck:
                            found_elsewhere = (other_term, c)
                            break
                    if found_elsewhere:
                        break
                if found_elsewhere:
                    other_term, c_hit = found_elsewhere
                    other_term_label = other_term if other_term else "(same/blank term code)"
                    msg = f"Session {term}: course {ca.subject.lower()} {ca.number.lower()} found in {label_b} under a different session ({other_term_label}) — searched entire EDI, not flagged"
                    term_lines.append(f"ℹ️  {ca.subject} {ca.number} ({ca.title}) — found under session {other_term_label} in **{label_b}** (not flagged)")
                    report.add_finding("INFO", "INFO", msg, section="Academic Sessions & Courses", session=f"Session {term}", detail_a=fmt_edi(ca.crs), detail_b=fmt_edi(c_hit.crs))
                else:
                    msg = f"Session {term}: course {ca.subject.lower()} {ca.number.lower()} is missing from {label_b}"
                    term_lines.append(f"⬅️  {ca.subject} {ca.number} ({ca.title}) — present only in **{label_a}**")
                    report.add_finding("ERROR", "MISSING", msg, section="Academic Sessions & Courses", session=f"Session {term}", detail_a=fmt_edi(ca.crs), detail_b="(None)")
            elif cb and not ca:
                msg = f"Session {term}: course {cb.subject.lower()} {cb.number.lower()} is missing from {label_a}"
                term_lines.append(f"ℹ️  {cb.subject} {cb.number} ({cb.title}) — present only in **{label_b}** (ignored)")
                report.add_finding("INFO", "INFO", msg, section="Academic Sessions & Courses", session=f"Session {term}", detail_a="(None)", detail_b=fmt_edi(cb.crs))
            else:
                term_lines.extend(compare_course(ca, cb, label_a, label_b, report, context=f"Session {term} "))

        if term_lines:
            session_lines.append(f"**Session {term}** ({desc_a or desc_b})")
            session_lines.extend(f"  {l}" for l in term_lines)
    report.add("Academic Sessions & Courses", session_lines)

    # ---- Footer (DEG / FOS / other trailing content) ----
    footer_lines = []
    all_fsids = list(dict.fromkeys(list(parsed_a.footer.keys()) + list(parsed_b.footer.keys())))
    for sid in all_fsids:
        if sid in ("SE", "GE", "IEA"):
            continue
        list_a = parsed_a.footer.get(sid, [])
        list_b = parsed_b.footer.get(sid, [])
        footer_lines.extend(compare_header_segment_group(sid, list_a, list_b, label_a, label_b, report, parsed_b=parsed_b, section_title="Degree / Program Info"))
    report.add("Degree / Program Info", footer_lines)

    return report


def load_and_parse(path):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    return parse(split_segments(text))


def list_edi_files(folder):
    files = []
    for name in sorted(os.listdir(folder)):
        if name.lower().endswith((".edi", ".txt", ".x12")):
            files.append(os.path.join(folder, name))
    return files


def match_folders(dir1, dir2):
    """Match files in dir1 to files in dir2 by STUDENT NAME parsed out of filename."""
    files1 = list_edi_files(dir1)
    files2 = list_edi_files(dir2)

    name_index2 = {}
    for p2 in files2:
        name_index2.setdefault(filename_key(p2), []).append(p2)

    pairs = []
    matched2 = set()
    unmatched1 = []
    need_content_fallback = []

    for p1 in files1:
        fk1 = filename_key(p1)
        hits = [p for p in name_index2.get(fk1, []) if p not in matched2]
        if len(hits) == 1:
            pairs.append((p1, hits[0], "filename_name"))
            matched2.add(hits[0])
        elif len(hits) == 0:
            need_content_fallback.append(p1)
        else:
            need_content_fallback.append(p1)

    if need_content_fallback:
        parsed1 = {p: load_and_parse(p) for p in need_content_fallback}
        remaining2 = [p for p in files2 if p not in matched2]
        parsed2 = {p: load_and_parse(p) for p in remaining2}

        content_index2 = {}
        for path, parsed in parsed2.items():
            for kind, key in student_keys(parsed):
                content_index2.setdefault((kind, key), []).append(path)

        for p1 in need_content_fallback:
            candidates = student_keys(parsed1[p1])
            match = None
            used_kind = None
            for kind, key in candidates:
                hits = [p for p in content_index2.get((kind, key), []) if p not in matched2]
                if len(hits) == 1:
                    match = hits[0]
                    used_kind = kind
                    break
            if match:
                pairs.append((p1, match, used_kind))
                matched2.add(match)
            else:
                unmatched1.append(p1)

    unmatched2 = [p for p in files2 if p not in matched2]
    return pairs, unmatched1, unmatched2


def generate_batch_summary_html(label_a, label_b, matched_count, mismatched_records, clean_records, unmatched1, unmatched2):
    mismatched_rows_html = ""
    for idx, r in enumerate(mismatched_records, 1):
        mismatched_rows_html += f"""
        <tr>
          <td>{idx}</td>
          <td><strong>{r['student_name']}</strong></td>
          <td class="code-text">{r['student_id']}</td>
          <td class="code-text">{r['n1']}</td>
          <td class="code-text">{r['n2']}</td>
          <td><span class="badge badge-danger">{r['count']} mismatch(es)</span></td>
          <td><a href="{r['html_file']}" target="_blank" class="btn-link">View HTML Report &rarr;</a></td>
        </tr>"""

    clean_rows_html = ""
    for idx, r in enumerate(clean_records, 1):
        clean_rows_html += f"""
        <tr>
          <td>{idx}</td>
          <td><strong>{r['student_name']}</strong></td>
          <td class="code-text">{r['student_id']}</td>
          <td class="code-text">{r['n1']}</td>
          <td class="code-text">{r['n2']}</td>
          <td><span class="badge badge-success">Clean (0 mismatches)</span></td>
          <td><a href="{r['html_file']}" target="_blank" class="btn-link">View HTML Report &rarr;</a></td>
        </tr>"""

    unmatched1_html = ""
    if unmatched1:
        items = "".join([f"<li>{item}</li>" for item in unmatched1])
        unmatched1_html = f"""
        <div class="unmatched-list">
          <strong>Only in {label_a} ({len(unmatched1)} file(s) with no match):</strong>
          <ul>{items}</ul>
        </div>"""

    unmatched2_html = ""
    if unmatched2:
        items = "".join([f"<li>{item}</li>" for item in unmatched2])
        unmatched2_html = f"""
        <div class="unmatched-list">
          <strong>Only in {label_b} ({len(unmatched2)} file(s) with no match):</strong>
          <ul>{items}</ul>
        </div>"""

    mismatches_table = f"""
    <table class="report-table">
      <thead>
        <tr>
          <th>#</th>
          <th>Student Name</th>
          <th>Student ID</th>
          <th>{label_a} File</th>
          <th>{label_b} File</th>
          <th>Status</th>
          <th>Action</th>
        </tr>
      </thead>
      <tbody>
        {mismatched_rows_html if mismatched_rows_html else '<tr><td colspan="7" style="text-align:center; color:#6b7280; padding:18px;">None — every matched pair is clean!</td></tr>'}
      </tbody>
    </table>"""

    clean_table = f"""
    <table class="report-table">
      <thead>
        <tr>
          <th>#</th>
          <th>Student Name</th>
          <th>Student ID</th>
          <th>{label_a} File</th>
          <th>{label_b} File</th>
          <th>Status</th>
          <th>Action</th>
        </tr>
      </thead>
      <tbody>
        {clean_rows_html if clean_rows_html else '<tr><td colspan="7" style="text-align:center; color:#6b7280; padding:18px;">None</td></tr>'}
      </tbody>
    </table>"""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Batch TS130 EDI Comparison Summary</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      margin: 0;
      padding: 28px 40px;
      color: #212529;
      background-color: #f8f9fa;
    }}
    .container {{
      max-width: 1200px;
      margin: 0 auto;
      background: #ffffff;
      padding: 32px 40px;
      border-radius: 8px;
      box-shadow: 0 2px 10px rgba(0,0,0,0.05);
      border: 1px solid #e9ecef;
    }}
    h1 {{
      font-size: 24px;
      font-weight: 700;
      margin: 0 0 8px 0;
      color: #111827;
    }}
    .subtitle {{
      font-size: 14.5px;
      color: #6b7280;
      margin-bottom: 24px;
    }}
    .stats-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
      gap: 16px;
      margin-bottom: 28px;
    }}
    .stat-card {{
      background: #ffffff;
      border: 1px solid #e5e7eb;
      border-radius: 6px;
      padding: 16px 20px;
      box-shadow: 0 1px 3px rgba(0,0,0,0.02);
    }}
    .stat-card.fail {{ border-top: 4px solid #d9534f; }}
    .stat-card.pass {{ border-top: 4px solid #2b8a3e; }}
    .stat-card.info {{ border-top: 4px solid #0284c7; }}
    .stat-card.warning {{ border-top: 4px solid #f59e0b; }}
    .stat-label {{
      font-size: 12.5px;
      text-transform: uppercase;
      font-weight: 700;
      letter-spacing: 0.5px;
      color: #6b7280;
      margin-bottom: 6px;
    }}
    .stat-val {{
      font-size: 28px;
      font-weight: 800;
      color: #111827;
    }}
    .search-box {{
      margin-bottom: 24px;
      display: flex;
      gap: 12px;
    }}
    .search-input {{
      width: 100%;
      max-width: 400px;
      padding: 9px 14px;
      font-size: 14px;
      border: 1px solid #d1d5db;
      border-radius: 6px;
      outline: none;
    }}
    .search-input:focus {{
      border-color: #2563eb;
      box-shadow: 0 0 0 3px rgba(37,99,235,0.15);
    }}
    h2 {{
      font-size: 18px;
      font-weight: 700;
      margin: 32px 0 14px 0;
      display: flex;
      align-items: center;
      gap: 8px;
    }}
    .badge {{
      font-size: 12px;
      font-weight: 600;
      padding: 3px 10px;
      border-radius: 12px;
    }}
    .badge-danger {{ background: #fde8e8; color: #9b1c1c; }}
    .badge-success {{ background: #def7ec; color: #03543f; }}
    .badge-warning {{ background: #fef3c7; color: #92400e; }}
    table {{
      width: 100%;
      border-collapse: collapse;
      margin-bottom: 24px;
      font-size: 13.5px;
    }}
    th {{
      background-color: #f9fafb;
      border-bottom: 2px solid #e5e7eb;
      padding: 10px 14px;
      text-align: left;
      font-weight: 600;
      color: #374151;
    }}
    td {{
      border-bottom: 1px solid #e5e7eb;
      padding: 10px 14px;
      vertical-align: middle;
    }}
    tr:hover td {{
      background-color: #f8fafc;
    }}
    .code-text {{
      font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
      font-size: 12.5px;
      color: #4b5563;
    }}
    .btn-link {{
      display: inline-block;
      padding: 5px 12px;
      background-color: #eff6ff;
      color: #1d4ed8;
      border: 1px solid #bfdbfe;
      border-radius: 4px;
      text-decoration: none;
      font-weight: 600;
      font-size: 12.5px;
      transition: all 0.15s ease;
    }}
    .btn-link:hover {{
      background-color: #dbeafe;
      color: #1e40af;
      border-color: #93c5fd;
    }}
    .unmatched-list {{
      background: #fffbe6;
      border: 1px solid #ffe58f;
      border-radius: 6px;
      padding: 12px 18px;
      margin-bottom: 16px;
    }}
    .unmatched-list ul {{
      margin: 6px 0 0 0;
      padding-left: 20px;
    }}
    .unmatched-list li {{
      font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
      font-size: 13px;
      color: #4b5563;
      margin-bottom: 4px;
    }}
  </style>
</head>
<body>
  <div class="container">
    <h1>Batch TS130 EDI Comparison Summary</h1>
    <div class="subtitle">Comparison between <strong>{label_a}</strong> and <strong>{label_b}</strong></div>
    
    <div class="stats-grid">
      <div class="stat-card info">
        <div class="stat-label">Total Matched Pairs</div>
        <div class="stat-val">{matched_count}</div>
      </div>
      <div class="stat-card fail">
        <div class="stat-label">Files with Mismatches</div>
        <div class="stat-val">{len(mismatched_records)}</div>
      </div>
      <div class="stat-card pass">
        <div class="stat-label">Clean Files</div>
        <div class="stat-val">{len(clean_records)}</div>
      </div>
      <div class="stat-card warning">
        <div class="stat-label">Unmatched Files</div>
        <div class="stat-val">{len(unmatched1) + len(unmatched2)}</div>
      </div>
    </div>

    <div class="search-box">
      <input type="text" id="searchInput" class="search-input" placeholder="Search student name, ID, or file name..." onkeyup="filterTables()">
    </div>

    {unmatched1_html}
    {unmatched2_html}

    <h2>⚠️ Files with Mismatches <span class="badge badge-danger">{len(mismatched_records)}</span></h2>
    {mismatches_table}

    <h2>✅ Clean Files (No Mismatches) <span class="badge badge-success">{len(clean_records)}</span></h2>
    {clean_table}
  </div>

  <script>
    function filterTables() {{
      const query = document.getElementById('searchInput').value.toLowerCase();
      const rows = document.querySelectorAll('.report-table tbody tr');
      rows.forEach(r => {{
        const text = r.textContent.toLowerCase();
        r.style.display = text.includes(query) ? '' : 'none';
      }});
    }}
  </script>
</body>
</html>"""


def run_batch(dir1, dir2, outdir, label_a, label_b):
    os.makedirs(outdir, exist_ok=True)
    pairs, unmatched1, unmatched2 = match_folders(dir1, dir2)

    mismatched_records = []
    clean_records = []
    csv_rows = []

    for p1, p2, kind in pairs:
        parsed_a = load_and_parse(p1)
        parsed_b = load_and_parse(p2)
        report = compare(parsed_a, parsed_b, label_a, label_b, file_a=p1, file_b=p2)
        rendered_html = report.render_html()

        n1, n2 = os.path.basename(p1), os.path.basename(p2)
        stem = os.path.splitext(n1)[0]
        
        # Output HTML report matching reference template
        out_html_filename = f"{stem}__diff.html"
        out_html_path = os.path.join(outdir, out_html_filename)
        with open(out_html_path, "w", encoding="utf-8") as f:
            f.write(rendered_html)

        mismatches = sum(1 for f in report.findings if f.severity == "ERROR")
        student_name = student_display_name(p1)

        for f in report.findings:
            if f.severity == "ERROR":
                csv_rows.append({
                    "student_name": student_name,
                    "student_id": report.student_id,
                    f"{label_a}_file": n1,
                    f"{label_b}_file": n2,
                    "severity": f.severity,
                    "category": f.category,
                    "section": f.section,
                    "mismatch": f.finding_text,
                    "locker1_val": f.detail_locker1,
                    "locker2_val": f.detail_locker2,
                })

        record = {
            "n1": n1,
            "n2": n2,
            "count": mismatches,
            "student_id": report.student_id,
            "student_name": student_name,
            "html_file": out_html_filename,
            "kind": kind
        }

        if mismatches:
            mismatched_records.append(record)
        else:
            clean_records.append(record)

    summary_html = generate_batch_summary_html(
        label_a=label_a,
        label_b=label_b,
        matched_count=len(pairs),
        mismatched_records=mismatched_records,
        clean_records=clean_records,
        unmatched1=[os.path.basename(p) for p in unmatched1],
        unmatched2=[os.path.basename(p) for p in unmatched2]
    )

    with open(os.path.join(outdir, "summary.html"), "w", encoding="utf-8") as f:
        f.write(summary_html)
    with open(os.path.join(outdir, "index.html"), "w", encoding="utf-8") as f:
        f.write(summary_html)

    csv_path = os.path.join(outdir, "mismatches.csv")
    fieldnames = ["student_name", "student_id", f"{label_a}_file", f"{label_b}_file", "severity", "category", "section", "mismatch", "locker1_val", "locker2_val"]
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in csv_rows:
            writer.writerow(row)

    unmatched_csv_path = os.path.join(outdir, "unmatched_locker1_files.csv")
    with open(unmatched_csv_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["file_name", "student_name", "student_id", "status"])
        for p1 in unmatched1:
            fname = os.path.basename(p1)
            sname = student_display_name(p1)
            try:
                parsed_p1 = load_and_parse(p1)
                sid = extract_student_id(parsed_p1, p1)
            except Exception:
                sid = ""
            writer.writerow([fname, sname, sid, f"Present in {label_a} only (Missing in {label_b})"])

    # Also write to current directory for easy access
    root_unmatched_csv = "unmatched_locker1_files.csv"
    with open(root_unmatched_csv, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["file_name", "student_name", "student_id", "status"])
        for p1 in unmatched1:
            fname = os.path.basename(p1)
            sname = student_display_name(p1)
            try:
                parsed_p1 = load_and_parse(p1)
                sid = extract_student_id(parsed_p1, p1)
            except Exception:
                sid = ""
            writer.writerow([fname, sname, sid, f"Present in {label_a} only (Missing in {label_b})"])

    print(f"Wrote {len(pairs)} HTML report(s), summary.html, index.html, mismatches.csv ({len(csv_rows)} rows), and unmatched_locker1_files.csv ({len(unmatched1)} rows) to {outdir}")
    if mismatched_records:
        print("\nFiles with mismatches:")
        for rec in mismatched_records:
            print(f"  - {rec['n1']} ({rec['count']} mismatches)")


def main():
    ap = argparse.ArgumentParser(description="Compare TS130 transcript EDI files")
    ap.add_argument("file_a", nargs="?", help="First EDI file (single-pair mode)")
    ap.add_argument("file_b", nargs="?", help="Second EDI file (single-pair mode)")
    ap.add_argument("--dir1", help="Folder of EDI files (e.g. locker 1)")
    ap.add_argument("--dir2", help="Folder of EDI files (e.g. locker 2)")
    ap.add_argument("--outdir", default="ts130_diff_reports", help="Output folder for batch mode")
    ap.add_argument("--labels", nargs=2, default=["Locker 1", "Locker 2"], metavar=("LABEL_A", "LABEL_B"))
    ap.add_argument("--html", default=None, help="Write single-pair report as HTML to this file")
    ap.add_argument("--out", default=None, help="Write single-pair report as HTML to this file")
    ap.add_argument("--csv", default=None, help="Also write single-pair mismatches to this CSV file")
    args = ap.parse_args()

    if args.dir1 or args.dir2:
        if not (args.dir1 and args.dir2):
            ap.error("--dir1 and --dir2 must be given together")
        run_batch(args.dir1, args.dir2, args.outdir, args.labels[0], args.labels[1])
        return

    if not (args.file_a and args.file_b):
        ap.error("provide file_a and file_b, or use --dir1/--dir2 for batch mode")

    parsed_a = load_and_parse(args.file_a)
    parsed_b = load_and_parse(args.file_b)

    report = compare(parsed_a, parsed_b, args.labels[0], args.labels[1], file_a=args.file_a, file_b=args.file_b)
    rendered_html = report.render_html()

    target_html_path = args.html or args.out
    if not target_html_path:
        target_html_path = f"{os.path.splitext(os.path.basename(args.file_a))[0]}__diff.html"

    with open(target_html_path, "w", encoding="utf-8") as f:
        f.write(rendered_html)
    print(f"HTML report written to {target_html_path}")

    if args.csv:
        label_a, label_b = args.labels
        fieldnames = ["student_name", "student_id", f"{label_a}_file", f"{label_b}_file", "severity", "category", "section", "mismatch", "locker1_val", "locker2_val"]
        n1, n2 = os.path.basename(args.file_a), os.path.basename(args.file_b)
        student_name = student_display_name(args.file_a)
        with open(args.csv, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for f_item in report.findings:
                if f_item.severity == "ERROR":
                    writer.writerow({
                        "student_name": student_name,
                        "student_id": report.student_id,
                        f"{label_a}_file": n1,
                        f"{label_b}_file": n2,
                        "severity": f_item.severity,
                        "category": f_item.category,
                        "section": f_item.section,
                        "mismatch": f_item.finding_text,
                        "locker1_val": f_item.detail_locker1,
                        "locker2_val": f_item.detail_locker2,
                    })
        print(f"Mismatches written to {args.csv}")


if __name__ == "__main__":
    main()