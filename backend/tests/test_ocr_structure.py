from __future__ import annotations

import hashlib
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.ocr import OCRResultsPath
from app.ocr_row_type import classify_row_type
from app.ocr_structure import save_structure_sidecar, structure_stored_ocr_page


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BANANA_RUN = "40d2e45b-c291-4dcd-8b8c-89929e0e5970"
BANANA_DOC = "57b0b872-10ce-4c1e-af92-e64cd6d61600"
COTTON_RUN = "cd38f7e1-39b6-4ef9-8a51-618ba569f4c3"
COTTON_DOC = "3014c9c7-773a-4b4b-a6c8-a806cb0de43f"
IRE_DOC = "3f59709f-8944-48bd-a8a6-345deb74f391"
BATCH_RUN = "a860b055-fde3-4bee-91e0-bc1f04032028"


def _ocr_hashes() -> dict[str, bytes]:
    return {
        str(path.relative_to(OCRResultsPath)): hashlib.sha256(path.read_bytes()).digest()
        for path in OCRResultsPath.rglob("*.json")
    }


class OCRStructureTests(unittest.TestCase):
    def test_row_type_classification_is_conservative(self) -> None:
        sale = classify_row_type(
            combined_text="원피스/핑크/F",
            fields={"quantity": {"value": 1, "status": "extracted"}},
        )
        returned = classify_row_type(
            combined_text="원피스/핑크/F",
            fields={"quantity": {"value": -1, "status": "extracted"}},
        )
        exchange = classify_row_type(
            combined_text="교환 원피스/블랙/F",
            fields={"quantity": {"value": 1, "status": "extracted"}},
        )
        missing = classify_row_type(
            combined_text="원피스/핑크",
            fields={"quantity": {"value": None, "status": "missing"}},
        )

        self.assertEqual(sale["row_type"], "sale")
        self.assertTrue(sale["review_required"])
        self.assertEqual(returned["row_type"], "return")
        self.assertEqual(exchange["row_type"], "exchange")
        self.assertEqual(missing["row_type"], "unknown")

    def test_structure_existing_ocr_pages_and_preserve_source(self) -> None:
        before = _ocr_hashes()
        banana = structure_stored_ocr_page(
            run_id=BANANA_RUN,
            document_id=BANANA_DOC,
            page_number=1,
            dpi=200,
            source="rendered",
            filename="블랙바나나.pdf",
        )
        cotton = structure_stored_ocr_page(
            run_id=COTTON_RUN,
            document_id=COTTON_DOC,
            page_number=1,
            dpi=200,
            source="rendered",
            filename="블랙코튼.pdf",
        )
        saved = save_structure_sidecar(banana)

        self.assertGreaterEqual(banana["product_row_candidate_count"], 1)
        self.assertEqual(banana["auto_confirmable_row_count"], 0)
        self.assertTrue(banana["supplier_review_required"])
        self.assertEqual(banana["supplier_status"], "uncertain")
        product_rows = [
            row for row in banana["rows"] if row["row_candidate_status"] == "candidate"
        ]
        self.assertTrue(product_rows)
        self.assertTrue(all(row["review_required"] for row in product_rows))
        self.assertTrue(all("row_type" in row for row in product_rows))

        self.assertGreaterEqual(cotton["product_row_candidate_count"], 1)
        self.assertGreaterEqual(cotton["return_row_count"], 1)
        self.assertIn("structure_id", saved)

        after = _ocr_hashes()
        self.assertEqual(after, before)

    def test_structure_api_with_new_supplier_pdf(self) -> None:
        client = TestClient(app)
        response = client.post(
            "/api/ocr/structure",
            json={
                "document_ids": [IRE_DOC, BANANA_DOC],
                "dpi": 200,
                "source": "rendered",
                "page_number": 1,
                "save": True,
            },
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertGreaterEqual(body["summary"]["structured"], 1)
        structured = [item for item in body["documents"] if item["status"] == "structured"]
        self.assertTrue(structured)
        self.assertTrue(all(item["supplier_status"] == "uncertain" for item in structured))
        self.assertTrue(all(item["auto_confirmable_row_count"] == 0 for item in structured))

        listed = client.get("/api/ocr/structures")
        self.assertEqual(listed.status_code, 200)
        self.assertGreaterEqual(listed.json()["count"], 1)

        # Ensure product-analysis still works for single-page flow.
        analysis = client.get(
            f"/api/ocr/runs/{BANANA_RUN}/documents/{BANANA_DOC}/pages/1/product-analysis"
            "?dpi=200&source=rendered"
        )
        self.assertEqual(analysis.status_code, 200)
        payload = analysis.json()
        self.assertIn("row_type", payload["rows"][0])
        self.assertIn("decision", payload["rows"][0])
        self.assertEqual(payload["supplier_status"], "uncertain")


if __name__ == "__main__":
    unittest.main()
