# Live Demo Script (7–8 minutes)

Two presenters: **Sanjai M S** (team lead, drives the story) and **Reshekumar V** (drives the laptop).
Every question below has been run on the current build; expected results are listed so you notice
at once if something is off.

## Before the judges arrive (10 minutes earlier)

1. Plug in power. Close Chrome tabs, Teams, games — anything using the GPU.
2. **Stop any other Ollama** (tray icon → Quit). Only the Docker one may run.
3. `docker compose up -d` and wait until `docker compose ps` shows all four containers `healthy`.
4. Warm the model (first answer after a restart takes ~30 s): log in as `admin` and ask
   *"What is the policy on dream offers?"* once.
5. First login on each account asks for a new password (all three demo accounts are seeded with
   a forced change). Do this once before the demo and use the new passwords below.
   Open three browser tabs, already logged in, zoom 110 %:
   - Tab 1: `stu001` / `Password@123` (student)
   - Tab 2: `admin` / `admin123` (placement officer) — use a private window
   - Tab 3: `dev_admin` / `DeveloperPass@1234` (developer) — another browser or profile
6. Allow the microphone once in Tab 1 (click the mic, Allow, then stop).
7. **Turn Wi‑Fi off** and leave it off for the whole demo. That is the point.

## Flow

| # | Who / Tab | Do | Say (short) | Expect |
|---|---|---|---|---|
| 1 | Sanjai | Point at the Wi‑Fi icon (off). | "Everything you will see runs on this laptop. No cloud, no API key, no internet." | — |
| 2 | Tab 2 (officer) | Ask: **How many companies offer a CTC above 10 LPA?** | "Numbers come from the database, not from the AI's memory." Open *SQL the system ran*. | Answer **4**; SQL shown; Trust 100 % |
| 3 | Tab 2 | Ask: **What is the last date to register for the Apex Global Technologies drive?** | "Policy questions come from the circulars. Each sentence is checked against the source." Expand *Evidence check*. | **October 20, 2025, 17:00 IST**; green with the quoted circular line |
| 4 | Tab 2 | Click **Fact-Check a Claim**, paste: **Students with 3 active backlogs can sit for the Apex Global Technologies drive.** | "This is the hallucination problem. Whether the false line comes from an AI or a WhatsApp forward, we catch it and show the official sentence it breaks." | Red **Contradiction found**, quotes "…CGPA of 7.50 with no active backlogs." |
| 5 | Tab 1 (student) | Click the **mic**, say: **"Am I eligible for the Apex drive?"** | "Voice works offline too — speech is transcribed on this machine." | Text appears, question asked automatically; answer uses CGPA 8.2 + criteria; Trust high; *conclusion* lines in grey |
| 6 | Tab 1 | Ask: **What is Priya Sharma's CGPA?** | "Students only see their own record." | *Access Restricted* notice |
| 7 | Tab 1 | Ask: **What is the placement strategy in the internal memo?** | "Internal documents never reach students." | No memo content, no internal sources |
| 8 | Tab 3 (developer) | **Developer Dashboard → View As** → Student STU001; show the amber banner; click *Exit View-As*. Open **Audit Logs**. | "Developers can test any role safely; every action is audited." | Amber View-As banner; audit entries listed |
| 9 | Tab 2 | **Documents** → upload a new PDF/TXT as *public* → ask about it in Tab 1. | "New circulars are searchable in seconds — no retraining." | Answer cites the new file |
| 10 | Sanjai | Close on the numbers slide. | "100 % of injected false claims caught in our benchmark, fully offline." | — |

## If something goes wrong

| Problem | Do this, keep talking |
|---|---|
| Answer slow (> 20 s) | "First answer warms the model." Switch to step 4 (fact-check, instant) and come back. |
| Mic blocked | Click the lock icon in the address bar → Microphone → Allow → reload. Or type the question: "same pipeline, typed." |
| "No speech detected" | Move closer, speak right after the banner says *Listening*. |
| Ollama down | `docker restart amypo_ollama`; meanwhile show Fact-Check (needs no LLM) and the student registry answer (*What is my CGPA?* — instant, no LLM). |
| Anything else | Show the evaluation numbers and `docs/POLISH_PROGRESS.md` test results; restart with `docker compose restart backend`. |

## Questions judges often ask (short answers)

- **Why not ChatGPT?** Student data cannot leave campus (DPDP Act 2023); ours never leaves the laptop, costs nothing per question, and shows its evidence.
- **How do you stop the AI making things up?** Three layers: (1) numbers come from SQL, not the model; (2) the model only sees retrieved official text; (3) an independent NLI model checks every sentence and shows the source line.
- **What if the checker is wrong?** It shows its evidence, so a human can see why. On our 28-case benchmark: every injected falsehood caught, 1 false alarm (a "5:00 PM" vs "17:00" time format).
- **Can the AI run dangerous SQL?** No: only a single read-only `SELECT` is accepted, it runs on a temporary copy in `query_only` mode, and rows are capped.
- **Hardware?** One laptop with a 6 GB GPU runs everything; CPU-only works, slower.
- **New data?** Upload a file; it is parsed, chunked, embedded and searchable in seconds; spreadsheets become SQL tables automatically.
