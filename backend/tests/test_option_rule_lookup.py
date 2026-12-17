"""Option rules match by style code within the same supplier."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import option_match_memory as omm


class OptionRuleLookupTests(unittest.TestCase):
    def test_style_code_soft_lookup_same_supplier(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rules_path = Path(tmp) / "option-rules.json"
            payload = {
                "version": 1,
                "rules": [
                    {
                        "id": "1",
                        "key": "이레::le2326::color::다크베이지",
                        "supplier": "이레",
                        "product_name": "LE2326",
                        "kind": "color",
                        "janggi_value": "다크베이지",
                        "order_value": "딥베이지",
                        "use_count": 1,
                    }
                ],
            }
            rules_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            with patch.object(omm, "RulesPath", rules_path), patch.object(
                omm, "_save_memory_store", lambda _store: None
            ), patch.object(omm, "load_memory_store", lambda: {"entries": [], "option_rules": []}):
                hit = omm.lookup_option_rule(
                    supplier="이레",
                    product_name="루즈핏라운드넥원피스(LE-2326)",
                    kind="color",
                    janggi_value="다크베이지",
                )
                self.assertIsNotNone(hit)
                self.assertEqual(hit.get("order_value"), "딥베이지")

                miss = omm.lookup_option_rule(
                    supplier="아미",
                    product_name="루즈핏라운드넥원피스(LE-2326)",
                    kind="color",
                    janggi_value="다크베이지",
                )
                self.assertIsNone(miss)


if __name__ == "__main__":
    unittest.main()
