"""Build tests/fixtures/match_expected.csv: the expected eligibility table for 5 companies x 30
students, computed straight from the raw sample files with pandas. It shares no code with
src/matcher.py; the branch codes are spelled out by hand below.

    python tests/fixtures/make_match_expected.py
"""

from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "documents"
COMPANIES = ["Apex Global Technologies", "Vertex Fintech", "Helix Robotics", "Terra Infra Projects", "Orion Systems"]
# Branch codes in the drive list, written out as the department names in the roster.
BRANCHES = {
    "Apex Global Technologies": {"Computer Science", "Information Technology", "Electronics"},  # CSE;IT;ECE;Data Science
    "Vertex Fintech": {"Computer Science", "Information Technology"},                             # CSE;IT;Mathematics
    "Helix Robotics": {"Mechanical", "Electronics"},                                              # Mechanical;ECE;EEE
    "Terra Infra Projects": {"Civil"},                                                            # Civil
    "Orion Systems": {"Electronics", "Computer Science"},                                         # ECE;EEE;CSE
}

raw = pd.read_excel(DOCS / "Mock_Placement.xlsx", header=None)
start = raw.index[raw[0].astype(str) == "Student ID"][0]
roster = raw.iloc[start + 1:].dropna(how="all")
roster.columns = [str(c) for c in raw.iloc[start]]
drives = pd.read_csv(DOCS / "sample_public_company_drives_2026.csv").set_index("Company")

rows = []
for company in COMPANIES:
    d = drives.loc[company]
    for _, s in roster.iterrows():
        failed = []
        if float(s["CGPA"]) < float(d.Min_CGPA):
            failed.append("cgpa")
        if float(s["Backlogs"]) > float(d.Max_Backlogs):
            failed.append("backlogs")
        if s["Specialization"] not in BRANCHES[company]:
            failed.append("branch")
        rows.append({"company": company, "student_id": s["Student ID"], "eligible": "yes" if not failed else "no",
                     "failed_rules": ";".join(failed)})
pd.DataFrame(rows).to_csv(Path(__file__).with_name("match_expected.csv"), index=False)
print(f"{len(rows)} rows")
