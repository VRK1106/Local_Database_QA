"""Phase 4: server-side grounding in pipeline.answer: unsupported sentences are dropped, the
confidence formula, abstaining, the SQL value check, and the document fallback for unsure SQL."""

import pytest

from src import pipeline
from src.ollama_client import NOT_FOUND
from src.pipeline import Plan, ground
from src.scopes import PlacementScope


def nli(statuses):
    """A fake verify_claims that labels the answer's sentences in order."""
    def verify(text, evidence):
        from src.trust_layer import split_claims
        sentences = split_claims(text)
        claims = [{"text": s, "status": st, "evidence_index": 0, "evidence_text": evidence[0], "confidence": 0.9}
                  for s, st in zip(sentences, statuses)]
        counts = {}
        for c in claims:
            counts[c["status"]] = counts.get(c["status"], 0) + 1
        return {"score": 0, "claims": claims, "counts": counts}
    return verify


def rag_plan(relevance=0.8, certainty=0.9):
    return Plan(route="rag", context_texts=["Mock interviews run every Saturday."], prompt="p",
                top_relevance=relevance, route_confidence=certainty, question="When are mock interviews?")


def test_unsupported_sentence_is_dropped_and_confidence_follows_formula(monkeypatch):
    monkeypatch.setattr(pipeline, "verify_claims", nli(["entailment", "neutral"]))
    g = ground(rag_plan(), "Mock interviews run every Saturday [1]. They are held on the moon [1].")
    assert g.text == "Mock interviews run every Saturday [1]." and g.dropped == 1 and not g.abstained
    assert g.confidence == round(0.5 * 0.5 + 0.3 * 0.8 + 0.2 * 0.9, 3)


def test_contradicted_answer_abstains(monkeypatch):
    monkeypatch.setattr(pipeline, "verify_claims", nli(["contradiction"]))
    g = ground(rag_plan(), "Mock interviews run every Monday [1].")
    assert g.abstained and g.text == NOT_FOUND and g.confidence < pipeline.ABSTAIN_BELOW


def test_irrelevant_evidence_abstains_even_if_supported(monkeypatch):
    monkeypatch.setattr(pipeline, "verify_claims", nli(["entailment"]))
    g = ground(rag_plan(relevance=pipeline.RELEVANCE_FLOOR - 0.1), "Mock interviews run every Saturday.")
    assert g.abstained


def test_model_saying_it_does_not_know_is_an_abstention(monkeypatch):
    monkeypatch.setattr(pipeline, "verify_claims", lambda t, e: {"score": None, "reason": "abstain",
                                                                 "claims": [], "counts": {"abstain": 1}})
    assert ground(rag_plan(), NOT_FOUND).abstained


def sql_plan(rows, columns=("cnt",)):
    return Plan(route="sql", prompt="p", route_confidence=0.9, question="How many students have CGPA above 8.5?",
                citations=[{"kind": "sql", "text": "evidence", "rows": rows, "columns": list(columns), "tables": ["t"]}],
                context_texts=["evidence"])


def test_sql_answer_checked_against_row_values():
    g = ground(sql_plan([[11]]), "There are 11 students with a CGPA above 8.5.")
    assert not g.abstained and g.confidence == round(0.5 + 0.3 + 0.2 * 0.9, 3)


def test_sql_answer_with_a_number_not_in_the_rows_abstains():
    assert ground(sql_plan([[11]]), "There are 12 students with a CGPA above 8.5.").abstained


def test_sql_count_of_listed_rows_is_supported():
    rows = [["STU003"], ["STU009"], ["STU012"]]
    assert not ground(sql_plan(rows, ("student_id",)), "Three students: STU003, STU009 and STU012 (3 in all).").abstained


def test_unsure_sql_answer_is_compared_with_documents(monkeypatch):
    monkeypatch.setattr(pipeline, "list_ollama_models", lambda: ["m"])
    monkeypatch.setattr(pipeline, "route", lambda q: ("sql", 0.45))
    monkeypatch.setattr(pipeline, "execute_universal_structured_query", lambda **kw: (
        "sql prompt", "SELECT 2", [(2,)], [{"kind": "sql", "text": "The answer is 2.", "rows": [[2]],
                                            "columns": ["n"], "tables": ["mock"], "key_columns": []}]))
    monkeypatch.setattr(pipeline, "hybrid_search", lambda q, **kw: [
        {"text": "Students with more than 2 active backlogs are not eligible for any drive.",
         "source": "handbook.txt", "page": 1, "chunk_index": 0, "score": 0.9, "record_id": None}])
    answers = {"sql prompt": "The answer is 7."}  # not supported by the rows -> SQL abstains
    monkeypatch.setattr(pipeline, "generate_ollama_answer",
                        lambda prompt, model, strict=False: answers.get(prompt, "More than 2 active backlogs [1]."))
    monkeypatch.setattr(pipeline, "verify_claims", nli(["entailment"]))
    result = pipeline.answer("How many active backlogs make a student ineligible?", scope=PlacementScope())
    assert result["route"] == "rag" and result["answer"] == "More than 2 active backlogs [1]."
    assert result["sources"][0]["record_id"].startswith("handbook.txt#")


@pytest.mark.parametrize("claim", ["The status of STU020 is Not Placed [1]."])
def test_source_markers_do_not_turn_a_fact_into_a_comparison(claim):
    from src.trust_layer import _clean, _is_cross_source_comparison
    evidence = ["mock_placement STU020: placement status Not Placed", "attendance STU020|AMY303: 1 more"]
    assert not _is_cross_source_comparison(_clean(claim), evidence)


def test_dropping_a_sentence_keeps_the_answer_a_list(monkeypatch):
    monkeypatch.setattr(pipeline, "verify_claims", nli(["entailment", "entailment", "neutral", "entailment"]))
    text = ("Mock interviews:\n- They run every Saturday [1].\n- They are held on the moon [1].\n"
            "- They last an hour [1].")
    g = ground(rag_plan(), text)
    assert g.text == "Mock interviews:\n- They run every Saturday [1].\n- They last an hour [1]."


def test_rag_prompt_asks_for_short_bullets():
    from src.ollama_client import build_rag_prompt
    prompt = build_rag_prompt("When are mock interviews?", [{"text": "Mock interviews run every Saturday.",
                                                             "source": "faq.md", "page": 1}])
    assert "bullet" in prompt
