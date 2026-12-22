import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import start_restguard


class StartRestGuardTest(unittest.TestCase):
    def model_file(self, directory):
        path = Path(directory) / "models.json"
        path.write_text(json.dumps({"public_llm": {"model": "test-model"}}), encoding="utf-8")
        return path

    def test_config_file_must_exist_and_contain_public_model_section(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.json"
            with self.assertRaises(RuntimeError):
                start_restguard.check_config(missing)
            file = self.model_file(directory)
            self.assertEqual(file, start_restguard.check_config(file))
            file.write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "public_llm"):
                start_restguard.check_config(file)

    def test_one_command_starts_all_independent_services_in_order(self):
        self.assertIn(("assurance", 5009, "http://127.0.0.1:5009/health", "assurance_agent.py"),
                      start_restguard.SERVICES)
        self.assertTrue((start_restguard.AGENT_DIR / "assurance_agent.py").is_file())
        with tempfile.TemporaryDirectory() as directory:
            file = self.model_file(directory)
            subprocesses = [Mock() for _ in start_restguard.SERVICES]
            for process in subprocesses:
                process.poll.return_value = None
            with patch.object(start_restguard, "LOG_DIR", Path(directory) / "logs"), \
                 patch.object(start_restguard, "port_is_open", return_value=False), \
                 patch.object(start_restguard, "build_evaluate") as build, \
                 patch.object(start_restguard, "service_command",
                              side_effect=lambda script: (["run", script or "evaluate"], Path(directory))), \
                 patch.object(start_restguard, "wait_for_service") as wait, \
                 patch.object(start_restguard.subprocess, "Popen", side_effect=subprocesses) as popen, \
                 patch.object(start_restguard.time, "sleep", side_effect=KeyboardInterrupt), \
                 patch.object(start_restguard, "stop_services") as stop:
                status = start_restguard.main(["--model-config", str(file)])
            self.assertEqual(0, status)
            build.assert_called_once()
            self.assertEqual(len(start_restguard.SERVICES), popen.call_count)
            self.assertEqual(len(start_restguard.SERVICES), wait.call_count)
            self.assertEqual(
                [entry[0] for entry in start_restguard.SERVICES],
                [call.args[3] for call in wait.call_args_list],
            )
            for call in popen.call_args_list:
                self.assertEqual(str(file), call.kwargs["env"]["RESTGUARD_MODEL_CONFIG_FILE"])
            stop.assert_called_once_with(subprocesses)

    def test_occupied_port_fails_without_starting_any_process(self):
        with tempfile.TemporaryDirectory() as directory:
            file = self.model_file(directory)
            with patch.object(start_restguard, "port_is_open", side_effect=lambda port: port == 5005), \
                 patch.object(start_restguard, "build_evaluate") as build, \
                 patch.object(start_restguard.subprocess, "Popen") as popen:
                status = start_restguard.main(["--model-config", str(file)])
            self.assertEqual(1, status)
            build.assert_not_called()
            popen.assert_not_called()

    def test_exited_child_is_reported_before_health_checks(self):
        child = Mock()
        child.poll.return_value = 7
        child.returncode = 7
        with patch.object(start_restguard, "port_is_open") as port:
            with self.assertRaisesRegex(RuntimeError, "exited with code 7"):
                start_restguard.wait_for_service(child, 5006, "http://127.0.0.1:5006/health",
                                                  "analysis", timeout=1)
            port.assert_not_called()

    def test_shutdown_terminates_children_in_reverse_order(self):
        first, second = Mock(), Mock()
        first.poll.return_value = None
        second.poll.return_value = None
        calls = []
        first.terminate.side_effect = lambda: calls.append("first")
        second.terminate.side_effect = lambda: calls.append("second")
        start_restguard.stop_services([first, second])
        self.assertEqual(["second", "first"], calls)
        first.wait.assert_called_once()
        second.wait.assert_called_once()


if __name__ == "__main__":
    unittest.main()
