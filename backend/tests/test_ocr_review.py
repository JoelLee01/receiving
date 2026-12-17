from __future__ import annotations

import hashlib
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.ocr import OCRResultsPath
from app.ocr_review import load_review, merge_review_view


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BANANA_DOC = "57b0b872-10ce-4c1e-af92-e64cd6d61600"
IRE_DOC = "3f59709f-8944-48bd-a8a6-345deb74f391"


def _ocr_hashes() -> dict[str, bytes]:
    return {
        str(path.relative_to(OCRResultsPath)): hashlib.sha256(path.read_bytes()).digest()
        for path in OCRResultsPath.rglob("*.json")
    }


class OCRReviewTests(unittest.TestCase):
    def test_supplier_and_row_review_persist_without_touching_ocr(self) -> None:
        before = _ocr_hashes()
        client = TestClient(app)

        supplier = client.put(
            f"/api/ocr/reviews/{BANANA_DOC}/supplier",
            json={
                "supplier_name": "Black Banana",
                "dpi": 200,
                "source": "rendered",
                "page_number": 1,
            },
        )
        self.assertEqual(supplier.status_code, 200)
        self.assertEqual(supplier.json()["supplier_status"], "confirmed")
        self.assertEqual(supplier.json()["supplier_display_name"], "Black Banana")

        view = client.get(
            f"/api/ocr/reviews/{BANANA_DOC}?dpi=200&source=rendered&page_number=1"
        )
        self.assertEqual(view.status_code, 200)
        product_rows = [
            row
            for row in view.json()["rows"]
            if row["row_candidate_status"] == "candidate"
        ]
        self.assertTrue(product_rows)
        row_id = product_rows[0]["row_id"]

        saved = client.put(
            f"/api/ocr/reviews/{BANANA_DOC}/rows/{row_id}",
            json={
                "fields": {
                    "product_name": "기모뉴끔OPS",
                    "color": "핑크",
                    "size": "F",
                    "quantity": 1,
                },
                "row_type": "sale",
                "confirm": True,
                "dpi": 200,
                "source": "rendered",
                "page_number": 1,
            },
        )
        self.assertEqual(saved.status_code, 200)
        confirmed_row = next(
            row for row in saved.json()["rows"] if row["row_id"] == row_id
        )
        self.assertTrue(confirmed_row["confirmed"])
        self.assertEqual(confirmed_row["fields"]["quantity"]["value"], 1)
        self.assertEqual(confirmed_row["row_type"], "sale")

        reloaded = client.get(
            f"/api/ocr/reviews/{BANANA_DOC}?dpi=200&source=rendered&page_number=1"
        )
        self.assertEqual(reloaded.status_code, 200)
        again = next(
            row for row in reloaded.json()["rows"] if row["row_id"] == row_id
        )
        self.assertTrue(again["confirmed"])
        self.assertEqual(again["fields"]["product_name"]["value"], "기모뉴끔OPS")
        self.assertEqual(reloaded.json()["supplier_display_name"], "Black Banana")

        stored = load_review(BANANA_DOC)
        self.assertIsNotNone(stored)
        assert stored is not None
        self.assertEqual(stored["supplier"]["status"], "confirmed")
        self.assertEqual(stored["rows"][row_id]["user_status"], "confirmed")

        after = _ocr_hashes()
        self.assertEqual(after, before)

    def test_batch_supplier_confirm_and_new_pdf_review(self) -> None:
        client = TestClient(app)
        batch = client.post(
            "/api/ocr/reviews/supplier-batch-confirm",
            json={
                "document_ids": [IRE_DOC, BANANA_DOC],
                "supplier_name": "테스트거래처",
                "dpi": 200,
                "source": "rendered",
            },
        )
        self.assertEqual(batch.status_code, 200)
        self.assertEqual(batch.json()["count"], 2)

        ire = merge_review_view(
            document_id=IRE_DOC,
            filename="이레.pdf",
            dpi=200,
            source="rendered",
        )
        self.assertEqual(ire["supplier_status"], "confirmed")
        self.assertEqual(ire["supplier_display_name"], "테스트거래처")
        self.assertGreaterEqual(ire["product_row_candidate_count"], 1)


if __name__ == "__main__":
    unittest.main()
