from __future__ import annotations

import hashlib
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BANANA_RUN_ID = "40d2e45b-c291-4dcd-8b8c-89929e0e5970"
BANANA_DOCUMENT_ID = "57b0b872-10ce-4c1e-af92-e64cd6d61600"
COTTON_RUN_ID = "cd38f7e1-39b6-4ef9-8a51-618ba569f4c3"
COTTON_DOCUMENT_ID = "3014c9c7-773a-4b4b-a6c8-a806cb0de43f"


def _analysis_url(run_id: str, document_id: str) -> str:
    return (
        f"/api/ocr/runs/{run_id}/documents/{document_id}"
        "/pages/1/product-analysis?dpi=200&source=rendered"
    )


class OCRProductAnalysisAPITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)
        cls.protected_paths = [
            PROJECT_ROOT
            / "backend"
            / "storage"
            / "results"
            / "ocr"
            / BANANA_RUN_ID
            / "manifest.json",
            PROJECT_ROOT
            / "backend"
            / "storage"
            / "results"
            / "ocr"
            / BANANA_RUN_ID
            / BANANA_DOCUMENT_ID
            / "rendered"
            / "200"
            / "page-0001.json",
            PROJECT_ROOT
            / "backend"
            / "storage"
            / "results"
            / "ocr"
            / COTTON_RUN_ID
            / "manifest.json",
            PROJECT_ROOT
            / "backend"
            / "storage"
            / "results"
            / "ocr"
            / COTTON_RUN_ID
            / COTTON_DOCUMENT_ID
            / "rendered"
            / "200"
            / "page-0001.json",
        ]

    def test_black_banana_analysis_response(self) -> None:
        response = self.client.get(_analysis_url(BANANA_RUN_ID, BANANA_DOCUMENT_ID))

        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result["document_id"], BANANA_DOCUMENT_ID)
        self.assertEqual(result["filename"], "블랙바나나.pdf")
        self.assertEqual(result["supplier_display_name"], "블랙바나나")
        self.assertEqual(result["supplier_status"], "uncertain")
        self.assertTrue(result["supplier_review_required"])
        self.assertEqual(result["total_row_count"], 15)
        self.assertEqual(result["product_row_candidate_count"], 1)
        self.assertEqual(result["non_product_row_count"], 1)
        self.assertEqual(result["uncertain_row_count"], 13)
        self.assertEqual(result["auto_confirmable_row_count"], 0)
        self.assertGreaterEqual(result["review_required_row_count"], 1)
        self.assertEqual(result["blocked_row_count"], 1)

        row = next(
            item for item in result["rows"] if item["is_product_row_candidate"] is True
        )
        self.assertEqual(row["source_item_ids"], [18, 19, 20])
        self.assertEqual(row["fields"]["product_name"]["status"], "extracted")
        self.assertEqual(row["fields"]["color"]["status"], "extracted")
        self.assertEqual(row["fields"]["size"]["status"], "missing")
        self.assertEqual(row["fields"]["quantity"]["status"], "missing")
        self.assertEqual(
            row["fields"]["product_name"]["evidence"][0]["item_id"],
            18,
        )
        self.assertEqual(
            row["fields"]["product_name"]["evidence"][0]["bbox"],
            [21.0, 665.0, 236.0, 699.0],
        )
        self.assertEqual(row["decision"], "review_required")
        self.assertFalse(row["auto_confirmable"])
        self.assertTrue(row["review_required"])
        issue_fields = {issue["field"] for issue in row["required_field_issues"]}
        self.assertEqual(issue_fields, {"size", "quantity"})
        self.assertIn("supplier_not_confirmed", row["review_reasons"])

    def test_black_cotton_analysis_response(self) -> None:
        response = self.client.get(_analysis_url(COTTON_RUN_ID, COTTON_DOCUMENT_ID))

        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result["document_id"], COTTON_DOCUMENT_ID)
        self.assertEqual(result["filename"], "블랙코튼.pdf")
        self.assertEqual(result["total_row_count"], 35)
        self.assertEqual(result["product_row_candidate_count"], 6)
        self.assertEqual(result["non_product_row_count"], 5)
        self.assertEqual(result["uncertain_row_count"], 24)
        self.assertEqual(result["auto_confirmable_row_count"], 0)
        self.assertEqual(result["blocked_row_count"], 5)
        self.assertEqual(result["review_required_row_count"], 30)

        product_rows = [
            row for row in result["rows"] if row["is_product_row_candidate"] is True
        ]
        self.assertEqual(len(product_rows), 6)
        item_ids = {tuple(row["source_item_ids"]) for row in product_rows}
        self.assertEqual(
            item_ids,
            {
                (18, 19, 20),
                (21, 22, 23, 24),
                (57, 58, 59, 60, 61),
                (62, 63, 64, 65, 66, 67),
                (72, 73, 74, 75),
                (76, 77, 78, 79),
            },
        )
        for row in product_rows:
            with self.subTest(row_id=row["row_id"]):
                self.assertEqual(row["field_parse_status"], "parsed")
                self.assertEqual(row["decision"], "review_required")
                self.assertFalse(row["auto_confirmable"])
                self.assertTrue(row["review_required"])
                self.assertIn("supplier_not_confirmed", row["review_reasons"])
                self.assertTrue(row["source_coordinates"])
                self.assertTrue(
                    all(
                        item["bbox"] is not None
                        for item in row["source_coordinates"]
                    )
                )
                self.assertTrue(
                    all(
                        evidence["item_id"] in row["source_item_ids"]
                        for field in row["fields"].values()
                        for evidence in field["evidence"]
                    )
                )

    def test_non_product_and_uncertain_rows_are_returned_without_field_parsing(self) -> None:
        response = self.client.get(_analysis_url(BANANA_RUN_ID, BANANA_DOCUMENT_ID))
        self.assertEqual(response.status_code, 200)

        skipped_rows = [
            row
            for row in response.json()["rows"]
            if row["is_product_row_candidate"] is not True
        ]
        self.assertTrue(skipped_rows)
        for row in skipped_rows:
            with self.subTest(row_id=row["row_id"]):
                self.assertEqual(row["field_parse_status"], "skipped")
                self.assertIsNone(row["fields"])
                self.assertFalse(row["auto_confirmable"])
                self.assertIn(row["decision"], {"review_required", "blocked"})
                self.assertTrue(row["review_required"])
                self.assertTrue(row["review_reasons"])

    def test_missing_document_returns_not_found(self) -> None:
        response = self.client.get(
            _analysis_url(
                BANANA_RUN_ID,
                "00000000-0000-0000-0000-000000000000",
            )
        )

        self.assertEqual(response.status_code, 404)

    def test_existing_ocr_page_api_remains_unchanged(self) -> None:
        response = self.client.get(
            f"/api/ocr/runs/{BANANA_RUN_ID}/documents/{BANANA_DOCUMENT_ID}"
            "/pages/1?dpi=200&source=rendered"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["result"]["items"]), 42)

    def test_analysis_does_not_change_ocr_pages_or_manifests(self) -> None:
        before = {
            path: hashlib.sha256(path.read_bytes()).digest()
            for path in self.protected_paths
        }

        banana_response = self.client.get(
            _analysis_url(BANANA_RUN_ID, BANANA_DOCUMENT_ID)
        )
        cotton_response = self.client.get(
            _analysis_url(COTTON_RUN_ID, COTTON_DOCUMENT_ID)
        )

        self.assertEqual(banana_response.status_code, 200)
        self.assertEqual(cotton_response.status_code, 200)
        after = {
            path: hashlib.sha256(path.read_bytes()).digest()
            for path in self.protected_paths
        }
        self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()
