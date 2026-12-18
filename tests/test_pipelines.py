import unittest
from decimal import Decimal

from retail.cars import CrossingCounter, crossing_event
from retail.forecast import evaluate, monthly_totals
from retail.ocr import find_amount
from retail.stores import locator_rows, map_pin, speedmart_page


class PipelineTests(unittest.TestCase):
    def test_crossing_counts_once_inside_segment(self):
        counter = CrossingCounter((0, 0), (100, 0), fps=30)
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

    def test_crossing_gap_is_measured_in_seconds(self):
        for fps in (24, 60):
            with self.subTest(fps=fps):
                counter = CrossingCounter((0, 0), (100, 0), fps=fps)
                counter.observe(1, (50, -10), 0)
                counter.observe(1, (50, 10), round(fps * 0.8))
                counter.observe(2, (50, -10), 0)
                counter.observe(2, (50, 10), round(fps * 1.2))
                self.assertEqual(set(counter.events), {1})

    def test_passenger_van_exclusion_is_reported(self):
        review = {"exclude": [{"start": 3.6, "end": 4.2, "reason": "passenger van"}]}
        self.assertFalse(crossing_event(18, 117, 30, review)["counted"])
        self.assertTrue(crossing_event(19, 159, 30, review)["counted"])

    def test_transfer_memo_cannot_authorize_deposit_amount(self):
        text = "TRANSFER FOR RENT DEPOSIT\nAMOUNT DATE\nRM1,000.00 16/02/21"
        with self.assertRaises(ValueError):
            find_amount(text)

    def test_deposit_ignores_unrelated_amount_due_field(self):
        text = "TRANSACTION RECORD: DEPOSIT\nAMOUNT DUE\nRM1,000.00"
        with self.assertRaises(ValueError):
            find_amount(text)

    def test_locator_preserves_branch_and_filters_invalid_pin(self):
        record = {"id": "5", "title": "Branch 5", "country": "Malaysia",
                  "street": "1 Jalan A", "city": "Klang", "lat": "3.1", "lng": "101.2"}
        seen, rows = locator_rows([record, {**record, "id": "6", "lat": "0"}], "7-Eleven")
        self.assertEqual(seen, 2)
        self.assertEqual(rows, [("7-Eleven", "Branch 5", 3.1, 101.2, "1 Jalan A, Klang")])

    def test_speedmart_accepts_coordinate_query_but_not_viewport(self):
        self.assertEqual(map_pin("https://maps.google.com/maps?q=N03.22%20E101.35"),
                         ("03.22", "101.35"))
        self.assertIsNone(map_pin("https://maps.google.com/maps?ll=3.22,101.35"))

    def test_speedmart_uses_marker_instead_of_map_viewport(self):
        html = """
        <div data-id="a09cddc">
          <div class="e-loop-item">
            <div class="elementor-widget-theme-post-title">1234 – Klang</div>
            <div class="elementor-widget-text-editor">1 Jalan A</div>
            <div class="elementor-widget-button">
              <a href="https://www.google.com/maps/place/x/@3.1,101.1,15z/data=!3d3.2!4d101.2">Map</a>
            </div>
          </div>
          <div class="e-load-more-anchor" data-page="1" data-max-page="2"></div>
        </div>
        """
        self.assertEqual(speedmart_page(html), (1, 2, {"1234"}, {
            "1234": ("99 Speedmart", "1234 – Klang", 3.2, 101.2, "1 Jalan A"),
        }))

    def test_forecast_holdout_is_future_relative_to_training(self):
        values = list(range(12)) * 3
        model, _, holdout, _, forecast = evaluate(values)
        self.assertEqual(model, "seasonal_naive")
        self.assertEqual(holdout[model]["mae"], 0)
        self.assertEqual(forecast, values[:3])
        data_with_holdout_spikes = values[:-3] + [1000, 2000, 3000]
        changed_model, _, _, changed_holdout, _ = evaluate(data_with_holdout_spikes)
        self.assertEqual(changed_model, model)
        self.assertEqual(changed_holdout, values[-3:])

    def test_monthly_totals_rejects_missing_month(self):
        rows = [{"date": f"2017-{month:02}-01", "sales": "2"}
                for month in (1, 2, 3, 4, 5, 6, 8)]
        with self.assertRaisesRegex(ValueError, "missing months"):
            monthly_totals(rows, "date", "sales", "%Y-%m-%d")

    def test_monthly_totals_rejects_partial_month(self):
        rows = [{"date": f"2017-{month:02}-02", "sales": "2"} for month in range(1, 8)]
        with self.assertRaisesRegex(ValueError, "Missing daily observations"):
            monthly_totals(rows, "date", "sales", "%Y-%m-%d")
