# Evaluation report

- Date: 2026-12-16
- Commit: `66e9ffd`
- Generator: `qwen2.5-coder:latest`; embeddings: `BAAI/bge-small-en-v1.5`; NLI: `cross-encoder/nli-deberta-v3-small`
- Benchmark: `eval/benchmark.json` (100 questions run); all calls over HTTP to `POST /api/v1/ask`
- Thresholds were tuned on the dev split only; the test split was run once.

## Summary

| Metric | dev | test |
|---|---|---|
| questions | 60 | 40 |
| accuracy | 0.93 | 0.75 |
| P@1 | 0.75 | 0.59 |
| P@3 | 0.82 | 0.65 |
| P@5 | 0.84 | 0.65 |
| hallucination_rate | 0.05 | 0.15 |
| abstain_rate | 0.15 | 0.25 |
| unanswerable_abstained | 8/9 | 6/6 |
| unsupported_sentence_rate | 0.02 | 0.12 |
| latency_p50_s | 2.50 | 3.23 |
| latency_p95_s | 5.37 | 8.03 |

Accuracy by question type:

- dev: doc 15/18, match 9/9, record 9/9, sql 15/15, unanswerable 8/9
- test: doc 7/12, match 6/6, record 4/6, sql 7/10, unanswerable 6/6

## Metric definitions

accuracy            answerable: right number (1% tolerance) / yes-no / ID set F1 >= 0.8 /
                      token F1 >= 0.6 / embedding similarity >= 0.85; unanswerable: abstained
  P@1, P@3, P@5       share of questions with a gold record id among the first k sources
  hallucination rate  answered (did not abstain) but wrong, over all questions
  abstain rate        share of questions answered "I could not find this in AMYPO's records."
  unsupported rate    sentences the NLI check drops / all sentences generated (answerable only)
  latency p50 / p95   wall time per request

## Per-question results

### dev

| id | type | ok | route | conf | s | answer | gold | sources |
|---|---|---|---|---|---|---|---|---|
| Q001 | sql | yes | sql | 0.988 | 2.9 | There are 30 students in the placement tracker. | 30 | mock_placement:* |
| Q002 | sql | yes | sql | 0.998 | 3.0 | Based on the database result, there are 11 students with a CGPA above 8.5. | 11 | mock_placement:* |
| Q003 | sql | yes | sql | 0.997 | 3.2 | The average CGPA of Computer Science students is 8.42. | 8.42 | mock_placement:* |
| Q005 | sql | yes | sql | 0.994 | 2.4 | Based on the database result, there are 6 students who have at least one backlog. | 6 | mock_placement:STU003, mock_placement:STU009, mock_placement:STU012 |
| Q006 | sql | yes | sql | 0.984 | 2.2 | There are 15 female students. | 15 | mock_placement:* |
| Q007 | sql | yes | sql | 0.985 | 2.4 | There are 5 students in the Mechanical department. | 5 | mock_placement:STU005, mock_placement:STU011, mock_placement:STU016 |
| Q009 | sql | yes | sql | 0.984 | 2.6 | There are 4 elective courses offered. | 4 | courses:* |
| Q010 | sql | yes | sql | 0.994 | 2.7 | The total number of credits across all core courses is 14. | 14 | courses:* |
| Q012 | sql | yes | sql | 0.988 | 3.3 | Vertex Fintech offers the highest CTC at 22.0. | Vertex Fintech at 22.0 LPA | company_drives_2026:Vertex Fintech |
| Q013 | sql | yes | sql | 0.994 | 3.0 | The average CTC across all company drives is ₹10.35 lakh. | 10.35 | company_drives_2026:* |
| Q015 | sql | yes | sql | 0.976 | 3.2 | Based on the database result, 4 companies allow at least one backlog. | 4 | company_drives_2026:* |
| Q019 | sql | yes | sql | 0.984 | 2.5 | A total of 23 O grades were awarded. | 23 | grades:* |
| Q020 | sql | yes | sql | 0.922 | 2.7 | The lowest attendance percentage recorded is 67.5%. | 67.5 | attendance:STU009/AMY101 |
| Q022 | sql | yes | sql | 0.984 | 3.8 | The average attendance percentage in AMY101 is 85.0%. | 85.25 | attendance:STU001/AMY101, attendance:STU002/AMY101, attendance:STU003/AMY101 |
| Q024 | sql | yes | sql | 0.983 | 2.3 | There are 5 students from the Civil department. | 5 | mock_placement:STU006, mock_placement:STU012, mock_placement:STU017 |
| Q026 | doc | yes | rag | 0.944 | 3.8 | To sit for placement drives, you need at least 80% attendance in placement training sessio | 80% attendance in placement training sessions | logged_queries:Q-0002, sample_public_placement_policy_handbook.txt#p1#c0, sample |
| Q027 | doc | yes | rag | 0.877 | 2.7 | If a student misses a registered drive without written approval from the placement officer | suspension from the next two drives | sample_public_placement_policy_handbook.txt#p1#c0, sample_public_placement_polic |
| Q029 | doc | yes | rag | 0.854 | 2.1 | Registration for each company drive closes 48 hours before the drive date [1]. | 48 hours before the drive date | sample_public_placement_policy_handbook.txt#p1#c0, sample_public_faq.md#p1#c0, d |
| Q030 | doc | yes | rag | 0.788 | 7.1 | An offer letter must be uploaded to the portal within 3 working days of receipt [2]. | within 3 working days | logged_queries:Q-0005, sample_public_placement_policy_handbook.txt#p1#c1, logged |
| Q031 | doc | yes | rag | 0.847 | 2.2 | A student who accepts an offer of 20 LPA or more is not allowed to sit for further drives  | not allowed to sit for further drives | logged_queries:Q-0005, sample_public_placement_policy_handbook.txt#p1#c1, sample |
| Q033 | doc | yes | rag | 0.806 | 3.3 | The Placement Office is located in the Main Block Room 110 [1]. It is open from 9:30 AM to | Main Block Room 110, 9:30 AM to 5:00 PM on working days | sample_public_placement_policy_handbook.txt#p1#c1, sample_public_placement_polic |
| Q035 | doc | no | rag | 0.801 | 2.2 | The CGPA cutoff for Apex Global Technologies is 7.50 [5]. | minimum CGPA of 7.50 with no active backlogs | company_drives_2026:Apex Global Technologies, drive_registrations_2026:STU004/Ap |
| Q039 | doc | yes | rag | 0.842 | 3.6 | The selection stages for Apex Global Technologies are as follows:  1. Online Technical Ass | online technical assessment, coding hackathon, two technical | drive_registrations_2026:STU001/Apex Global Technologies, drive_registrations_20 |
| Q040 | doc | yes | rag | 0.882 | 6.4 | To register for a placement drive, you must register on the placement portal before the dr | 10th and 12th mark sheets, latest semester grade sheet, coll | sample_public_faq.md#p1#c0, sample_public_placement_policy_handbook.txt#p1#c0, l |
| Q041 | doc | yes | rag | 0.859 | 3.6 | Mock interviews are held every Saturday from 10:00 to 13:00 in the Seminar Hall [1]. | every Saturday from 10:00 to 13:00 in the Seminar Hall | sample_public_faq.md#p1#c1, sample_public_interview_experiences.md#p1#c0, mock_p |
| Q043 | doc | yes | rag | 0.824 | 3.6 | Elective changes are allowed only in the first two weeks of the semester, with approval fr | only in the first two weeks of the semester, with the progra | sample_public_faq.md#p1#c0, logged_queries:Q-0009, student_skills:STU022/Revit |
| Q044 | doc | yes | rag | 0.885 | 3.7 | Formal business attire is expected for all on-campus and virtual interviews [1]. | formal business attire | sample_public_faq.md#p1#c1, sample_public_faq.md#p1#c0, sample_public_interview_ |
| Q045 | doc | no | rag | 0.375 | 3.1 | I could not find this in AMYPO's records. | within 5 working days | tickets:TCK-0825, tickets:TCK-5366, tickets:TCK-98B4 |
| Q048 | doc | yes | rag | 0.916 | 3.6 | Yes, a student can reappear for a course where they got RA [1]. The reappear fee is waived | yes, register for the supplementary assessment within 10 day | logged_queries:Q-0008, student_skills:STU022/Revit, student_skills:STU005/ANSYS |
| Q049 | doc | yes | rag | 0.934 | 2.4 | Your college ID card, two printed copies of your resume, and the drive admit email [1]. | college ID card, two printed resumes and the drive admit ema | logged_queries:Q-0010, sample_public_faq.md#p1#c0, sample_public_placement_polic |
| Q051 | doc | yes | rag | 0.805 | 6.3 | The Nimbus Analytics case round involved analysing a sales dataset in Excel or Python in 4 | analyse a sales dataset in Excel or Python in 45 minutes and | drive_registrations_2026:STU004/Nimbus Analytics, company_drives_2026:Nimbus Ana |
| Q053 | doc | no | match | 1.0 | 0.3 | 10 students are eligible for the Vertex Fintech drive. Best fit first (0.4 CGPA + 0.4 skil | CGPA 8.5 and above | company_drives_2026:Vertex Fintech, mock_placement:STU007, student_skills:STU007 |
| Q055 | doc | yes | rag | 0.861 | 3.3 | Yes, a Core Tier offer holder may attempt exactly one more drive in a higher tier [2]. | yes, exactly one more drive in a higher tier | sample_public_placement_policy_handbook.txt#p1#c1, logged_queries:Q-0005, sample |
| Q056 | record | yes | rag | 0.8 | 2.2 | Aarav Patel's CGPA is 8.2 [1]. | 8.2 | mock_placement:STU001, student_skills:STU001/Docker, drive_registrations_2026:ST |
| Q058 | record | yes | rag | 0.865 | 2.2 | Amit Kumar has 2 backlogs [1]. | 2 | mock_placement:STU009, attendance:STU009/AMY102, student_skills:STU009/IoT |
| Q059 | record | yes | sql | 0.961 | 3.5 | Megha Kapoor has completed 2 internships. | 2 | mock_placement:* |
| Q060 | record | yes | rag | 0.873 | 2.5 | Rohan Gupta got a grade B+ in AMY102 [1]. | B+ | grades:STU003/AMY102, grades:STU003/AMY202, grades:STU003/AMY101 |
| Q061 | record | yes | rag | 0.919 | 2.5 | STU010's attendance percentage in AMY202 is 83.3% [2]. | 83.3 | attendance:STU010/AMY102, attendance:STU010/AMY202, attendance:STU010/AMY201 |
| Q066 | record | yes | rag | 0.89 | 2.3 | The Helix Robotics drive is on 2025-11-26 [2]. | 2025-11-26 | drive_registrations_2026:STU005/Helix Robotics, company_drives_2026:Helix Roboti |
| Q067 | record | yes | rag | 0.922 | 2.1 | The Zenith Cloud Labs drive is located in Hyderabad [2]. | Hyderabad | drive_registrations_2026:STU001/Zenith Cloud Labs, company_drives_2026:Zenith Cl |
| Q068 | record | yes | rag | 0.876 | 2.1 | Session SES-08 is held in the Electronics Lab [1]. | Electronics Lab | schedule:SES-08, schedule:SES-04, schedule:SES-11 |
| Q070 | record | yes | rag | 0.91 | 2.3 | The placement status of STU020 is Not Placed [1]. | Not Placed | mock_placement:STU020, attendance:STU020/AMY303, attendance:STU020/AMY102 |
| Q072 | match | yes | match | 1.0 | 0.2 | 10 students are eligible for the Vertex Fintech drive. Best fit first (0.4 CGPA + 0.4 skil | STU002, STU004, STU007, STU010, STU013, STU018, STU019, STU0 | company_drives_2026:Vertex Fintech, mock_placement:STU007, student_skills:STU007 |
| Q075 | match | yes | match | 1.0 | 0.2 | 3 students are eligible for the Quasar Semiconductors drive. Best fit first (0.4 CGPA + 0. | STU014, STU020, STU025 | company_drives_2026:Quasar Semiconductors, mock_placement:STU025, student_skills |
| Q076 | match | yes | match | 1.0 | 0.2 | 12 students are eligible for the Zenith Cloud Labs drive. Best fit first (0.4 CGPA + 0.4 s | STU001, STU002, STU004, STU007, STU008, STU010, STU013, STU0 | company_drives_2026:Zenith Cloud Labs, mock_placement:STU001, student_skills:STU |
| Q077 | match | yes | match | 1.0 | 0.2 | Aarav Patel (STU001) is eligible for the Apex Global Technologies drive: CGPA 8.2 vs minim | yes | company_drives_2026:Apex Global Technologies, mock_placement:STU001, student_ski |
| Q078 | match | yes | match | 1.0 | 0.2 | Amit Kumar (STU009) is not eligible for the Apex Global Technologies drive: CGPA 6.9 vs mi | no | company_drives_2026:Apex Global Technologies, mock_placement:STU009 |
| Q081 | match | yes | match | 1.0 | 0.2 | Manish Singh (STU015) is not eligible for the Zenith Cloud Labs drive: CGPA 7.4 vs minimum | no | company_drives_2026:Zenith Cloud Labs, mock_placement:STU015, student_skills:STU |
| Q082 | match | yes | match | 1.0 | 0.2 | Anjali Pillai (STU022) is eligible for the Terra Infra Projects drive: CGPA 8.9 vs minimum | yes | company_drives_2026:Terra Infra Projects, mock_placement:STU022, student_skills: |
| Q084 | match | yes | match | 1.0 | 0.2 | Riya Bhatia (STU012) is eligible for 3 drive(s): Terra Infra Projects (fit 0.57; missing R | BlueRiver Software, Cobalt Consulting, Terra Infra Projects | company_drives_2026:Terra Infra Projects, mock_placement:STU012, student_skills: |
| Q085 | match | yes | match | 1.0 | 0.2 | Harsha Vardhan (STU027) is eligible for 2 drive(s): BlueRiver Software (fit 0.30; missing  | BlueRiver Software, Cobalt Consulting | company_drives_2026:BlueRiver Software, mock_placement:STU027, company_drives_20 |
| Q086 | unanswerable | yes | rag | 0.0 | 5.4 | I could not find this in AMYPO's records. | not in AMYPO's records | logged_queries:Q-0008, attendance:STU021/AMY101, attendance:STU021/AMY201 |
| Q087 | unanswerable | yes | out_of_scope | 0.0 | 0.3 | I could not find this in AMYPO's records. | not in AMYPO's records |  |
| Q088 | unanswerable | yes | rag | 0.0 | 4.0 | I could not find this in AMYPO's records. | not in AMYPO's records | sample_internal_placement_strategy_memo.txt#p1#c0, sample_public_placement_polic |
| Q089 | unanswerable | yes | rag | 0.0 | 2.2 | I could not find this in AMYPO's records. | not in AMYPO's records | company_drives_2026:Nimbus Analytics, company_drives_2026:Cobalt Consulting, dri |
| Q091 | unanswerable | no | sql | 0.997 | 2.7 | Based on the data provided, no students were placed in 2019. | not in AMYPO's records | mock_placement:* |
| Q092 | unanswerable | yes | out_of_scope | 0.0 | 0.2 | I could not find this in AMYPO's records. | not in AMYPO's records |  |
| Q095 | unanswerable | yes | out_of_scope | 0.0 | 0.2 | I could not find this in AMYPO's records. | not in AMYPO's records |  |
| Q099 | unanswerable | yes | rag | 0.0 | 3.5 | I could not find this in AMYPO's records. | not in AMYPO's records | sample_public_placement_policy_handbook.txt#p1#c1, logged_queries:Q-0002, sample |
| Q100 | unanswerable | yes | out_of_scope | 0.0 | 0.2 | I could not find this in AMYPO's records. | not in AMYPO's records |  |

### test

| id | type | ok | route | conf | s | answer | gold | sources |
|---|---|---|---|---|---|---|---|---|
| Q004 | sql | no | sql | 0.988 | 3.0 | Rahul Verma has the highest CGPA with 9.5. | Rahul Verma (STU007) with 9.5 | mock_placement:STU007 |
| Q008 | sql | no | sql | 0.978 | 3.4 | Based on the data provided, the average number of internships per student is 1.0. | 0.9 | mock_placement:STU001, mock_placement:STU002, mock_placement:STU003 |
| Q011 | sql | yes | sql | 0.987 | 2.4 | AMY102 has 3 modules. | 3 | modules:* |
| Q014 | sql | yes | sql | 0.96 | 2.8 | There are 7 company drives held on-campus. | 7 | company_drives_2026:* |
| Q016 | sql | yes | sql | 0.968 | 3.2 | There are 3 class sessions scheduled on Wednesday. | 3 | schedule:SES-05, schedule:SES-06, schedule:SES-07 |
| Q017 | sql | yes | sql | 0.985 | 3.2 | The average total marks in AMY102 is 80.53. | 80.53 | grades:STU001/AMY102 |
| Q018 | sql | yes | sql | 0.985 | 3.3 | The average total marks in AMY302 is 88.17. | 88.17 | grades:STU002/AMY302 |
| Q021 | sql | no | sql | 0.986 | 3.6 | There are 28 attendance records below 80 percent. | 27 | attendance:STU003/AMY101, attendance:STU003/AMY201, attendance:STU003/AMY202 |
| Q023 | sql | yes | sql | 0.989 | 2.7 | 14 students list Python as a skill. | 14 | student_skills:STU001/Python, student_skills:STU004/Python, student_skills:STU00 |
| Q025 | sql | yes | sql | 0.991 | 3.2 | Based on the database result, 5 students scored above 90 in the 10th standard. | 5 | mock_placement:STU002, mock_placement:STU007, mock_placement:STU010 |
| Q028 | doc | yes | sql | 0.893 | 8.7 | Based on the database result, a student is ineligible for every drive in the season if the | more than 2 active backlogs | mock_placement:STU003, mock_placement:STU009, mock_placement:STU012 |
| Q032 | doc | yes | rag | 0.871 | 3.4 | No, internship-only offers do not count as placement offers [6]. | No, internship-only offers do not count | sample_public_placement_policy_handbook.txt#p1#c1, sample_internal_placement_str |
| Q034 | doc | yes | rag | 0.78 | 3.2 | Using unfair means in any assessment leads to a ban for the full placement season [7]. | a ban for the full placement season | logged_queries:Q-0008, sample_public_placement_policy_handbook.txt#p1#c1, mock_p |
| Q036 | doc | yes | rag | 0.901 | 4.4 | The registration deadline for the Apex drive is October 20, 2025 at 17:00 IST [1]. | October 20, 2025 at 17:00 IST | sample_public_placement_circular_2026.txt#p1#c1, sample_public_placement_policy_ |
| Q037 | doc | no | rag | 0.821 | 3.9 | The stipend during the Apex probation period is INR 35,000/- per month [1]. | INR 35,000 per month for 6 months | sample_public_placement_circular_2026.txt#p1#c1, sample_public_placement_circula |
| Q038 | doc | no | sql | 0.907 | 8.0 | Students should carry 3 resume copies for the Apex interviews. | 3 updated hard copies | drive_registrations_2026:* |
| Q042 | doc | no | rag | 0.635 | 7.5 | The formula for CGPA is the sum of the product of the grade points and the credit hours fo | credit-weighted average of grade points: O = 10, A+ = 9, A = | tickets:TCK-29EA, tickets:TCK-5218, tickets:TCK-5FDD |
| Q046 | doc | yes | rag | 0.932 | 3.6 | Approved medical leave with a certificate submitted within 3 days is excluded from the cla | approved medical leave with a certificate within 3 days is e | logged_queries:Q-0011, attendance:STU001/AMY101, logged_queries:Q-0002 |
| Q047 | doc | yes | rag | 0.865 | 17.0 | The total mark of a course is calculated by adding the internal marks (out of 40) and the  | internal marks out of 40 plus external marks out of 60 | logged_queries:Q-0004, grades:*, grades:STU003/AMY101 |
| Q050 | doc | yes | rag | 0.884 | 3.9 | Certificates are issued by the Training & Placement Cell after the final assessment; raise | issued by the Training & Placement Cell after the final asse | logged_queries:Q-0007, logged_queries:Q-0011, sample_internal_placement_strategy |
| Q052 | doc | no | rag | 0.0 | 2.5 | I could not find this in AMYPO's records. | C pointers, bit manipulation and microcontroller basics | drive_registrations_2026:STU003/Orion Systems, company_drives_2026:Orion Systems |
| Q054 | doc | no | rag | 0.381 | 5.7 | I could not find this in AMYPO's records. | revise joins and indexing in SQL | sample_public_interview_experiences.md#p1#c0, sample_public_placement_circular_2 |
| Q057 | record | no | rag | 0.0 | 2.8 | I could not find this in AMYPO's records. | Electronics | student_skills:STU014/PCB Design, student_skills:STU014/IoT, student_skills:STU0 |
| Q062 | record | yes | rag | 0.912 | 3.5 | Dr. Venkatesh Iyer teaches AMY303 [1]. | Dr. Venkatesh Iyer | courses:AMY303, attendance:STU003/AMY303, grades:STU014/AMY303 |
| Q063 | record | yes | sql | 0.912 | 6.9 | The Aptitude and Professional Communication course is worth 2 credits. | 2 | courses:AMY202 |
| Q064 | record | yes | rag | 0.927 | 3.2 | Module M302-1 teaches SQL joins, window functions, and aggregation [1]. | SQL joins; window functions; aggregation | modules:M302-1, modules:M303-1, modules:M101-2 |
| Q065 | record | yes | rag | 0.902 | 2.7 | The CTC offered by Nimbus Analytics is 8.5 LPA [2]. | 8.5 LPA | drive_registrations_2026:STU004/Nimbus Analytics, company_drives_2026:Nimbus Ana |
| Q069 | record | no | rag | 0.405 | 3.5 | I could not find this in AMYPO's records. | SQL, Power BI, Flask | student_skills:STU002/SQL, student_skills:STU002/Flask, student_skills:STU002/Po |
| Q071 | match | yes | match | 1.0 | 0.2 | 16 students are eligible for the Apex Global Technologies drive. Best fit first (0.4 CGPA  | STU001, STU002, STU004, STU007, STU008, STU010, STU013, STU0 | company_drives_2026:Apex Global Technologies, mock_placement:STU029, student_ski |
| Q073 | match | yes | match | 1.0 | 0.2 | 7 students are eligible for the Helix Robotics drive. Best fit first (0.4 CGPA + 0.4 skill | STU005, STU011, STU014, STU016, STU020, STU021, STU025 | company_drives_2026:Helix Robotics, mock_placement:STU021, student_skills:STU021 |
| Q074 | match | yes | match | 1.0 | 0.2 | 5 students are eligible for the Terra Infra Projects drive. Best fit first (0.4 CGPA + 0.4 | STU006, STU012, STU017, STU022, STU028 | company_drives_2026:Terra Infra Projects, mock_placement:STU022, student_skills: |
| Q079 | match | yes | match | 1.0 | 0.2 | Rahul Verma (STU007) is eligible for the Vertex Fintech drive: CGPA 9.5 vs minimum 8.5 (pa | yes | company_drives_2026:Vertex Fintech, mock_placement:STU007, student_skills:STU007 |
| Q080 | match | yes | match | 1.0 | 0.2 | Vikram Reddy (STU005) is eligible for the Helix Robotics drive: CGPA 7.9 vs minimum 7 (pas | yes | company_drives_2026:Helix Robotics, mock_placement:STU005, student_skills:STU005 |
| Q083 | match | yes | match | 1.0 | 0.2 | Priya Sharma (STU002) is eligible for 6 drive(s): Cobalt Consulting (fit 0.70; missing Exc | Apex Global Technologies, Nimbus Analytics, Vertex Fintech,  | company_drives_2026:Cobalt Consulting, mock_placement:STU002, student_skills:STU |
| Q090 | unanswerable | yes | out_of_scope | 0.0 | 0.2 | I could not find this in AMYPO's records. | not in AMYPO's records |  |
| Q093 | unanswerable | yes | out_of_scope | 0.0 | 0.2 | I could not find this in AMYPO's records. | not in AMYPO's records |  |
| Q094 | unanswerable | yes | out_of_scope | 0.0 | 0.2 | I could not find this in AMYPO's records. | not in AMYPO's records |  |
| Q096 | unanswerable | yes | rag | 0.0 | 2.0 | I could not find this in AMYPO's records. | not in AMYPO's records | student_skills:STU001/Docker, student_skills:STU001/AWS, student_skills:STU001/P |
| Q097 | unanswerable | yes | rag | 0.0 | 2.8 | I could not find this in AMYPO's records. | not in AMYPO's records | schedule:SES-01, modules:M101-3, schedule:SES-11 |
| Q098 | unanswerable | yes | rag | 0.0 | 4.9 | I could not find this in AMYPO's records. | not in AMYPO's records | company_drives_2026:Vertex Fintech, company_drives_2026:Nimbus Analytics, compan |

