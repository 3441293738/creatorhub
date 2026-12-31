import csv
import io
import unittest

from app.csv_export import write_data_row


class TrendCsvTest(unittest.TestCase):
    def test_untrusted_text_and_numeric_deltas(self):
        stream = io.StringIO()
        risky = ["=1+1", "  +1", "\t-1", "\ufeff@name", "\r\n=2"]
        normal = ["作品,标题", 'say "hi"', "", "normal", -12, -0.25, None]
        write_data_row(csv.writer(stream), risky + normal)
        row, = csv.reader(io.StringIO(stream.getvalue()))
        self.assertEqual(row[:len(risky)], ["'" + s for s in risky])
        self.assertEqual(row[len(risky):], normal[:4] + ["-12", "-0.25", ""])
