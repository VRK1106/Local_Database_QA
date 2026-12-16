"""Unit tests for the NLI trust layer (needs the local cross-encoder model, ~180 MB, cached once)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.trust_layer import split_claims, verify_claims  # noqa: E402

CHUNKS = [
    "The campus library is open from 8 AM to 10 PM on weekdays.",
    "Hostel fees must be paid before the start of each semester.",
    "Students need a minimum CGPA of 7.5 to register for the Infosys placement drive. "
    "Candidates with active backlogs are not eligible.",
]


class TrustLayerTests(unittest.TestCase):
    def status_of(self, answer, chunks=CHUNKS):
        res = verify_claims(answer, chunks)
        return res, [c["status"] for c in res["claims"] if c["status"] != "skipped"]

    def test_supported_claim_found_in_third_chunk(self):
        res, statuses = self.status_of("Students need a CGPA of at least 7.5 to register for the Infosys drive.")
        self.assertEqual(statuses, ["entailment"])
        self.assertEqual(res["claims"][0]["evidence_index"], 2)
        self.assertGreaterEqual(res["score"], 85)

    def test_contradiction_is_flagged(self):
        res, statuses = self.status_of("Students with active backlogs are eligible for the Infosys placement drive.")
        self.assertEqual(statuses, ["contradiction"])
        self.assertEqual(res["score"], 0)

    def test_unrelated_claim_is_unverified(self):
        _, statuses = self.status_of("The Infosys interview has four coding rounds conducted online.")
        self.assertEqual(statuses, ["neutral"])

    def test_headings_are_skipped(self):
        res = verify_claims("### Eligibility:\n- Students need a minimum CGPA of 7.5 to register for the Infosys placement drive.", CHUNKS)
        self.assertEqual([c["status"] for c in res["claims"]], ["skipped", "entailment"])
        self.assertEqual(res["score"], 100)

    def test_no_evidence_gives_no_score(self):
        self.assertIsNone(verify_claims("Anything at all here.", [])["score"])

    def test_sql_rows_as_evidence(self):
        from src.structured_query import rows_to_evidence
        evidence = [rows_to_evidence("How many students are placed?", ["COUNT(*)"], [(42,)])]
        res, statuses = self.status_of("There are 42 students placed.", evidence)
        self.assertEqual(statuses, ["entailment"])
        res, statuses = self.status_of("There are 17 students placed.", evidence)
        self.assertEqual(statuses, ["contradiction"])

    def test_sql_zero_and_question_numbers(self):
        from src.structured_query import rows_to_evidence
        zero = [rows_to_evidence("How many students are placed in Infosys?", ["COUNT(*)"], [(0,)])]
        self.assertEqual(self.status_of("Based on the data provided, no students are placed with Infosys.", zero)[1], ["entailment"])
        self.assertEqual(self.status_of("Three students are placed in Infosys, which is 3 in total.", zero)[1], ["contradiction"])
        above8 = [rows_to_evidence("How many students have CGPA above 8?", ["COUNT(*)"], [(20,)])]
        self.assertEqual(self.status_of("20 students have a CGPA above 8.", above8)[1], ["entailment"])
        self.assertEqual(self.status_of("35 students have a CGPA above 8.", above8)[1], ["contradiction"])
        self.assertEqual(self.status_of("No student has a CGPA above 8.", above8)[1], ["contradiction"])

    def test_abstain_and_conclusion_are_not_scored(self):
        res = verify_claims(
            "Students need a minimum CGPA of 7.5 to register for the Infosys placement drive.\n"
            "The bond period is not specified in the documents.\n"
            "Therefore, you are eligible for the Infosys drive.", CHUNKS)
        self.assertEqual([c["status"] for c in res["claims"]], ["entailment", "abstain", "conclusion"])
        self.assertEqual(res["score"], 100)

    def test_answer_that_only_abstains_has_no_score(self):
        res = verify_claims("The documents do not provide explicit details about the bond period. "
                            "Therefore, I cannot provide specific details.", CHUNKS)
        self.assertIsNone(res["score"])
        self.assertEqual(res.get("reason"), "abstain")

    def test_abbreviation_split_is_merged(self):
        self.assertEqual(split_claims("Target Degree: B.Tech / B.E. / M.Tech (Eligible)"),
                         ["Target Degree: B.Tech / B.E. / M.Tech (Eligible)"])

    def test_split_claims_handles_bullets(self):
        self.assertEqual(split_claims("- One fact here.\n- Two facts here. Three facts here."),
                         ["- One fact here.", "- Two facts here.", "Three facts here."])


if __name__ == "__main__":
    unittest.main()


# The eligibility answer RK saw for STU001: record facts were "not found" or "contradicted".
RECORD = ("Verified student record for STU001: student_id: STU001; name: Aarav Patel; specialization: "
          "Computer Science; cgpa: 8.2; backlogs: 0; internships: 1; placement_status: Not Placed")
HANDBOOK = ("[TRAINING & PLACEMENT CELL - STUDENT PLACEMENT POLICY HANDBOOK 2025-2026]\n"
            "Students with more active backlogs than a company allows are not eligible for its drive. "
            "Cleared backlogs do not count against the backlog limit.")


class RecordFactTests(unittest.TestCase):
    def statuses(self, answer):
        res = verify_claims(answer, [RECORD, HANDBOOK])
        return [c["status"] for c in res["claims"] if c["status"] != "skipped"]

    def test_record_value_is_verified(self):
        self.assertEqual(self.statuses("Your CGPA is 8.2."), ["entailment"])
        self.assertEqual(self.statuses("You have 1 internship."), ["entailment"])

    def test_wrong_record_value_is_contradicted(self):
        self.assertEqual(self.statuses("Your CGPA is 9.1."), ["contradiction"])

    def test_zero_backlogs_is_not_contradicted_by_a_policy_without_numbers(self):
        self.assertEqual(self.statuses("You have 0 backlogs, which is within the limit."), ["entailment"])

    def test_numeric_claim_needs_a_numeric_premise_to_be_contradicted(self):
        res = verify_claims("You have 0 backlogs.", [HANDBOOK])
        self.assertNotEqual(res["claims"][0]["status"], "contradiction")
