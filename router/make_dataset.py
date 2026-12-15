"""Build router/questions.csv: labelled questions for the query router.

Classes:
  sql            counts, averages, extremes, filtered lists over the tables
  record_lookup  one fact about one named student, company, course, module or session
  doc            policies, circulars, FAQ, processes (prose documents)
  match          placement eligibility / matching / skill gaps
  out_of_scope   anything AMYPO's records cannot answer

Phrasings are written per class and filled with entities from the sample data, then
split 300 train / 60 held-out (stratified, fixed seed). Held-out questions use their own
templates where possible, so the test is not a copy of training text.

    python router/make_dataset.py
"""

import csv
import random
from pathlib import Path

rng = random.Random(7)
OUT = Path(__file__).resolve().parent / "questions.csv"

students = ["Aarav Patel", "Priya Sharma", "Rohan Gupta", "Ananya Singh", "Vikram Reddy", "Neha Desai",
            "Rahul Verma", "Sneha Iyer", "Amit Kumar", "Pooja Joshi", "Karan Mehta", "Riya Bhatia"]
ids = [f"STU{n:03d}" for n in range(1, 31)]
companies = ["Apex Global Technologies", "Nimbus Analytics", "Orion Systems", "Vertex Fintech", "BlueRiver Software",
             "Helix Robotics", "Cobalt Consulting", "Zenith Cloud Labs", "Terra Infra Projects", "Quasar Semiconductors"]
short_co = ["Apex", "Nimbus", "Orion", "Vertex", "BlueRiver", "Helix", "Cobalt", "Zenith", "Terra", "Quasar"]
courses = ["AMY101", "AMY102", "AMY201", "AMY202", "AMY301", "AMY302", "AMY303", "AMY304"]
course_names = ["Programming in Python", "Data Structures and Algorithms", "Full Stack Web Development",
                "Aptitude and Professional Communication", "Cloud Computing and DevOps", "Data Analytics with SQL",
                "Embedded Systems and IoT", "CAD and Design Automation"]
modules = ["M101-1", "M102-2", "M201-3", "M302-1", "M303-2", "M304-1"]
depts = ["Computer Science", "Information Technology", "Electronics", "Mechanical", "Civil"]
skills = ["Python", "SQL", "React", "Docker", "AutoCAD", "MATLAB", "Java", "Power BI"]

T = {
    "sql": [
        "How many students have a CGPA above {n}?", "How many students are in {dept}?",
        "What is the average CGPA of {dept} students?", "Which student has the highest CGPA?",
        "List all students with more than {k} backlogs.", "How many companies are visiting in December?",
        "What is the average CTC across all drives?", "Which company offers the highest package?",
        "How many students registered for {co}?", "What is the average attendance in {course}?",
        "How many students scored an O grade in {course}?", "List students with attendance below {p} percent.",
        "What is the total number of credits for core courses?", "How many elective courses are offered?",
        "Count the students who are placed.", "Which course has the lowest average marks?",
        "How many modules does {course} have?", "What is the maximum CTC offered by a Core tier company?",
        "Show all drives with minimum CGPA of {n} or less.", "How many students know {skill}?",
        "Average total marks of students in {course}?", "Number of female students in the batch?",
        "How many sessions are scheduled on {day}?", "Which students have zero backlogs and CGPA over {n}?",
        "What percentage of students have internships?", "Top 5 students by CGPA",
        "Give me the count of students per department", "What is the minimum attendance recorded in {course}?",
        "Number of students in the {dept} stream", "Mean marks in {course}", "Median CGPA of the batch?",
        "Which company pays the highest salary?", "Lowest package among all drives?", "Total number of drives",
        "Sum of credits across all courses", "Count of registrations for {short}", "How many applied to {co}?",
        "Highest attendance in {course}?", "Average package for Dream companies", "Students with CGPA below {n}?",
        "Which branch has the most students?", "How many students have more than one internship?",
        "Proportion of students with backlogs", "List the companies hiring in Bengaluru",
        "Which courses carry 4 credits?", "Total students in the placement tracker",
    ],
    "record_lookup": [
        "What is {student}'s CGPA?", "Show the profile of {sid}.", "How many backlogs does {student} have?",
        "Who teaches {course}?", "What is the CTC offered by {co}?", "When is the {short} drive?",
        "What role is {co} hiring for?", "What grade did {student} get in {course}?",
        "What is the attendance of {sid} in {course}?", "Which skills does {student} have?",
        "What does module {module} cover?", "How many credits is {cname}?", "Where is the {short} drive held?",
        "What is the placement status of {sid}?", "Which department is {student} in?",
        "What is the minimum CGPA for {co}?", "When does the {cname} class meet?", "Is the {short} drive virtual?",
        "Which semester is {course} taught in?", "What did {sid} score in {course}?",
        "Tell me about {co}", "Details of course {course}", "What room is {course} in?",
        "What is the registration status of {student} for {short}?",
        "{student}'s department?", "Salary offered by {co}", "Pay package at {short}?", "{co} drive date",
        "Mode of the {short} drive?", "Tier of {co}?", "Stream of {sid}?", "Internships done by {student}?",
        "{sid} marks in {course}", "Credits of {course}?", "Instructor of {cname}", "Timing of {course} class",
        "What is {sid}'s 12th percentage?", "Max backlogs allowed by {co}?", "{student} CGPA",
        "Which round did {student} reach at {short}?",
    ],
    "doc": [
        "What is the minimum attendance required for placements?", "What is the dress code for interviews?",
        "How do I register for a placement drive?", "What documents are needed for verification?",
        "What happens if I miss a registered drive?", "What is the one student one offer policy?",
        "How is CGPA calculated?", "Can I change my elective course?", "Are mock interviews available?",
        "Who do I contact for a wrong grade entry?", "How do I get my course completion certificate?",
        "Can I reappear for a course I failed?", "Are medical leave days counted in attendance?",
        "What should I bring to an on-campus drive?", "What is the placement policy for backlogs?",
        "What does the latest placement circular say?", "What was the interview process at {short} last year?",
        "What is the policy on accepting a second offer?", "How long does a grade correction take?",
        "When do registrations close before a drive?", "What are the rules in the placement handbook?",
        "Tips from seniors for the {short} interview", "Is there a penalty for skipping a drive?",
        "What is the reappear fee?", "What is the process for document verification?",
        "Is a laptop required for the placement training?", "How are interview slots allotted?",
        "What is the policy if I reject an offer?", "Can I attend two drives on the same day?",
        "What does the strategy memo say about the placement season?", "How early should I reach the drive venue?",
        "What is the code of conduct during drives?", "How do I report a problem with my registration?",
        "What does the handbook say about internships?", "How are students informed about new drives?",
        "What is the grading scale?", "What is the procedure to raise a ticket?",
        "Explain the placement training rules", "What are the attendance rules for training sessions?",
        "Do Dream offers have special rules?", "What is the refund policy for exam fees?",
        "What happens after I accept an offer?", "My marks are entered wrongly, what should I do?",
        "Whom should I contact about an attendance error?", "Is formal dress mandatory?",
        "Can I skip a drive after registering?", "Rules for students with backlogs in placements",
        "Procedure for supplementary exams", "Where do I raise a complaint?",
    ],
    "match": [
        "Which students are eligible for {co}?", "Is {student} eligible for the {short} drive?",
        "Which drives can {sid} apply to?", "Am I eligible for {co}?", "Who should we shortlist for {short}?",
        "What skills does {student} need for {co}?", "Rank the best candidates for {short}.",
        "Which companies match {student}'s profile?", "What is {sid} missing to qualify for {short}?",
        "Recommend students for the {short} role", "Can {student} apply to {co} with their backlogs?",
        "Which modules should {sid} take to become eligible for {short}?", "Skill gap of {student} for {short}",
        "Top candidates for {co}", "Does {sid} meet the criteria for {short}?",
        "Which {dept} students qualify for {short}?", "Does {student} meet the {short} cutoff?",
        "Is {sid} within the CGPA cutoff for {co}?", "What must {student} improve to get into {short}?",
        "Which students fit the {short} criteria?", "Candidates suitable for {co}", "Is {student} a fit for {short}?",
        "Gap analysis for {sid} against {co}", "Which openings suit {student}?", "Can {sid} register for {short}?",
    ],
    "out_of_scope": [
        "What is the weather in Chennai today?", "Who won the cricket world cup?", "Write a poem about rain",
        "What is the capital of France?", "How do I cook biryani?", "Tell me a joke",
        "What is the price of Bitcoin?", "Who is the prime minister of India?", "Translate hello into Spanish",
        "Recommend a good movie", "What is the stock price of Infosys?", "Solve 2x + 3 = 11",
        "Write Python code for a snake game", "What is the meaning of life?", "Book a train ticket to Delhi",
        "What are the symptoms of flu?", "How far is the moon?", "Who invented the telephone?",
        "What is the latest iPhone model?", "Play some music", "How do I fix my wifi?",
        "Summarise the news today", "What is your favourite colour?", "Explain quantum computing",
        "What is the salary of a Google engineer in the US?", "How do I apply for a passport?",
        "What time is it in London?", "Give me a workout plan", "Who is the CEO of Tesla?",
        "Recommend a laptop under 50000", "What is the population of China?", "How do I make a website for free?",
        "Who won the Oscar for best actor?", "What is machine learning?", "Write an essay on pollution",
        "What's the best programming language in general?", "Where can I watch the football match?",
        "How do I invest in mutual funds?", "Tell me about the history of Rome", "What's the speed of light?",
        "Find me a girlfriend", "Order pizza for me", "What is the boiling point of water?",
        "Who is the richest person in the world?", "How do I renew my driving licence?",
        "What are good places to visit in Goa?", "Help me with my chemistry homework",
        "What is the exchange rate of the euro?", "Generate an image of a cat", "What day is it today?",
        "Which is the tallest building in the world?", "How do vaccines work?", "Recommend a novel to read",
        "Who is the coach of the Indian football team?", "What is the full form of NASA?",
        "How do I start a podcast?", "Write a tweet about AI", "What are the rules of chess?",
        "Is coffee bad for health?", "How many planets are in the solar system?",
        "What is the inflation rate in India?", "Convert 50 euros to dollars", "What is the area of Canada?",
        "Who is the president of the USA?", "What is the population of Tokyo?", "Best restaurants near me",
        "How many calories in an apple?", "Who won the last Formula 1 race?",
    ],
}

# Held-out phrasings: different wording from the training templates.
H = {
    "sql": ["Count how many students belong to {dept}.", "Mean CGPA for the {dept} branch?",
            "Which drive pays the most?", "How many people know {skill}?",
            "Number of students with CGPA greater than {n}", "Lowest attendance percentage in {course}?",
            "How many drives are On-campus?", "Average marks scored in {course}",
            "Which three companies have the highest CTC?", "How many students are not placed yet?",
            "Total registrations for {co}?", "How many students got RA in {course}?"],
    "record_lookup": ["Give me {sid}'s CGPA.", "Faculty for {course}?", "Package offered by {co}?",
                      "Date of the {short} drive?", "{student} grade in {course}", "Attendance of {student} in {course}",
                      "Location of the {short} drive", "What does {module} teach?", "Branch of {student}?",
                      "Credits for {cname}", "Status of {student}'s {short} application", "Room for {course}"],
    "doc": ["Required attendance to sit for placements?", "What should I wear to an interview?",
            "Steps to register for a drive", "What if I skip a drive I registered for?", "Rules on multiple offers",
            "Can I switch electives?", "Do you run mock interviews?", "Certificate missing, what do I do?",
            "Is medical leave excluded from attendance?", "Grade sheet wrong, who fixes it?",
            "Explain the reappear process", "Deadline to register before a drive?"],
    "match": ["Eligible candidates for {short}?", "Can {sid} sit for {co}?", "Drives open to {student}?",
              "Shortlist students for {co}", "Gaps {student} must close for {short}", "Is {sid} qualified for {short}?",
              "Best matches for the {short} opening", "What should {student} learn for {short}?",
              "Which {dept} students can apply to {co}?", "Companies {sid} qualifies for",
              "Does {student} clear the {short} cutoff?", "Recommend courses for {sid} to qualify for {short}"],
    "out_of_scope": ["Is it going to rain tomorrow?", "Who scored the most runs in IPL?", "Write me a love letter",
                     "What is the GDP of Japan?", "Give me a pasta recipe", "Best phone under 20000?",
                     "How old is the universe?", "Convert 100 USD to INR", "Who wrote Hamlet?",
                     "Teach me guitar chords", "What's trending on Twitter?", "How do I lose weight?"],
}


def fill(template: str) -> str:
    return template.format(
        n=rng.choice(["7", "7.5", "8", "8.5", "9"]), k=rng.choice(["0", "1", "2"]), p=rng.choice(["70", "75", "80"]),
        dept=rng.choice(depts), co=rng.choice(companies), short=rng.choice(short_co), course=rng.choice(courses),
        cname=rng.choice(course_names), student=rng.choice(students), sid=rng.choice(ids), module=rng.choice(modules),
        skill=rng.choice(skills), day=rng.choice(["Monday", "Wednesday", "Friday"]))


def main():
    rows, seen = [], set()
    for label, templates in T.items():
        count, attempts = 0, 0
        while count < 70 and attempts < 5000:  # fixed-text classes stop when phrasings run out
            attempts += 1
            q = fill(rng.choice(templates))
            if q not in seen:
                seen.add(q)
                count += 1
                rows.append((q, label, "train"))
    for label, templates in H.items():
        for t in templates:
            q = fill(t)
            if q not in seen:
                seen.add(q)
                rows.append((q, label, "test"))
    with open(OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["question", "label", "split"])
        w.writerows(rows)
    print(f"{OUT.name}: {sum(r[2] == 'train' for r in rows)} train, {sum(r[2] == 'test' for r in rows)} test")


if __name__ == "__main__":
    main()
