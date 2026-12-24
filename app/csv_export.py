"""CSV export helpers."""

import re

_FORMULA = re.compile(r"^[\s\ufeff]*[=+@-]")

def write_data_row(writer, values):
    """Escape spreadsheet formulas in text without converting numeric deltas."""
    writer.writerow(
        "'" + value
        if isinstance(value, str) and _FORMULA.match(value)
        else value
        for value in values
    )
