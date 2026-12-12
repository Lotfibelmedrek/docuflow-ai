import unittest

from app.services.document_qa import (
    Source,
    compose_extractive_answer,
    find_relevant_passages,
    query_terms,
    split_passages,
)

CV_TEXT = (
    "CV INES MASKRI\n"
    "FORMATION ACADEMIQUE\n"
    "Etudes de medecine a la Faculte de medecine d'Oran depuis 2024, "
    "avec un fort engagement academique et scientifique.\n"
    "EXPERIENCES PRATIQUES\n"
    "Stage en milieu hospitalier au CHU d'Oran pendant un an, "
    "en pediatrie et aux urgences.\n"
    "COMPETENCES\n"
    "Communication, travail en equipe, premiers secours et "
    "outils numeriques au quotidien."
)

OTHER_TEXT = (
    "RECETTE DE CUISINE\n"
    "Mélanger la farine, les oeufs et le sucre puis enfourner "
    "pendant trente minutes a thermostat moyen."
)


class QueryTermsTests(unittest.TestCase):
    def test_stopwords_and_short_tokens_are_removed(self):
        terms = query_terms("Quelle est sa formation académique ?")

        self.assertIn("formation", terms)
        self.assertIn("academique", terms)
        self.assertNotIn("quelle", terms)
        self.assertNotIn("est", terms)
        self.assertNotIn("sa", terms)

    def test_accents_are_normalized(self):
        self.assertEqual(query_terms("Éducation"), ["education"])


class PassageSplittingTests(unittest.TestCase):
    def test_short_lines_are_merged_into_passages(self):
        passages = split_passages(CV_TEXT)

        self.assertTrue(all(len(p) >= 25 for p in passages))
        self.assertTrue(
            any("FORMATION" in p for p in passages),
        )


class FindPassagesTests(unittest.TestCase):
    def test_relevant_document_ranks_first(self):
        sources = find_relevant_passages(
            [
                ("doc-other", "recette.pdf", OTHER_TEXT),
                ("doc-cv", "cv.pdf", CV_TEXT),
            ],
            "Quelle formation académique ?",
        )

        self.assertTrue(sources)
        self.assertEqual(sources[0].document_id, "doc-cv")
        self.assertGreater(sources[0].score, 0)

    def test_unaccented_query_matches_accented_text(self):
        sources = find_relevant_passages(
            [("doc-recette", "recette.pdf", OTHER_TEXT)],
            "recette farine sucre enfourner",
        )

        self.assertTrue(sources)
        self.assertEqual(sources[0].document_id, "doc-recette")

    def test_no_match_returns_empty(self):
        sources = find_relevant_passages(
            [("doc-cv", "cv.pdf", CV_TEXT)],
            "zyxwvut inexistant",
        )

        self.assertEqual(sources, [])

    def test_singular_query_matches_plural_text(self):
        sources = find_relevant_passages(
            [("doc-cv", "cv.pdf", CV_TEXT)],
            "experience professionnelle en hopital",
        )

        self.assertTrue(sources)
        self.assertEqual(sources[0].document_id, "doc-cv")

    def test_per_document_cap(self):
        text = " ".join(
            f"Passage numero {i} mentionne la formation academique "
            f"detaillee avec des informations numero {i}."
            for i in range(5)
        )

        sources = find_relevant_passages(
            [("doc-a", "a.pdf", text)],
            "formation academique",
        )

        self.assertLessEqual(len(sources), 2)


class ComposeAnswerTests(unittest.TestCase):
    def test_empty_sources_produce_guidance_message(self):
        answer = compose_extractive_answer([])

        self.assertIn("No relevant passages", answer)

    def test_answer_joins_top_excerpts(self):
        sources = [
            Source("d1", "a.pdf", "Premier passage pertinent.", 1.0),
            Source("d2", "b.pdf", "Deuxieme passage pertinent.", 0.5),
        ]

        answer = compose_extractive_answer(sources)

        self.assertIn("Premier passage pertinent.", answer)
        self.assertIn("Deuxieme passage pertinent.", answer)


if __name__ == "__main__":
    unittest.main()
