"""Regression coverage for OCI PostgreSQL representations observed in Ashburn."""

import json
import unittest

from evals.postgres.run_eval import _cli_keys, matches_db_version, matches_shape, terminal_scale_out


class LiveResponseTests(unittest.TestCase):
    def test_oci_reports_the_installed_minor_version(self):
        self.assertTrue(matches_db_version("16.15", "16"))
        self.assertTrue(matches_db_version("16.15", "16.15"))
        self.assertFalse(matches_db_version("16.15", "16.16"))
        self.assertFalse(matches_db_version("17.1", "16"))

    def test_oci_reports_the_base_shape_and_node_size(self):
        db = _cli_keys({
            "shape": "VM.Standard.E5.Flex",
            "instanceOcpuCount": 2,
            "instanceMemorySizeInGBs": 32,
        })
        self.assertTrue(matches_shape(db, "PostgreSQL.VM.Standard.E5.Flex"))
        self.assertTrue(matches_shape(db, "PostgreSQL.VM.Standard.E5.Flex.2.32GB"))
        self.assertFalse(matches_shape(db, "PostgreSQL.VM.Standard.E5.Flex.4.64GB"))

    def test_terminal_scale_out_is_selected_from_work_request_logs(self):
        started = {"phase": "INITIAL", "action": "SCALE_OUT"}
        succeeded = {"phase": "TERMINAL", "action": "SCALE_OUT", "outcome": "SUCCEEDED",
                     "previousCapacity": 1, "resolvedCapacity": 2, "resolvedInstanceCount": 3}
        logs = {"items": [{"message": "Autoscaling context: " + json.dumps(event)}
                          for event in [started, succeeded]]}
        self.assertEqual(terminal_scale_out(logs), succeeded)
        self.assertEqual(terminal_scale_out(logs["items"][:1]), {})
