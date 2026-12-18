from datetime import date, timedelta
import unittest

from assistencia.periodos import period_bounds


class PeriodTests(unittest.TestCase):
    def test_previous_month_uses_two_whole_months_across_years(self):
        self.assertEqual(period_bounds("Mês anterior", date(2026, 1, 2)), (
            (date(2025, 12, 1), date(2025, 12, 31)),
            (date(2025, 11, 1), date(2025, 11, 30)),
        ))

    def test_month_to_date_caps_comparison_at_february_end(self):
        for year, last_day in ((2024, 29), (2025, 28)):
            with self.subTest(year=year):
                self.assertEqual(period_bounds("Este mês", date(year, 3, 31)), (
                    (date(year, 3, 1), date(year, 3, 31)),
                    (date(year, 2, 1), date(year, 2, last_day)),
                ))

    def test_closed_fortnights_include_the_whole_second_half(self):
        self.assertEqual(period_bounds("Quinzena anterior", date(2024, 3, 15)), (
            (date(2024, 2, 16), date(2024, 2, 29)),
            (date(2024, 2, 1), date(2024, 2, 15)),
        ))
        self.assertEqual(period_bounds("Quinzena anterior", date(2026, 1, 16)), (
            (date(2026, 1, 1), date(2026, 1, 15)),
            (date(2025, 12, 16), date(2025, 12, 31)),
        ))

    def test_partial_fortnight_counts_equal_days_when_possible(self):
        self.assertEqual(period_bounds("Esta quinzena", date(2026, 1, 5)), (
            (date(2026, 1, 1), date(2026, 1, 5)),
            (date(2025, 12, 16), date(2025, 12, 20)),
        ))
        self.assertEqual(period_bounds("Esta quinzena", date(2026, 3, 15))[1],
                         (date(2026, 2, 16), date(2026, 2, 28)))
        self.assertEqual(period_bounds("Esta quinzena", date(2026, 3, 16)), (
            (date(2026, 3, 16), date(2026, 3, 16)),
            (date(2026, 3, 1), date(2026, 3, 1)),
        ))

    def test_year_to_date_preserves_calendar_dates(self):
        self.assertEqual(period_bounds("Este ano", date(2024, 2, 29))[1],
                         (date(2023, 1, 1), date(2023, 2, 28)))
        self.assertEqual(period_bounds("Este ano", date(2025, 3, 1))[1],
                         (date(2024, 1, 1), date(2024, 3, 1)))

    def test_rolling_windows_are_adjacent_and_inclusive(self):
        today = date(2026, 1, 5)
        for days in (15, 30):
            with self.subTest(days=days):
                current, previous = period_bounds(f"Últimos {days} dias", today)
                self.assertEqual(current[1], today)
                self.assertEqual(previous[1] + timedelta(days=1), current[0])
                for start, end in (previous, current):
                    self.assertEqual((end - start).days + 1, days)

    def test_custom_interval_and_all_dates(self):
        today = date(2026, 1, 12)
        interval = (date(2026, 1, 2), date(2026, 1, 4))
        self.assertEqual(period_bounds("Personalizado", today, interval),
                         (interval, (date(2025, 12, 30), date(2026, 1, 1))))
        self.assertEqual(period_bounds("Todo o período", today), (None, None))
        with self.assertRaises(ValueError):
            period_bounds("Personalizado", today, (today,))


if __name__ == "__main__":
    unittest.main()
