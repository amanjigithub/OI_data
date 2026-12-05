import unittest

from dashboard import compare_oi_snapshots


def snapshot(fetched_at, rows):
    return {"fetched_at": fetched_at, "rows": rows}


def option(expiry, strike, call_oi, put_oi):
    return {
        "expiry": expiry,
        "strike": strike,
        "CE_openInterest": call_oi,
        "PE_openInterest": put_oi,
    }


class CompareOISnapshotsTests(unittest.TestCase):
    def test_compares_selected_expiry_to_latest_snapshot_before_target(self):
        snapshots = [
            snapshot(
                "2026-11-30T10:02:00+05:30",
                [option("01-Dec-2026", 25000, 90, 205)],
            ),
            snapshot(
                "2026-11-30T10:04:00+05:30",
                [
                    option("01-Dec-2026", 25000, 100, 200),
                    option("08-Dec-2026", 25000, 9000, 9000),
                ],
            ),
            snapshot(
                "2026-11-30T10:08:00+05:30",
                [option("01-Dec-2026", 25000, 120, 195)],
            ),
            snapshot(
                "2026-11-30T10:10:00+05:30",
                [
                    option("01-Dec-2026", 25000, 135, 190),
                    option("01-Dec-2026", 25050, 10, 20),
                ],
            ),
        ]

        result = compare_oi_snapshots(snapshots, "01-Dec-2026", 5)

        self.assertTrue(result["available"])
        self.assertEqual(result["baseline_time"], "2026-11-30T10:04:00+05:30")
        self.assertEqual(result["actual_minutes"], 6)
        self.assertEqual(result["rows"], [
            {"strike": 25000, "call_change_oi": 35, "put_change_oi": -10},
            {"strike": 25050, "call_change_oi": 10, "put_change_oi": 20},
        ])

    def test_does_not_compare_against_a_snapshot_from_a_previous_day(self):
        snapshots = [
            snapshot(
                "2026-11-29T15:25:00+05:30",
                [option("01-Dec-2026", 25000, 100, 200)],
            ),
            snapshot(
                "2026-11-30T10:10:00+05:30",
                [option("01-Dec-2026", 25000, 135, 190)],
            ),
        ]

        result = compare_oi_snapshots(snapshots, "01-Dec-2026", 5)

        self.assertFalse(result["available"])
        self.assertEqual(result["rows"], [])

    def test_rejects_a_snapshot_too_far_from_the_requested_window(self):
        snapshots = [
            snapshot(
                "2026-11-30T10:00:00+05:30",
                [option("01-Dec-2026", 25000, 100, 200)],
            ),
            snapshot(
                "2026-11-30T10:10:00+05:30",
                [option("01-Dec-2026", 25000, 135, 190)],
            ),
        ]

        result = compare_oi_snapshots(snapshots, "01-Dec-2026", 5)

        self.assertFalse(result["available"])
        self.assertEqual(result["reason"], "snapshot_gap")
        self.assertEqual(result["actual_minutes"], 10)


if __name__ == "__main__":
    unittest.main()
