# Pitch Script — "PlaceSure: the campus assistant that never leaves campus and never guesses"

Audience: judges from **Amypo Technologies Pvt Ltd** (EdTech and software, Coimbatore).
Length: about 7 minutes plus live demo. Tone: business, plain words, confident.
Speakers: **Sanjai M S** (slides 1–4 and 9–12), **Reshekumar V** (slides 5–8 and the live demo).

> The product name "PlaceSure" is a working name for the pitch; change it if the team prefers another.

---

### Slide 1 — The hook (Sanjai, 30 s)
**On screen:** "200 questions a week. Same answers. Every week."
**Say:** "Ask any placement officer what eats their week. It is not interviews — it is answering the
same questions: Am I eligible? When is the deadline? How many backlogs are allowed? The answers are in
spreadsheets and circulars nobody reads. Students wait, and when they guess, they miss drives."

### Slide 2 — Why today's tools fail (Sanjai, 40 s)
**On screen:** three problems — Scattered data · Privacy rules · AI that makes things up.
**Say:** "Colleges have tried chatbots. They hit three walls. The data is scattered across Excel
sheets and PDFs. Student records cannot be sent to a cloud AI — the DPDP Act makes that a legal
risk. And general AI tools invent answers with total confidence. A wrong deadline or a wrong
eligibility rule costs a student a job."

### Slide 3 — What it costs (Sanjai, 30 s)
**On screen:** Officer hours lost · Students missing drives · Data-leak exposure.
**Say:** "So the cost is real: staff hours spent on repeat questions, students who miss a drive
because of a rumour, and a data-protection risk every time someone pastes records into a public chatbot."

### Slide 4 — Our answer in one line (Sanjai, 30 s)
**On screen:** "A private campus assistant that answers from your own records — and shows its proof."
**Say:** "PlaceSure runs entirely on the college's own computer. No internet, no cloud, no per-question
fees. It answers from the college's own data, and every answer comes with evidence."

### Slide 5 — How it works (Reshekumar, 45 s)
**On screen:** three boxes — **Ask** (type or speak) → **Find** (records + documents) → **Check** (every sentence verified).
**Say:** "You ask — by typing or by voice. It finds the answer: numbers come straight from the
records through a database query, rules come from the official circulars. Then, before you rely on
it, a second, independent checker reads every sentence and matches it to the source. Green means
proven, red means it contradicts the documents."

### Slide 6 — The trust layer (Reshekumar, 40 s)
**On screen:** screenshot of the evidence panel with one green and one red line.
**Say:** "This is our answer to hallucination. Every sentence gets a verdict and the exact line from
the official document that supports or contradicts it. If anything contradicts, the user sees a red
alert. And the same checker works on any text — paste a WhatsApp rumour and it tells you if it is false."

### Slide 7 — Live demo (Reshekumar, 3 min)
**On screen:** "Live — Wi‑Fi off."
Follow `docs/DEMO_SCRIPT.md`, steps 1–7. Keep it to four moments: SQL count → deadline with evidence →
rumour caught → student asks by voice.

### Slide 8 — One tool, three users (Reshekumar, 30 s)
**On screen:** Student · Placement officer · Administrator, each with two bullets.
**Say:** "Students get instant, personal answers but can only ever see their own record. Officers
get analytics, document upload and a ticket desk. Administrators get audit logs and safe testing
tools. Privacy is enforced on the server, not just hidden in the screen."

### Slide 9 — Why us vs. a generic chatbot (Sanjai, 40 s)
**On screen:** comparison table — Offline · Data stays on campus · Shows proof for every sentence ·
Correct numbers from real records · Cost per question · Voice without internet.
**Say:** "Generic chatbots need the internet, send your data away, cannot prove what they say, and
charge per use. We tick every box, and it runs on one laptop with a mid-range graphics card."

### Slide 10 — Why this fits Amypo (Sanjai, 45 s)
**On screen:** Partner colleges · Training programmes · On-premise deployment · Per-campus licence.
**Say:** "Amypo already works with colleges on training and placement readiness. PlaceSure can be
part of that offer: installed on-premise at each partner college with one command, branded for the
college, and sold as a yearly per-campus licence. Amypo's trainers can also load their own course
material so students get verified answers about training schedules and content."

### Slide 11 — Proof (Sanjai, 30 s)
**On screen:** 100 % of injected false claims caught (28-case test) · 20/20 numeric questions correct
via database vs 2/20 for a plain AI search · 20/20 policy questions · 0 internet requests.
**Say:** "We measured it. Every false statement we planted was caught. Numeric questions were
answered correctly every time through the database route, where a plain AI search got two out of
twenty. And the whole session makes zero internet requests."

### Slide 12 — Roadmap and the ask (Sanjai, 40 s)
**On screen:** Next 3 months: pilot at one partner college · Tamil and Hindi voice · mobile view ·
analytics for officers. Team: Sanjai M S (Team Lead) · Reshekumar V. The ask: shortlist + one pilot campus.
**Say:** "Next we want one pilot campus with real officers and real students, local-language voice,
and a mobile view. We are asking for a place in the shortlist and the chance to run that pilot with
Amypo. Thank you — we are happy to take questions."

---

## Answers to likely business questions

- **Price?** Per-campus yearly licence; no per-question cost because nothing runs in the cloud.
- **Hardware?** A laptop or desktop with a 6 GB graphics card runs everything; CPU-only works, slower.
- **Set-up time?** One `docker compose up`; upload the college's spreadsheets and circulars; ready the same day.
- **What if the AI is wrong?** The checker shows its evidence for every sentence, so a person can see at once what is proven and what is not.
- **Data security?** Data never leaves the machine; roles, row-level isolation and a full audit log are built in.
