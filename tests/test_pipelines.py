import unittest
from decimal import Decimal

from retail.cars import CrossingCounter
from retail.forecast import evaluate, monthly_totals
from retail.ocr import find_amount
from retail.stores import normalize


class PipelineTests(unittest.TestCase):
    def test_crossing_counts_once_inside_segment(self):
        counter = CrossingCounter((0, 0), (100, 0))
        for frame, (track, point) in enumerate([
            (1, (50, -15)), (1, (50, 1)), (1, (50, 20)),
            (1, (50, -15)), (2, (130, -15)), (2, (130, 15)),
        ]):
            counter.observe(track, point, frame)
        self.assertEqual(counter.events, {1: 2})

    def test_deposit_amount_table(self):
        receipt = "TRANSACTION RECORD: DEPOSIT\nAMOUNT DATE TIME\nRM60.00 04/05/18 06:27PM"
        self.assertEqual(find_amount(receipt), Decimal("60.00"))

    def test_transfer_and_ambiguous_deposit_raise(self):
        for text in ("TRANSFER\nAMOUNT\nRM1000.00", "Deposit RM12.00\nDeposit RM24.00"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                find_amount(text)

    def test_store_center_and_missing_address(self):
        records = [{"type": "way", "id": 1, "center": {"lat": 3.2, "lon": 101.1},
                    "tags": {"brand": "CU", "name": "CU Example"}}]
        self.assertEqual(list(normalize(records)), [("CU", "CU Example", 3.2, 101.1, "")])

    def test_forecast_holdout_is_future_relative_to_training(self):
        values = list(range(12)) * 3
        model, _, holdout, forecast = evaluate(values)
        self.assertEqual(model, "seasonal_naive")
        self.assertEqual(holdout["mae"], 0)
        self.assertEqual(forecast, values[:3])

    def test_monthly_totals_rejects_missing_month(self):
        rows = [{"date": f"2017-{month:02}-01", "sales": "2"}
                for month in (1, 2, 3, 4, 5, 6, 8)]
        with self.assertRaisesRegex(ValueError, "missing months"):
            monthly_totals(rows, "date", "sales", "%Y-%m-%d")
