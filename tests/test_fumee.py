"""Tests de fumée hors ligne : quota, découpage, réassemblage et audit d'un mini wiki."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RACINE)

import llm_submit  # noqa: E402
import llm_wiki_extract  # noqa: E402
import llm_wiki_merge  # noqa: E402

FICHE = """---
title: "Une fiche"
type: source
tags: [essai]
last_updated: 2026-01-01
---

# Une fiche

Le corps de cette fiche est écrit en français pour les besoins du test, avec une
phrase assez longue pour dépasser la taille minimale que le contrôle attend d'une
source. Elle renvoie vers une page qui n'existe pas : [[page-absente]].
"""


def morceau(i, texte):
    return {
        "source": {"path": "raw/a.md", "sha256": "0", "chunk": {"index": i, "total": 2}},
        "extraction": {"confidence": 0.9, "validation_warnings": []},
        "note": {
            "slug": "a",
            "title": "A",
            "tags": ["essai"],
            "summary": "Résumé.",
            "sections": [{"heading": "Corps", "markdown": texte}],
            "warnings": [],
        },
        "entities": [],
        "relations": [],
        "issues": [],
    }


class Fumee(unittest.TestCase):
    def test_un_quota_n_est_jamais_une_erreur_http(self):
        details = [
            {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "34s"},
            {"violations": [{"quotaId": "GenerateRequestsPerDayPerProject", "quotaValue": "20"}]},
        ]
        corps = json.dumps({"error": {"status": "RESOURCE_EXHAUSTED", "details": details}})
        r = llm_submit.interpret(429, {}, corps.encode())
        self.assertEqual(
            (r["status"], r["retry_after_s"], r["quota_scope"], r["quota_value"]),
            ("quota", 34.0, "daily", 20),
        )
        self.assertEqual(llm_submit.interpret(503, {}, b"")["status"], "http_error")

    def test_decoupage_couvre_tout_le_texte(self):
        texte = "".join("## Titre %d\n\n%s\n\n" % (i, "mot " * 200) for i in range(30))
        tranches = llm_wiki_extract.split_document(texte, 5000, 400)
        self.assertGreater(len(tranches), 1)
        self.assertEqual((tranches[0][0], tranches[-1][1]), (0, len(texte)))
        for (d1, f1), (d2, _) in zip(tranches, tranches[1:]):
            self.assertTrue(d1 < d2 <= f1, "trou ou recul entre deux tranches")

    def test_reassemblage_sans_paragraphe_en_double(self):
        r = llm_wiki_merge.reassemble(
            [morceau(0, "Début.\n\nCommun."), morceau(1, "Commun.\n\nFin.")]
        )
        corps = "\n\n".join(s["markdown"] for s in r["note"]["sections"])
        self.assertEqual([corps.count(p) for p in ("Début.", "Commun.", "Fin.")], [1, 1, 1])

    def test_audit_signale_un_lien_casse_sans_rien_modifier(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "wiki", "sources"))
            chemin = os.path.join(d, "wiki", "sources", "une-fiche.md")
            with open(chemin, "w", encoding="utf-8") as f:
                f.write(FICHE)
            lint = os.path.join(RACINE, "llm_wiki_lint.py")
            r = subprocess.run(
                [sys.executable, lint, "--json", "--wiki-dir", d],
                capture_output=True,
                encoding="utf-8",
            )
            self.assertIn(r.returncode, (0, 1), r.stderr)
            rapport = json.loads(r.stdout)
            self.assertEqual(rapport["pages"], 1)
            constats = {(c["rule"], c["observed"]) for c in rapport["findings"]}
            self.assertIn(("R3", "lien casse : [[page-absente]]"), constats)
            self.assertFalse({"R8", "R9", "R14"} & {regle for regle, _ in constats}, constats)
            with open(chemin, encoding="utf-8") as f:
                self.assertEqual(f.read(), FICHE)


if __name__ == "__main__":
    unittest.main()
