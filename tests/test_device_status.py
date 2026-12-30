from importlib.util import find_spec
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

if find_spec("celery"):
    from workbench import devices
else:
    devices = None


@unittest.skipIf(devices is None, "Workbench dependencies required")
class DeviceTests(unittest.TestCase):
    @patch.dict(os.environ, {"BOOKFORGE_GPU_INDEX": "1"})
    def test_device_details_are_bound_to_the_host_index(self):
        queues = [SimpleNamespace(name="bookforge.gpu")]
        state = SimpleNamespace(consumer=SimpleNamespace(task_consumer=SimpleNamespace(queues=queues)))
        with patch.object(devices.subprocess, "run") as run:
            run.return_value.stdout = "Tesla V100, 622, 16384, 15523, 22\n"
            result = devices.bookforge_devices(state)
            self.assertFalse(result["primary"])
            self.assertEqual(result["gpu"], {"index": 1, "name": "Tesla V100", "used_mib": 622,
                                              "free_mib": 15523, "total_mib": 16384, "utilization": 22})
            run.side_effect = OSError
            self.assertEqual(devices.bookforge_devices(state)["gpu"], {"index": 1})

    @patch.dict(os.environ, {"BOOKFORGE_ADVANCED_DEVICE": "gpu", "BOOKFORGE_SCAN_WORKERS": "2"})
    def test_missing_worker_is_not_reported_as_idle(self):
        self.enterContext(patch.object(devices, "_snapshot", None))
        self.enterContext(patch.object(devices, "_expires", 0))
        queue = Mock()
        queue.control.broadcast.return_value = [{"helper": {"primary": False, "gpu": {"index": 1}}}]
        first = devices.device_snapshot(queue)
        self.assertEqual(first, {"expected_gpus": 2, "primary": False, "gpus": [{"index": 1}]})
        self.assertEqual(devices.device_snapshot(queue), first)
        queue.control.broadcast.assert_called_once()
