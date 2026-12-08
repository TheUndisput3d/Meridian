"""The retrieval eval end to end on a test database, with the hash embedder (no model download)."""

from pathlib import Path

import pytest

from meridian.evals.rag.metrics import evaluate, index_corpus, load_questions, read_corpus
from meridian.knowledge.embeddings import HashEmbedder

pytestmark = pytest.mark.integration
DOCUMENTS = Path(__file__).resolve().parents[3] / "demo" / "documents"


def test_every_question_points_at_a_real_passage() -> None:
    corpus = {name.removesuffix(".md"): content.decode() for name, content in read_corpus(DOCUMENTS).items()}
    questions = load_questions()
    assert len(questions) >= 30
    for q in questions:
        assert q.needle in corpus[q.document], q


async def test_the_eval_indexes_the_corpus_and_scores_retrieval(clean_database) -> None:
    embedder = HashEmbedder()
    sources = await index_corpus(clean_database, embedder, read_corpus(DOCUMENTS))
    assert set(sources) == {
        "tenancy-agreement",
        "home-insurance-policy",
        "employment-contract",
        "gym-membership-terms",
    }

    result = await evaluate(clean_database, embedder, load_questions(), sources)
    assert result["questions"] == 30
    assert result["citation_validity"] == 1.0  # every retrieved chunk is a verbatim span of its document
    # Lexical-only retrieval finds most answers in the top 5; the real model is measured in docs/evals.md.
    assert result["recall@5"] >= 0.6
    assert result["recall@1"] <= result["recall@3"] <= result["recall@5"]
    assert 0 < result["mrr@5"] <= result["recall@5"]
