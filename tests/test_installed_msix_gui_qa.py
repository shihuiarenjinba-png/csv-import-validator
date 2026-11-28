from __future__ import annotations

import ast
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class InstalledMsixGuiQaContractTests(unittest.TestCase):
    def test_driver_is_syntactically_valid_and_requires_candidate_sha(self):
        source = (ROOT / "scripts" / "installed_msix_gui_qa.py").read_text(encoding="utf-8")
        ast.parse(source)
        for required in (
            "--package-sha256", "candidate_package_sha256", "csv_compare_anomaly_detection",
            "xlsx_compare_anomaly_detection", "default_output_and_reopened_files",
            "language_switch", "normal_exit", "aumid_relaunch", "screenshots", "screen-relative", "duplicate_header_dialog", "DCA_INSTALLED_WINDOW_MAP", "click_file_entry", "install_bilingual_ui",
            "INSTALLED_PACKAGE_FUNCTIONAL_QA_PASS",
        ):
            self.assertIn(required, source)

    def test_driver_uses_source_bound_tk_interactions_and_no_store_write(self):
        source = (ROOT / "scripts" / "installed_msix_gui_qa.py").read_text(encoding="utf-8")
        self.assertIn('pyperclip.copy(value)', source)
        self.assertIn('pyperclip.paste()', source)
        self.assertIn('click_source_button(window, "compare")', source)
        self.assertIn('"advanced": (0.085, 0.562)', source)
        self.assertIn('click_file_entry(window, "baseline")', source)
        self.assertIn('click_file_entry(window, "current")', source)
        self.assertIn("lambda result: result if result[0] is not None else None", source)
        self.assertNotIn("result[:2] if result[0] is not None", source)
        self.assertIn('"store_write_performed": False', source)
        self.assertIn('"certification_executed": False', source)
        self.assertIn('"publish_executed": False', source)
        self.assertNotIn("PARTNER_CENTER_CDP_URL", source)

    def test_language_qa_derives_round_trip_from_initial_locale(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("installed_msix_gui_qa", ROOT / "scripts" / "installed_msix_gui_qa.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.language_switch_plan("Data Contract Auditor"),
                         {"initial": "en", "first_button": "日本語", "second_button": "English"})
        self.assertEqual(module.language_switch_plan("データ契約監査"),
                         {"initial": "ja", "first_button": "English", "second_button": "日本語"})

    def test_screenshot_capture_falls_back_when_uia_returns_none(self):
        import importlib.util
        import sys
        import tempfile
        import types
        from unittest.mock import patch
        spec = importlib.util.spec_from_file_location("installed_msix_gui_qa", ROOT / "scripts" / "installed_msix_gui_qa.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        class Image:
            size = (80, 40)
            def save(self, path): Path(path).write_bytes(b"image-bytes")
        class Window:
            def capture_as_image(self): return None
            def rectangle(self): return types.SimpleNamespace(left=1, top=2, right=81, bottom=42)
        pil = types.ModuleType("PIL")
        imagegrab = types.ModuleType("PIL.ImageGrab")
        imagegrab.grab = lambda **kwargs: Image()
        pil.ImageGrab = imagegrab
        with tempfile.TemporaryDirectory() as temp, patch.dict(sys.modules, {"PIL": pil, "PIL.ImageGrab": imagegrab}):
            result = module.capture(Window(), Path(temp) / "window.png")
        self.assertEqual(result["capture_method"], "desktop_imagegrab")
        self.assertEqual(result["dimensions"], [80, 40])
        self.assertEqual(result["size_bytes"], len(b"image-bytes"))
    def test_exact_candidate_workflow_is_pinned_and_separate_from_build(self):
        source = (ROOT / ".github" / "workflows" / "store-msix-candidate.yml").read_text(encoding="utf-8")
        for required in (
            "qa_existing_candidate_1_0_1_0", "46154390667", "15267053130",
            "5e21356f6e589cc1075099887b44b63a69d7f6b44742d39a43c6f256ab5a361a",
            "4ae2574982adf0cfd5aabc31f55f27b555283904", "-PostLaunchScript",
            "TEST_SIGNED_DERIVATIVE_ONLY=TRUE", "certification_submission_authorized",
        ):
            self.assertIn(required, source)
        self.assertIn("python -m pip install -r candidate-source/requirements.txt pywinauto psutil pillow pyperclip", source)
        self.assertIn("github.event_name == 'pull_request' && github.head_ref == 'codex/dca-per-user-qa-current-20261128'", source)
        self.assertNotIn("uploader.run --execute", source)


if __name__ == "__main__":
    unittest.main()
