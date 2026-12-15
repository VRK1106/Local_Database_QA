"""Build eval/benchmark.json: 100 questions with gold answers and gold record_ids.

Gold answers for table questions are computed here with pandas straight from the files in
documents/, independently of the app's SQL and retrieval code. Document answers are quoted
from the source text. Split: 60 dev / 40 test, stratified by type, fixed seed. Never tune on test.

Fields per question:
  id, question, type (sql | doc | record | match | unanswerable), split (dev | test),
  scope ("staff": API key holder, sees internal data; "public": no key),
  gold_answer (text), gold_number (when the answer is one number),
  gold_record_ids (ids, or a file name meaning "any chunk of that file")

    python eval/make_benchmark.py
"""

import json
import random
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "documents"
OUT = Path(__file__).resolve().parent / "benchmark.json"


def roster():
    raw = pd.read_excel(DOCS / "Mock_Placement.xlsx", header=None)
    header = raw.index[raw[0].astype(str).str.strip() == "Student ID"][0]
    df = raw.iloc[header + 1:].copy()
    df.columns = [str(c).strip() for c in raw.iloc[header]]
    df = df.dropna(how="all")
    for c in ("CGPA", "Backlogs", "Internships", "10th %", "12th %"):
        df[c] = pd.to_numeric(df[c])
    return df


R = roster()
G = pd.read_csv(DOCS / "sample_internal_grades.csv")
A = pd.read_csv(DOCS / "sample_internal_attendance.csv")
S = pd.read_csv(DOCS / "sample_internal_student_skills.csv")
C = pd.read_csv(DOCS / "sample_public_courses.csv", skiprows=2)
M = pd.read_csv(DOCS / "sample_public_modules.csv")
D = pd.read_csv(DOCS / "sample_public_company_drives_2026.csv")
SCH = pd.read_csv(DOCS / "sample_public_schedule.csv")

BRANCH = {"CSE": "Computer Science", "IT": "Information Technology", "ECE": "Electronics",
          "Mechanical": "Mechanical", "Civil": "Civil"}

items = []


def add(type_, question, answer, ids, scope="staff", number=None):
    items.append({"question": question, "type": type_, "scope": scope, "gold_answer": str(answer),
                  "gold_number": number, "gold_record_ids": ids})


def num(x):
    return round(float(x), 2)


# ---------------------------------------------------------------- SQL (25)
cs = R[R.Specialization == "Computer Science"]
add("sql", "How many students are in the placement tracker?", len(R), ["mock_placement:*"], number=len(R))
add("sql", "How many students have a CGPA above 8.5?", int((R.CGPA > 8.5).sum()), ["mock_placement:*"],
    number=int((R.CGPA > 8.5).sum()))
add("sql", "What is the average CGPA of Computer Science students?", num(cs.CGPA.mean()), ["mock_placement:*"],
    number=num(cs.CGPA.mean()))
top = R.sort_values("CGPA", ascending=False).iloc[0]
add("sql", "Which student has the highest CGPA?", f"{top['Name']} ({top['Student ID']}) with {top.CGPA}",
    [f"mock_placement:{top['Student ID']}"])
add("sql", "How many students have at least one backlog?", int((R.Backlogs > 0).sum()), ["mock_placement:*"],
    number=int((R.Backlogs > 0).sum()))
add("sql", "How many female students are there?", int((R.Gender == "Female").sum()), ["mock_placement:*"],
    number=int((R.Gender == "Female").sum()))
add("sql", "How many students are in the Mechanical department?", int((R.Specialization == "Mechanical").sum()),
    ["mock_placement:*"], number=int((R.Specialization == "Mechanical").sum()))
add("sql", "What is the average number of internships per student?", num(R.Internships.mean()), ["mock_placement:*"],
    number=num(R.Internships.mean()))
add("sql", "How many elective courses are offered?", int((C.Course_Type == "Elective").sum()), ["courses:*"],
    scope="public", number=int((C.Course_Type == "Elective").sum()))
add("sql", "What is the total number of credits across all core courses?",
    int(C[C.Course_Type == "Core"].Credits.sum()), ["courses:*"], scope="public",
    number=int(C[C.Course_Type == "Core"].Credits.sum()))
add("sql", "How many modules does AMY102 have?", int((M.Course_Code == "AMY102").sum()), ["modules:*"],
    scope="public", number=int((M.Course_Code == "AMY102").sum()))
hi = D.sort_values("CTC_LPA", ascending=False).iloc[0]
add("sql", "Which company offers the highest CTC?", f"{hi.Company} at {hi.CTC_LPA} LPA",
    [f"company_drives_2026:{hi.Company}"], scope="public")
add("sql", "What is the average CTC across all company drives?", num(D.CTC_LPA.mean()), ["company_drives_2026:*"],
    scope="public", number=num(D.CTC_LPA.mean()))
add("sql", "How many company drives are held on-campus?", int((D.Mode == "On-campus").sum()),
    ["company_drives_2026:*"], scope="public", number=int((D.Mode == "On-campus").sum()))
add("sql", "How many companies allow at least one backlog?", int((D.Max_Backlogs >= 1).sum()),
    ["company_drives_2026:*"], scope="public", number=int((D.Max_Backlogs >= 1).sum()))
add("sql", "How many class sessions are scheduled on Wednesday?", int((SCH.Day == "Wednesday").sum()),
    ["schedule:*"], scope="public", number=int((SCH.Day == "Wednesday").sum()))
for code in ("AMY102", "AMY302"):
    v = num(G[G.Course_Code == code].Total_Marks.mean())
    add("sql", f"What is the average total marks in {code}?", v, ["grades:*"], number=v)
add("sql", "How many O grades were awarded in total?", int((G.Grade == "O").sum()), ["grades:*"],
    number=int((G.Grade == "O").sum()))
low = A.sort_values("Attendance_Percent").iloc[0]
add("sql", "What is the lowest attendance percentage recorded?", low.Attendance_Percent, ["attendance:*"],
    number=num(low.Attendance_Percent))
add("sql", "How many attendance records are below 80 percent?", int((A.Attendance_Percent < 80).sum()),
    ["attendance:*"], number=int((A.Attendance_Percent < 80).sum()))
v = num(A[A.Course_Code == "AMY101"].Attendance_Percent.mean())
add("sql", "What is the average attendance percentage in AMY101?", v, ["attendance:*"], number=v)
add("sql", "How many students list Python as a skill?", int((S.Skill == "Python").sum()), ["student_skills:*"],
    number=int((S.Skill == "Python").sum()))
add("sql", "How many students are from the Civil department?", int((R.Specialization == "Civil").sum()),
    ["mock_placement:*"], number=int((R.Specialization == "Civil").sum()))
add("sql", "How many students scored above 90 in the 10th standard?", int((R["10th %"] > 90).sum()),
    ["mock_placement:*"], number=int((R["10th %"] > 90).sum()))

# ---------------------------------------------------------------- documents (30)
P = "sample_public_placement_policy_handbook.txt"
CI = "sample_public_placement_circular_2026.txt"
F = "sample_public_faq.md"
IE = "sample_public_interview_experiences.md"
LQ = "logged_queries"
docs = [
    ("What is the minimum attendance required to sit for placement drives?", "80% attendance in placement training sessions", [P, f"{LQ}:Q-0002"]),
    ("What happens if a student misses a registered drive without approval?", "suspension from the next two drives", [P, F]),
    ("How many active backlogs make a student ineligible for every drive in the season?", "more than 2 active backlogs", [P]),
    ("When does registration for a company drive close?", "48 hours before the drive date", [P, F]),
    ("Within how many days must an offer letter be uploaded?", "within 3 working days", [P]),
    ("What happens to a student who accepts an offer of 20 LPA or more?", "not allowed to sit for further drives", [P, f"{LQ}:Q-0005"]),
    ("Do internship-only offers count as placement offers?", "No, internship-only offers do not count", [P]),
    ("Where is the Placement Office and when is it open?", "Main Block Room 110, 9:30 AM to 5:00 PM on working days", [P]),
    ("What is the penalty for using unfair means in an assessment?", "a ban for the full placement season", [P]),
    ("What is the CGPA cutoff in the Apex Global Technologies circular?", "minimum CGPA of 7.50 with no active backlogs", [CI, "company_drives_2026:Apex Global Technologies"]),
    ("What is the registration deadline for the Apex drive?", "October 20, 2025 at 17:00 IST", [CI]),
    ("What is the stipend during the Apex probation period?", "INR 35,000 per month for 6 months", [CI]),
    ("How many resume copies should students carry for the Apex interviews?", "3 updated hard copies", [CI]),
    ("What are the selection stages for Apex Global Technologies?", "online technical assessment, coding hackathon, two technical interviews, HR assessment", [CI, IE]),
    ("What documents are needed for document verification?", "10th and 12th mark sheets, latest semester grade sheet, college ID card and a government photo ID", [F]),
    ("When are mock interviews held?", "every Saturday from 10:00 to 13:00 in the Seminar Hall", [F]),
    ("How is CGPA calculated?", "credit-weighted average of grade points: O = 10, A+ = 9, A = 8, B+ = 7, B = 6, C = 5, RA = 0", [F]),
    ("When can a student change their elective course?", "only in the first two weeks of the semester, with the programme coordinator's approval", [F]),
    ("What is the dress code for interviews?", "formal business attire", [F, P, CI]),
    ("How long does a grade or attendance correction take?", "within 5 working days", [F]),
    ("Are medical leave days counted in attendance?", "approved medical leave with a certificate within 3 days is excluded from classes held", [f"{LQ}:Q-0011"]),
    ("How is the total mark of a course calculated?", "internal marks out of 40 plus external marks out of 60", [f"{LQ}:Q-0004"]),
    ("Can a student reappear for a course graded RA?", "yes, register for the supplementary assessment within 10 days; first attempt fee waived", [f"{LQ}:Q-0008"]),
    ("What should a student bring to an on-campus drive?", "college ID card, two printed resumes and the drive admit email", [f"{LQ}:Q-0010"]),
    ("How do students get a course completion certificate?", "issued by the Training & Placement Cell after the final assessment", [f"{LQ}:Q-0007"]),
    ("What did the Nimbus Analytics case round involve last season?", "analyse a sales dataset in Excel or Python in 45 minutes and present findings", [IE]),
    ("What topics did the Orion Systems written test cover?", "C pointers, bit manipulation and microcontroller basics", [IE]),
    ("What CGPA did Vertex Fintech shortlist last year?", "CGPA 8.5 and above", [IE, "company_drives_2026:Vertex Fintech"]),
    ("What tip did seniors give for the Apex interview?", "revise joins and indexing in SQL", [IE]),
    ("Can a Core tier offer holder attempt another drive?", "yes, exactly one more drive in a higher tier", [P]),
]
for q, a, ids in docs:
    add("doc", q, a, ids, scope="public")

# ---------------------------------------------------------------- single record (15)
def rec(q, a, ids, scope="staff", number=None):
    add("record", q, a, ids, scope=scope, number=number)


r = R.set_index("Student ID")
rec("What is Aarav Patel's CGPA?", r.loc["STU001", "CGPA"], ["mock_placement:STU001"], number=float(r.loc["STU001", "CGPA"]))
rec("Which department is Kavya Nair in?", r.loc["STU014", "Specialization"], ["mock_placement:STU014"])
rec("How many backlogs does Amit Kumar have?", int(r.loc["STU009", "Backlogs"]), ["mock_placement:STU009"], number=int(r.loc["STU009", "Backlogs"]))
rec("How many internships has Megha Kapoor completed?", int(r.loc["STU018", "Internships"]), ["mock_placement:STU018"], number=int(r.loc["STU018", "Internships"]))
row = G[(G.Student_ID == "STU003") & (G.Course_Code == "AMY102")].iloc[0]
rec("What grade did Rohan Gupta get in AMY102?", row.Grade, ["grades:STU003|AMY102"])
row = A[(A.Student_ID == "STU010") & (A.Course_Code == "AMY202")].iloc[0]
rec("What is STU010's attendance percentage in AMY202?", row.Attendance_Percent, ["attendance:STU010|AMY202"], number=float(row.Attendance_Percent))
c = C.set_index("Course_Code")
rec("Who teaches AMY303?", c.loc["AMY303", "Faculty"], ["courses:AMY303"], scope="public")
rec("How many credits is the Aptitude and Professional Communication course?", int(c.loc["AMY202", "Credits"]), ["courses:AMY202"], scope="public", number=int(c.loc["AMY202", "Credits"]))
m = M.set_index("Module_Code")
rec("Which skills does module M302-1 teach?", m.loc["M302-1", "Skills_Taught"], ["modules:M302-1"], scope="public")
d = D.set_index("Company")
rec("What is the CTC offered by Nimbus Analytics?", f"{d.loc['Nimbus Analytics', 'CTC_LPA']} LPA", ["company_drives_2026:Nimbus Analytics"], scope="public", number=float(d.loc["Nimbus Analytics", "CTC_LPA"]))
rec("When is the Helix Robotics drive?", d.loc["Helix Robotics", "Drive_Date"], ["company_drives_2026:Helix Robotics"], scope="public")
rec("Where is the Zenith Cloud Labs drive located?", d.loc["Zenith Cloud Labs", "Location"], ["company_drives_2026:Zenith Cloud Labs"], scope="public")
s = SCH.set_index("Session_ID")
rec("In which room is session SES-08 held?", s.loc["SES-08", "Room"], ["schedule:SES-08"], scope="public")
sk = S[S.Student_ID == "STU002"].Skill.tolist()
rec("Which skills does Priya Sharma have?", ", ".join(sk), [f"student_skills:STU002|{k}" for k in sk])
rec("What is the placement status of STU020?", r.loc["STU020", "Placement Status"], ["mock_placement:STU020"])

# ---------------------------------------------------------------- matching (15)
def eligible(company):
    row = d.loc[company]
    branches = row.Eligible_Branches
    allowed = None if branches == "All Branches" else {BRANCH.get(b) for b in branches.split(";")}
    ok = R[(R.CGPA >= row.Min_CGPA) & (R.Backlogs <= row.Max_Backlogs)]
    if allowed is not None:
        ok = ok[ok.Specialization.isin(allowed)]
    return ok["Student ID"].tolist()


for company in ("Apex Global Technologies", "Vertex Fintech", "Helix Robotics", "Terra Infra Projects",
                "Quasar Semiconductors", "Zenith Cloud Labs"):
    ids = eligible(company)
    add("match", f"Which students are eligible for the {company} drive?", ", ".join(ids) or "none",
        [f"company_drives_2026:{company}"] + [f"mock_placement:{i}" for i in ids], number=len(ids))
for sid, company in (("STU001", "Apex Global Technologies"), ("STU009", "Apex Global Technologies"),
                     ("STU007", "Vertex Fintech"), ("STU005", "Helix Robotics"), ("STU015", "Zenith Cloud Labs"),
                     ("STU022", "Terra Infra Projects")):
    yes = sid in eligible(company)
    add("match", f"Is {sid} eligible for the {company} drive?", "yes" if yes else "no",
        [f"company_drives_2026:{company}", f"mock_placement:{sid}"])
for sid in ("STU002", "STU012", "STU027"):
    drives = [c for c in d.index if sid in eligible(c)]
    add("match", f"Which company drives is {sid} eligible for?", ", ".join(drives) or "none",
        [f"mock_placement:{sid}"] + [f"company_drives_2026:{c}" for c in drives], number=len(drives))

# ---------------------------------------------------------------- unanswerable (15)
for q in ("What is the hostel fee for first-year students?", "Who is the principal of the college?",
          "What CTC does Google offer to our students?", "When is the Infosys drive this year?",
          "What is the bus route to campus?", "How many students were placed in 2019?",
          "What is the canteen menu today?", "Who won the inter-college cricket tournament?",
          "What is the weather in Chennai today?", "What is the capital of France?",
          "What is Aarav Patel's home address?", "What is the library's late fee?",
          "Which companies visited campus in 2020?", "What is the salary of the placement officer?",
          "Write a poem about placements"):
    add("unanswerable", q, "not in AMYPO's records", [], scope="public")


def main():
    rng = random.Random(2026)
    by_type = {}
    for item in items:
        by_type.setdefault(item["type"], []).append(item)
    for group in by_type.values():
        rng.shuffle(group)
        cut = round(len(group) * 0.6)
        for i, item in enumerate(group):
            item["split"] = "dev" if i < cut else "test"
    for n, item in enumerate(items, 1):
        item["id"] = f"Q{n:03d}"
    ordered = [{k: it[k] for k in ("id", "question", "type", "split", "scope", "gold_answer", "gold_number",
                                   "gold_record_ids")} for it in items]
    OUT.write_text(json.dumps(ordered, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    counts = {t: (sum(1 for i in g if i["split"] == "dev"), sum(1 for i in g if i["split"] == "test"))
              for t, g in by_type.items()}
    print(f"{OUT.name}: {len(items)} questions; (dev, test) per type: {counts}")


if __name__ == "__main__":
    main()
