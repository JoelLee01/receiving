from __future__ import annotations

import io
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import Workbook

from app.main import app
from app.order_excel import (
    OrderIndexPath,
    OrderOriginalsPath,
    get_order_workbook,
    repair_received_qty_column_mapping,
    save_order_workbook,
)


def _sample_workbook_bytes() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "발주"
    sheet.append(["메모", "임시"])
    sheet.append(
        [
            "바코드번호",
            "공급처명",
            "사입상품명",
            "옵션내용",
            "발주수량",
            "미송",
            "교환",
            "입고수량",
            "옵션메모3",
        ]
    )
    sheet.append(
        ["111", "블랙코튼", "매니 니트 폴라 OPS", "베이지/F", 2, 1, None, None, ""]
    )
    sheet.append(
        ["222", "블랙바나나", "기모뉴끔OPS", "핑크", 1, None, None, None, "memo"]
    )
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _workbook_with_option_memo1_bytes() -> bytes:
    """Real Sellmate-style header: no 입고수량, unused 옵션메모1/2/3."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(
        [
            "바코드번호",
            "옵션관리등급",
            "공급처명",
            "사입상품명",
            "옵션내용",
            "발주수량",
            "미송",
            "교환",
            "옵션메모1",
            "옵션메모2",
            "옵션메모3",
        ]
    )
    sheet.append(["B-1", "일반등급", "테스트", "상품", "블랙", 3, 0, 0, None, None, None])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


class OrderExcelTests(unittest.TestCase):
    def test_option_memo1_maps_to_received_qty_when_no_입고수량(self) -> None:
        info = save_order_workbook("memo1-order.xlsx", _workbook_with_option_memo1_bytes())
        detail = get_order_workbook(info["order_id"])
        # 옵션메모1 is column index 8 (0-based)
        self.assertEqual(detail["columns"].get("received_qty"), 8)
        self.assertNotIn("option_memo1", detail["columns"])

    def test_stale_index_repairs_received_qty_from_option_memo1(self) -> None:
        """Indexes saved before the 옵션메모1 fallback still get a received_qty col."""
        info = save_order_workbook("memo1-stale.xlsx", _workbook_with_option_memo1_bytes())
        index_path = OrderIndexPath / f"{info['order_id']}.json"
        import json

        data = json.loads(index_path.read_text(encoding="utf-8"))
        data["columns"].pop("received_qty", None)
        index_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

        self.assertTrue(repair_received_qty_column_mapping(data))
        self.assertEqual(data["columns"].get("received_qty"), 8)

        detail = get_order_workbook(info["order_id"])
        self.assertEqual(detail["columns"].get("received_qty"), 8)

    def test_save_preserves_original_bytes_and_reads_rows(self) -> None:
        payload = _sample_workbook_bytes()
        info = save_order_workbook("today-order.xlsx", payload)
        stored = OrderOriginalsPath / f"{info['order_id']}__today-order.xlsx"

        self.assertTrue(stored.is_file())
        self.assertEqual(stored.read_bytes(), payload)
        self.assertEqual(info["row_count"], 2)
        self.assertEqual(info["header_row"], 2)

        detail = get_order_workbook(info["order_id"])
        self.assertEqual(detail["rows"][0]["barcode"], "111")
        self.assertEqual(detail["rows"][0]["supplier"], "블랙코튼")
        self.assertEqual(detail["rows"][0]["order_qty"], 2)
        self.assertEqual(detail["rows"][0]["missing_qty"], 1)
        self.assertIsNone(detail["rows"][0]["received_qty"])
        self.assertEqual(detail["rows"][1]["product_name"], "기모뉴끔OPS")

    def test_orders_api_upload_and_get(self) -> None:
        client = TestClient(app)
        payload = _sample_workbook_bytes()
        upload = client.post(
            "/api/orders",
            files=[("file", ("sample-order.xlsx", payload, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
        self.assertEqual(upload.status_code, 200)
        body = upload.json()
        self.assertEqual(body["row_count"], 2)

        listed = client.get("/api/orders")
        self.assertEqual(listed.status_code, 200)
        self.assertTrue(any(item["order_id"] == body["order_id"] for item in listed.json()))

        detail = client.get(f"/api/orders/{body['order_id']}")
        self.assertEqual(detail.status_code, 200)
        rows = detail.json()["rows"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["option"], "핑크")

        original = Path(OrderOriginalsPath / f"{body['order_id']}__sample-order.xlsx")
        self.assertEqual(original.read_bytes(), payload)


if __name__ == "__main__":
    unittest.main()
