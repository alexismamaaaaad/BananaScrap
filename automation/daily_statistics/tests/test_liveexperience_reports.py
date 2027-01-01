import unittest

from automation.daily_statistics.liveexperience_reports import (
    parse_cancellation_rows,
    parse_dashboard_badges,
    parse_payment_totals,
)


class LiveExperienceReportTests(unittest.TestCase):
    def test_parses_payment_totals_from_matching_rows(self) -> None:
        html = """
        <table>
          <tr id="tr_encaisse"><td>Total payé</td><td>120,00 €</td></tr>
          <tr id="tr_encaisse"><td>Frais</td><td>5,00 €</td></tr>
          <tr id="tr_encaisse"><td>Club</td><td>115,00 €</td></tr>
          <tr><td>Ignored row</td></tr>
        </table>
        """

        self.assertEqual(
            parse_payment_totals(html),
            ["Total payé 120,00 €", "Frais 5,00 €", "Club 115,00 €"],
        )

    def test_parses_dashboard_badges(self) -> None:
        html = """
        <i class="fa fa-user"></i><span class="badge-warning">12</span>
        <i class="fa fa-calendar"></i><span class="badge-warning">34</span>
        """

        self.assertEqual(parse_dashboard_badges(html), ("12", "34"))

    def test_parses_cancellation_rows_only_from_striped_table_body(self) -> None:
        html = """
        <table class="table-striped"><tbody>
          <tr><td>1</td><td>Booking</td><td>2</td></tr>
        </tbody></table>
        <table><tbody><tr><td>Ignored</td></tr></tbody></table>
        """

        self.assertEqual(parse_cancellation_rows(html), [["1", "Booking", "2"]])


if __name__ == "__main__":
    unittest.main()
