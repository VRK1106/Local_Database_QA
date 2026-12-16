"""Placement matcher: a plain rule engine over the records DB (no model involved).

Eligibility (hard rules, each reported pass/fail with the record it was checked against):
  cgpa      student CGPA >= company minimum CGPA
  backlogs  student active backlogs <= company maximum
  branch    student's department is in the company's eligible branches ("All Branches" = any)
Ranking of eligible students (each part shown):
  score = 0.4 x CGPA/10 + 0.4 x share of required skills the student has + 0.2 x min(internships, 3)/3
Skill gaps: required skills the student lacks, each mapped to the modules that teach it.

Tables are found by their columns, so a differently named AMYPO export still works:
  companies  a table with min_cgpa (and company, max_backlogs, eligible_branches, required_skills)
  students   a table with student_id and cgpa (and name, specialization/branch, backlogs, internships)
  skills     a table with student_id and skill
  modules    a table with module_code and skills_taught
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from src import records
from src.records import make_record_id

WEIGHTS = {"cgpa": 0.4, "skills": 0.4, "internships": 0.2}
INTERNSHIP_CAP = 3

# Branch codes used in company criteria -> department names used in student records.
BRANCH_ALIASES = {
    "cse": "computer science", "cs": "computer science", "computer science": "computer science",
    "it": "information technology", "information technology": "information technology",
    "ece": "electronics", "electronics": "electronics", "eee": "electrical", "electrical": "electrical",
    "mech": "mechanical", "mechanical": "mechanical", "civil": "civil",
    "data science": "data science", "mathematics": "mathematics",
}


class MatchDataMissing(LookupError):
    """The records DB has no company criteria or no student roster."""


@dataclass
class Rule:
    name: str
    passed: bool
    detail: str


@dataclass
class Match:
    student_id: str
    name: str
    company: str
    eligible: bool
    rules: list[Rule]
    score: float
    parts: dict[str, float]
    skills_have: list[str]
    skills_missing: list[str]
    gap_modules: dict[str, list[str]]
    record_ids: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "student_id": self.student_id, "name": self.name, "company": self.company,
            "eligible": self.eligible, "score": self.score, "score_parts": self.parts,
            "rules": [{"rule": r.name, "passed": r.passed, "detail": r.detail} for r in self.rules],
            "skills_have": self.skills_have, "skills_missing": self.skills_missing,
            "gap_modules": self.gap_modules, "record_ids": self.record_ids,
        }


def _split(value) -> list[str]:
    return [p.strip() for p in re.split(r"[;,/]", str(value or "")) if p.strip()]


def _branch(value: str) -> str:
    v = str(value or "").strip().lower()
    return BRANCH_ALIASES.get(v, v)


def _num(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _find(entries: list[dict], must: set[str]) -> dict | None:
    for e in entries:
        if must <= {c["name"] for c in e["columns"]}:
            return e
    return None


def _rows(table: str) -> list[dict]:
    conn = records.query_connection({table})
    try:
        cur = conn.execute(f'SELECT * FROM "{table}"')
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]
    finally:
        conn.close()


def _pick(row: dict, *names, default=None):
    for n in names:
        if n in row and row[n] not in (None, ""):
            return row[n]
    return default


class Data:
    """Companies, students, skills and modules read once from the records DB."""

    def __init__(self):
        entries = records.catalog()
        company_t = _find(entries, {"min_cgpa"})
        student_t = _find(entries, {"student_id", "cgpa"})
        if not company_t or not student_t:
            raise MatchDataMissing("no company criteria (min_cgpa) or no student roster (student_id, cgpa)")
        skill_t = _find(entries, {"student_id", "skill"})
        module_t = _find(entries, {"module_code", "skills_taught"})
        course_t = _find(entries, {"course_code", "course_name"})
        self.company_table, self.student_table = company_t["table"], student_t["table"]
        self.skill_table = skill_t["table"] if skill_t else None
        self.companies = {str(_pick(r, "company", "company_name")): r for r in _rows(self.company_table)}
        self.students = {str(r["student_id"]).upper(): r for r in _rows(self.student_table)}
        self.skills: dict[str, list[str]] = {}
        if skill_t:
            for r in _rows(skill_t["table"]):
                self.skills.setdefault(str(r["student_id"]).upper(), []).append(str(r["skill"]))
        course_names = {str(r["course_code"]): str(r["course_name"]) for r in _rows(course_t["table"])} if course_t else {}
        self.modules = []
        if module_t:
            for r in _rows(module_t["table"]):
                text = " ".join(str(v) for v in (r.get("skills_taught"), r.get("module_name"),
                                                 course_names.get(str(r.get("course_code")), "")) if v)
                self.modules.append((str(r["module_code"]), str(r.get("module_name") or ""), text.lower()))

    def modules_for(self, skill: str) -> list[str]:
        pattern = re.compile(rf"(?<![a-z0-9]){re.escape(skill.lower())}(?![a-z0-9+#])")
        return [f"{code} {name}".strip() for code, name, text in self.modules if pattern.search(text)]

    def company(self, name: str) -> tuple[str, dict]:
        """Exact name, else the one company whose name starts with or contains the given text."""
        if name in self.companies:
            return name, self.companies[name]
        lowered = name.strip().lower()
        hits = [c for c in self.companies if c.lower() == lowered] or \
               [c for c in self.companies if c.lower().startswith(lowered)] or \
               [c for c in self.companies if lowered in c.lower()]
        if len(hits) != 1:
            raise KeyError(name)
        return hits[0], self.companies[hits[0]]


def evaluate(data: Data, student_id: str, company: str) -> Match:
    company, c = data.company(company)
    s = data.students[student_id.upper()]
    sid = str(s["student_id"]).upper()
    cgpa, min_cgpa = _num(s.get("cgpa")), _num(c.get("min_cgpa"))
    backlogs, max_backlogs = _num(_pick(s, "backlogs", "active_backlogs")), _num(c.get("max_backlogs"), 99)
    dept = _pick(s, "specialization", "branch", "department", default="")
    allowed = _split(c.get("eligible_branches")) or ["All Branches"]
    any_branch = any(b.lower().startswith("all") for b in allowed)
    branch_ok = any_branch or _branch(dept) in {_branch(b) for b in allowed}
    rules = [
        Rule("cgpa", cgpa >= min_cgpa, f"CGPA {cgpa:g} vs minimum {min_cgpa:g}"),
        Rule("backlogs", backlogs <= max_backlogs, f"{backlogs:g} backlog(s) vs maximum {max_backlogs:g}"),
        Rule("branch", branch_ok, f"{dept} vs {', '.join(allowed)}"),
    ]
    required = _split(c.get("required_skills"))
    have_lower = {k.lower() for k in data.skills.get(sid, [])}
    skills_have = [k for k in required if k.lower() in have_lower]
    skills_missing = [k for k in required if k.lower() not in have_lower]
    parts = {
        "cgpa": round(WEIGHTS["cgpa"] * min(cgpa, 10) / 10, 3),
        "skills": round(WEIGHTS["skills"] * (len(skills_have) / len(required) if required else 1.0), 3),
        "internships": round(WEIGHTS["internships"] * min(_num(s.get("internships")), INTERNSHIP_CAP) / INTERNSHIP_CAP, 3),
    }
    ids = [make_record_id(table=data.company_table, key=company), make_record_id(table=data.student_table, key=sid)]
    if data.skill_table:
        ids += [make_record_id(table=data.skill_table, key=f"{sid}{records.RECORD_KEY_SEPARATOR}{k}")
                for k in data.skills.get(sid, []) if k in skills_have]
    return Match(student_id=sid, name=str(_pick(s, "name", "student_name", default=sid)), company=company,
                 eligible=all(r.passed for r in rules), rules=rules, score=round(sum(parts.values()), 3),
                 parts=parts, skills_have=skills_have, skills_missing=skills_missing,
                 gap_modules={k: data.modules_for(k) for k in skills_missing}, record_ids=ids)


def eligible_students(company: str, data: Data | None = None) -> tuple[str, list[Match], list[Match]]:
    """(company name, eligible students best first, ineligible students)."""
    data = data or Data()
    name, _ = data.company(company)
    results = [evaluate(data, sid, name) for sid in sorted(data.students)]
    eligible = sorted((m for m in results if m.eligible), key=lambda m: (-m.score, m.student_id))
    return name, eligible, [m for m in results if not m.eligible]


def eligible_drives(student_id: str, data: Data | None = None) -> list[Match]:
    """Every company evaluated for one student: eligible drives first (best fit first)."""
    data = data or Data()
    if student_id.upper() not in data.students:
        raise KeyError(student_id)
    results = [evaluate(data, student_id, c) for c in data.companies]
    return sorted(results, key=lambda m: (not m.eligible, -m.score, m.company))


# -------------------------------------------------------------------------
# Answering a matching question in words
# -------------------------------------------------------------------------

_STUDENT_ID = re.compile(r"\b[A-Z]{2,5}\d{2,5}\b")


def find_entities(question: str, data: Data) -> tuple[list[str], list[str]]:
    """(companies, student ids) named in the question: full or first-word company names,
    student IDs, and student names."""
    q = question.lower()
    companies = [c for c in data.companies
                 if c.lower() in q or (len(c.split()[0]) >= 4 and re.search(rf"\b{re.escape(c.split()[0].lower())}\b", q))]
    ids = [m.upper() for m in _STUDENT_ID.findall(question.upper()) if m.upper() in data.students]
    for sid, row in data.students.items():
        name = str(_pick(row, "name", "student_name", default="")).lower()
        if name and re.search(rf"\b{re.escape(name)}\b", q) and sid not in ids:
            ids.append(sid)
    return companies, ids


def _rules_text(m: Match) -> str:
    return "; ".join(f"{r.detail} ({'pass' if r.passed else 'fail'})" for r in m.rules)


def _gaps_text(m: Match) -> str:
    if not m.skills_missing:
        return "has every required skill"
    parts = []
    for skill in m.skills_missing:
        mods = m.gap_modules.get(skill) or []
        parts.append(f"{skill} ({', '.join(mods[:2])})" if mods else f"{skill} (no module covers it)")
    return "missing " + ", ".join(parts)


def answer_question(question: str, own_student_id: str | None = None) -> tuple[str, list[Match]] | None:
    """A worded answer plus the matches behind it, or None when the question names no company
    or student this engine can resolve. own_student_id limits a student to their own record."""
    try:
        data = Data()
    except MatchDataMissing:
        return None
    companies, ids = find_entities(question, data)
    if own_student_id:
        ids = [own_student_id.upper()] if own_student_id.upper() in data.students else []
    # Answers are markdown: one bullet per rule, student or drive, so the chat shows a list.
    if ids and companies:
        blocks, used = [], []
        for sid in ids[:3]:
            for company in companies[:3]:
                m = evaluate(data, sid, company)
                used.append(m)
                verdict = "eligible" if m.eligible else "not eligible"
                rules = "\n".join(f"- {r.detail} ({'pass' if r.passed else 'fail'})" for r in m.rules)
                blocks.append(f"{m.name} ({m.student_id}) is {verdict} for the {m.company} drive:\n"
                              f"{rules}\n- Skills: {_gaps_text(m)}")
        return "\n\n".join(blocks), used
    if companies:
        name, ok, _ = eligible_students(companies[0], data)
        if not ok:
            return f"No student currently meets the {name} criteria.", []
        ranked = "\n".join(f"- {m.name} ({m.student_id}), fit {m.score:.2f}" for m in ok)
        return (f"{len(ok)} students are eligible for the {name} drive. Best fit first "
                f"(0.4 CGPA + 0.4 skills + 0.2 internships):\n{ranked}", ok)
    if ids:
        # Every drive, so a student asking "am I eligible?" also sees which rule rules them out.
        results = eligible_drives(ids[0], data)
        ok = [m for m in results if m.eligible]
        rejected = [m for m in results if not m.eligible]
        student = results[0]
        if ok:
            head = f"{student.name} ({student.student_id}) is eligible for {len(ok)} drive(s) out of {len(results)}."
        else:
            head = f"{student.name} ({student.student_id}) does not currently meet any drive's criteria."
        parts = [head]
        if ok:
            parts.append("**Eligible** (best fit first):\n" + "\n".join(
                f"- **{m.company}**: fit {m.score:.2f}; {_gaps_text(m)}" for m in ok))
        if rejected:
            parts.append("**Not eligible:**\n" + "\n".join(
                f"- **{m.company}**: " + "; ".join(f"{r.detail} (fail)" for r in m.rules if not r.passed)
                for m in rejected))
        return "\n\n".join(parts), results
    return None
