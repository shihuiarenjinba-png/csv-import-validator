from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid
import shutil
from datetime import datetime, timezone


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def wait_for(predicate, timeout: float = 90.0, description: str = "operation"):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            last = predicate()
            if last:
                return last
        except Exception:
            pass
        time.sleep(0.25)
    raise TimeoutError(f"Timed out waiting for {description}")


def visible_edits(window, Desktop):
    controls = []
    for control in window.descendants(control_type="Edit"):
        try:
            if control.is_visible() and control.is_enabled():
                controls.append(control)
        except Exception:
            continue
    if len(controls) < 2:
        controls = []
        for control in Desktop(backend="win32").window(handle=window.handle).descendants(class_name="Edit"):
            try:
                if control.is_visible() and control.is_enabled():
                    controls.append(control)
            except Exception:
                continue
    return controls


def set_text(control, value: str) -> None:
    try:
        control.set_edit_text(value)
    except Exception:
        control.set_focus()
        control.type_keys("^a")
        control.type_keys(value, with_spaces=False, pause=0.001)


def find_window_by_pid(Desktop, process_id: int, timeout: float = 40.0):
    return wait_for(
        lambda: next((window for window in Desktop(backend="uia").windows(process=process_id)
                      if window.is_visible() and "Data Contract" in window.window_text()
                      or window.is_visible() and "データ契約" in window.window_text()), None),
        timeout=timeout, description=f"installed app window for PID {process_id}")


def compare_button(window):
    matches = []
    for button in window.descendants(control_type="Button"):
        try:
            name = button.window_text().strip()
            if name in {"③ Start comparison", "③ 比較を開始", "Start comparison", "比較を開始"}:
                matches.append(button)
        except Exception:
            continue
    if len(matches) != 1:
        raise RuntimeError(f"Expected one compare button; found {len(matches)}")
    return matches[0]


def named_button(window, names: set[str]):
    matches = []
    for button in window.descendants(control_type="Button"):
        try:
            if button.window_text().strip() in names:
                matches.append(button)
        except Exception:
            continue
    if len(matches) == 1:
        return matches[0]
    if not matches:
        # Tk classic buttons can be omitted from the UIA Button tree on hosted
        # Windows runners. Inspect native HWND Button controls as a read-only fallback.
        try:
            from pywinauto import Desktop
            native = Desktop(backend="win32").window(handle=window.handle)
            for button in native.descendants(class_name="Button"):
                try:
                    if button.window_text().strip() in names:
                        matches.append(button)
                except Exception:
                    continue
        except Exception:
            pass
    if len(matches) != 1:
        labels = []
        try:
            for control in window.descendants()[:100]:
                try:
                    label = control.window_text().strip()
                    if label:
                        labels.append(f"{control.element_info.control_type}:{control.element_info.class_name}:{label[:80]}")
                except Exception:
                    continue
        except Exception:
            pass
        try:
            from pywinauto import Desktop
            native = Desktop(backend="win32").window(handle=window.handle)
            for control in native.descendants()[:100]:
                try:
                    label = control.window_text().strip()
                    if label:
                        labels.append(f"win32:{control.class_name()}:{label[:80]}")
                except Exception:
                    continue
        except Exception:
            pass
        labels = list(dict.fromkeys(labels))
        raise RuntimeError(f"Expected one button from {sorted(names)!r}; found {len(matches)}; visible control labels={labels[:60]!r}")
    return matches[0]


def language_switch_plan(title: str) -> dict[str, str]:
    """Return a round-trip plan based on the installed app's observed language."""
    if "Data Contract Auditor" in title:
        return {"initial": "en", "first_button": "日本語", "second_button": "English"}
    if "データ契約監査" in title:
        return {"initial": "ja", "first_button": "English", "second_button": "日本語"}
    raise RuntimeError(f"Unrecognized installed DCA window title for language QA: {title!r}")


def click_language_to(window, target_language: str) -> tuple[str, str]:
    """Click the source-defined top-row Tk toggle; confirm by the app title."""
    from pywinauto.mouse import click
    rect = window.rectangle()
    if rect.width() < 600 or rect.height() < 400:
        raise RuntimeError(f"Installed DCA window is unexpectedly small: {rect}")
    phrase = "Data Contract Auditor" if target_language == "en" else "データ契約監査"
    # install_bilingual_ui packs a 10-character tk.Button next to the fixed
    # 'Language / 言語' label at the right edge of the first content row.
    # Tk's children are not exposed in Windows Server UIA, so use the source-bound
    # geometric hitbox and require a visible title transition before accepting it.
    x_ratios = (0.162, 0.155, 0.169, 0.176, 0.148, 0.184)
    y_ratios = (0.083, 0.073, 0.093)
    window.set_focus()
    for y_ratio in y_ratios:
        for x_ratio in x_ratios:
            point = (rect.right - round(rect.width() * x_ratio),
                     rect.top + round(rect.height() * y_ratio))
            click(button="left", coords=point)
            try:
                title = wait_for(lambda: window.window_text() if phrase in window.window_text() else None,
                                 timeout=0.8, description=f"{target_language} app title")
                return title, f"screen-relative:{x_ratio:.3f},{y_ratio:.3f}"
            except TimeoutError:
                continue
    raise RuntimeError(f"Could not activate the source-defined language toggle for {target_language}")


def wait_for_title(window, language: str) -> str:
    phrase = "Data Contract Auditor" if language == "en" else "データ契約監査"
    return wait_for(lambda: window.window_text() if phrase in window.window_text() else None,
                    description=f"{language} app title")


def duplicate_header_dialog(Desktop, main_handle: int):
    """Find the actual visible validation dialog by content, not localized title alone."""
    diagnostic = []
    for backend in ("uia", "win32"):
        try:
            for item in Desktop(backend=backend).windows():
                try:
                    if not item.is_visible() or item.handle == main_handle:
                        continue
                    title = item.window_text().strip()
                    parts = [title]
                    for child in item.descendants()[:80]:
                        try:
                            text = child.window_text().strip()
                            if text:
                                parts.append(text)
                        except Exception:
                            continue
                    combined = "\n".join(parts)
                    diagnostic.append({"backend": backend, "title": title, "text": combined[:600]})
                    lowered = combined.casefold()
                    if ("duplicate" in lowered or "column names" in lowered or
                            "重複" in combined or "列名" in combined):
                        return item, combined, diagnostic
                except Exception:
                    continue
        except Exception:
            continue
    return None, None, diagnostic


def wait_new_result(output_root: Path, existing: set[Path], timeout: float = 120.0) -> Path:
    def find():
        candidates = [item for item in output_root.glob("drift_audit_*")
                      if item.is_dir() and item.resolve() not in existing]
        return candidates[0] if len(candidates) == 1 else None
    return wait_for(find, timeout=timeout, description="one new default-output report folder")


def validate_result(folder: Path, required_codes: set[str] | None = None) -> dict:
    required_files = {"data_drift_audit.json", "data_drift_findings.csv", "generated_contract.json"}
    actual = {item.name for item in folder.iterdir() if item.is_file()}
    if not required_files.issubset(actual):
        raise AssertionError(f"Output folder is missing files: {sorted(required_files - actual)}")
    report = json.loads((folder / "data_drift_audit.json").read_text(encoding="utf-8"))
    contract = json.loads((folder / "generated_contract.json").read_text(encoding="utf-8"))
    with (folder / "data_drift_findings.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    codes = {item.get("code") for item in report.get("findings", [])}
    codes.update(item.get("code") for item in rows)
    if required_codes and not required_codes.issubset(codes):
        raise AssertionError(f"Expected findings not present: {sorted(required_codes - codes)}")
    if not isinstance(contract, dict) or not rows:
        raise AssertionError("Audit output is empty or malformed")
    return {"path": str(folder), "files": sorted(actual), "findings": len(report.get("findings", [])),
            "finding_codes": sorted(code for code in codes if code)}


def window_geometry_report(window) -> dict:
    """Record non-sensitive geometry/class metadata for the installed GUI surface."""
    def box(rect):
        return [int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)]
    result = {"window": box(window.rectangle()), "uia_children": [], "win32_children": []}
    try:
        for control in window.descendants()[:160]:
            try:
                result["uia_children"].append({
                    "type": control.element_info.control_type,
                    "class": control.element_info.class_name,
                    "rect": box(control.rectangle()),
                })
            except Exception:
                continue
    except Exception:
        pass
    try:
        from pywinauto import Desktop
        native = Desktop(backend="win32").window(handle=window.handle)
        for control in native.descendants()[:160]:
            try:
                result["win32_children"].append({
                    "class": control.class_name(), "rect": box(control.rectangle()),
                })
            except Exception:
                continue
    except Exception:
        pass
    return result


def click_file_entry(window, slot: str) -> tuple[int, int]:
    """Focus one of the two source-defined CSV/XLSX path entries."""
    from pywinauto.mouse import click
    rect = window.rectangle()
    row_y = {"baseline": 0.377, "current": 0.505}.get(slot)
    if row_y is None:
        raise ValueError(f"Unknown DCA file entry slot: {slot}")
    point = (rect.left + round(rect.width() * 0.465), rect.top + round(rect.height() * row_y))
    window.set_focus()
    click(button="left", coords=point)
    return point


def type_focused(window, value: str) -> None:
    """Paste synthetic input and read it back from the focused Tk entry."""
    import pyperclip
    pyperclip.copy(value)
    window.type_keys("^a^v")
    time.sleep(0.1)
    window.type_keys("^a^c")
    actual = pyperclip.paste()
    if actual != value:
        raise RuntimeError("DCA Tk entry did not retain the synthetic QA text")
    window.type_keys("{END}")


def click_source_button(window, button: str) -> tuple[int, int]:
    """Click a button using the exact app layout confirmed by Windows HWND bounds."""
    from pywinauto.mouse import click
    rect = window.rectangle()
    ratios = {"advanced": (0.085, 0.562), "compare": (0.089, 0.771)}
    if button not in ratios:
        raise ValueError(f"Unknown DCA source button: {button}")
    x_ratio, y_ratio = ratios[button]
    point = (rect.left + round(rect.width() * x_ratio), rect.top + round(rect.height() * y_ratio))
    window.set_focus()
    click(button="left", coords=point)
    return point


def click_key_entry(window) -> tuple[int, int]:
    from pywinauto.mouse import click
    rect = window.rectangle()
    point = (rect.left + round(rect.width() * 0.439), rect.top + round(rect.height() * 0.699))
    window.set_focus()
    click(button="left", coords=point)
    return point


def capture(window, path: Path) -> dict:
    """Capture the visible installed-app window, with a Windows desktop fallback.

    UIA wrappers can return None from capture_as_image on hosted Windows runners.
    In that case use the actual on-screen window rectangle; fail closed if neither
    capture source produces an image.
    """
    image = None
    capture_error = None
    capture_method = "uia"
    try:
        image = window.capture_as_image()
    except Exception as exc:
        capture_error = f"{type(exc).__name__}: {exc}"
    if image is None:
        capture_method = "desktop_imagegrab"
        try:
            from PIL import ImageGrab
            rect = window.rectangle()
            image = ImageGrab.grab(bbox=(rect.left, rect.top, rect.right, rect.bottom), all_screens=True)
        except Exception as exc:
            detail = f"; UIA capture: {capture_error}" if capture_error else ""
            raise RuntimeError(f"Could not capture installed app window: {type(exc).__name__}: {exc}{detail}") from exc
    if image is None or not getattr(image, "size", None):
        raise RuntimeError("Installed-app screenshot capture returned no image")
    image.save(path)
    return {"file": path.name, "sha256": sha256(path), "size_bytes": path.stat().st_size,
            "dimensions": list(image.size), "capture_method": capture_method}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--process-id", required=True, type=int)
    parser.add_argument("--app-user-model-id", required=True)
    parser.add_argument("--package-sha256", required=True)
    parser.add_argument("--evidence-path", required=True, type=Path)
    args = parser.parse_args()
    if len(args.package_sha256) != 64 or any(ch not in "0123456789abcdefABCDEF" for ch in args.package_sha256):
        parser.error("--package-sha256 must be a full SHA-256")

    checks: list[dict] = []
    screenshots: list[dict] = []
    run_root = args.evidence_path.resolve().parent / f"screenshots-staging-{args.package_sha256[:12]}-{uuid.uuid4().hex[:8]}"
    run_root.mkdir(parents=True, exist_ok=False)
    output_root = Path(os.environ["LOCALAPPDATA"]) / "DataContractAuditor" / "Results"
    output_root.mkdir(parents=True, exist_ok=True)
    work = run_root / "inputs"
    work.mkdir()
    baseline_csv = work / "baseline.csv"
    current_csv = work / "current.csv"
    invalid_csv = work / "invalid.csv"
    current_xlsx = work / "current.xlsx"
    baseline_csv.write_text("id,amount,status\n1,10,active\n2,20,active\n3,30,inactive\n4,40,active\n", encoding="utf-8")
    current_csv.write_text("id,amount,status,new_flag\n1,10,active,Y\n2,200.5,pending,Y\n2,200.5,pending,N\n4,,active,N\n5,999.9,new,Y\n", encoding="utf-8")
    invalid_csv.write_text("id,id\n1,2\n", encoding="utf-8")
    try:
        from openpyxl import Workbook
        workbook = Workbook()
        sheet = workbook.active
        for row in [
            ["id", "amount", "status", "new_flag"],
            [1, 10, "active", "Y"], [2, 200.5, "pending", "Y"],
            [2, 200.5, "pending", "N"], [4, None, "active", "N"], [5, 999.9, "new", "Y"],
        ]:
            sheet.append(row)
        workbook.save(current_xlsx)
    except Exception as exc:
        raise RuntimeError(f"Could not create XLSX test input: {type(exc).__name__}: {exc}") from exc

    from pywinauto import Desktop
    from pywinauto.application import Application

    window = find_window_by_pid(Desktop, args.process_id)
    Application(backend="uia").connect(process=args.process_id, timeout=20)
    print("DCA_INSTALLED_WINDOW_MAP=" + json.dumps(window_geometry_report(window), separators=(",", ":")))
    window.set_focus()
    screenshots.append(capture(window, run_root / "installed-msix-initial.png"))
    title_before = window.window_text()

    # Derive the initial language from the actual installed window; hosted runners
    # often start in en-US, while local Windows profiles may start in Japanese.
    try:
        switch_plan = language_switch_plan(title_before)
        if switch_plan["initial"] == "en":
            title_ja, target_point = click_language_to(window, "ja")
            title_en, _ = click_language_to(window, "en")
        else:
            title_en, target_point = click_language_to(window, "en")
            title_ja, _ = click_language_to(window, "ja")
        checks.append({"id": "language_switch", "status": "PASS",
                       "details": {"initial_title": title_before, "english_title": title_en,
                                   "japanese_title": title_ja, "control_hit_test": target_point}})
    except Exception as exc:
        raise RuntimeError(f"Installed app language switch failed: {exc}") from exc

    # The Tk widgets are not exposed by the hosted Windows Server UIA tree.
    # Focus the source-defined baseline/current entries, then use the stable
    # Tk tab order to reveal Advanced settings, set key column, and invoke Compare.
    click_file_entry(window, "baseline")
    type_focused(window, str(baseline_csv))
    click_file_entry(window, "current")
    type_focused(window, str(current_csv))
    click_source_button(window, "advanced")
    click_key_entry(window)
    type_focused(window, "id")

    def submit_compare(window) -> None:
        click_source_button(window, "compare")

    def run_compare(current: Path, expected_codes: set[str] | None, shot: str) -> dict:
        before = {item.resolve() for item in output_root.glob("drift_audit_*") if item.is_dir()}
        click_file_entry(window, "current")
        type_focused(window, str(current))
        submit_compare(window)
        try:
            result_folder = wait_new_result(output_root, before)
        except TimeoutError as exc:
            geometry = window_geometry_report(window)
            raise RuntimeError(f"{exc}; installed window title={window.window_text()!r}; geometry={json.dumps(geometry, separators=(chr(44), chr(58)))}") from exc
        result = validate_result(result_folder, expected_codes)
        screenshots.append(capture(window, run_root / shot))
        return result

    try:
        csv_result = run_compare(current_csv, {"column_added", "duplicate_key_rate_increased", "null_rate_increased"},
                                 "installed-msix-csv-findings.png")
        checks.append({"id": "csv_compare_anomaly_detection", "status": "PASS", "details": csv_result})
        xlsx_result = run_compare(current_xlsx, {"column_added", "duplicate_key_rate_increased"},
                                  "installed-msix-xlsx-findings.png")
        checks.append({"id": "xlsx_compare_anomaly_detection", "status": "PASS", "details": xlsx_result})
        expected_output = (Path(os.environ["LOCALAPPDATA"]) / "DataContractAuditor" / "Results").resolve()
        if Path(csv_result["path"]).parent.resolve() != expected_output or Path(xlsx_result["path"]).parent.resolve() != expected_output:
            raise AssertionError("The UI changed the default result folder or wrote outside LOCALAPPDATA")
        checks.append({"id": "default_output_and_reopened_files", "status": "PASS",
                       "details": {"root": str(expected_output), "csv": csv_result, "xlsx": xlsx_result}})

        click_file_entry(window, "baseline")
        type_focused(window, str(baseline_csv))
        click_file_entry(window, "current")
        type_focused(window, str(invalid_csv))
        submit_compare(window)
        dialog, dialog_text, dialog_diagnostics = wait_for(
            lambda: (lambda result: result[:2] if result[0] is not None else None)(
                duplicate_header_dialog(Desktop, window.handle)),
            timeout=30, description="invalid CSV duplicate-header error dialog")
        if "duplicate" not in dialog_text.casefold() and "重複" not in dialog_text and "column names" not in dialog_text.casefold() and "列名" not in dialog_text:
            raise AssertionError(f"Invalid CSV error did not identify duplicate headers: {dialog_text[:300]}")
        dialog.close()
        checks.append({"id": "invalid_csv_error", "status": "PASS", "details": {"message": dialog_text[:500], "visible_dialogs": dialog_diagnostics[:8]}})
        screenshots.append(capture(window, run_root / "installed-msix-error.png"))
    except Exception as exc:
        raise RuntimeError(f"Installed app file comparison failed: {exc}") from exc

    screenshots.append(capture(window, run_root / "installed-msix-before-close.png"))
    window.close()
    process_alive = psutil_process(args.process_id)
    wait_for(lambda: not process_alive(), timeout=30, description="normal app exit")
    checks.append({"id": "normal_exit", "status": "PASS", "details": {"process_id": args.process_id}})

    try:
        os.startfile(f"shell:AppsFolder\\{args.app_user_model_id}")
        relaunched = wait_for(lambda: next((item for item in Desktop(backend="uia").windows()
                                          if item.is_visible() and item.window_text() == "Data Contract Auditor"), None),
                              timeout=45, description="AUMID relaunch of installed app")
        screenshots.append(capture(relaunched, run_root / "installed-msix-relaunch.png"))
        relaunched.close()
        checks.append({"id": "aumid_relaunch", "status": "PASS", "details": {"title": relaunched.window_text()}})
    except Exception as exc:
        raise RuntimeError(f"Installed app AUMID relaunch failed: {exc}") from exc

    evidence_path = args.evidence_path.resolve()
    evidence_path.parent.mkdir(parents=True, exist_ok=True)
    screenshot_dir = evidence_path.parent / "screenshots"
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    for screenshot in screenshots:
        source_path = run_root / screenshot["file"]
        destination_path = screenshot_dir / screenshot["file"]
        shutil.copy2(source_path, destination_path)
        screenshot["artifact_path"] = str(Path("screenshots") / screenshot["file"])
        screenshot["sha256"] = sha256(destination_path)
        screenshot["size_bytes"] = destination_path.stat().st_size
    evidence = {
        "schema_version": "dca-installed-msix-gui-qa/1",
        "product": "Data Contract Auditor",
        "execution_type": "INSTALLED_TEST_SIGNED_MSIX_GUI",
        "candidate_package_sha256": args.package_sha256.lower(),
        "app_user_model_id": args.app_user_model_id,
        "host_os": platform_version(),
        "status": "INSTALLED_PACKAGE_FUNCTIONAL_QA_PASS",
        "checks": checks,
        "screenshots": screenshots,
        "localappdata_output_root": str(output_root),
        "store_write_performed": False,
        "certification_executed": False,
        "publish_executed": False,
    }
    evidence_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": evidence["status"], "evidence": str(evidence_path),
                      "candidate_package_sha256": evidence["candidate_package_sha256"]}))
    return 0


def psutil_process(process_id: int):
    from psutil import pid_exists
    return lambda: pid_exists(process_id)


def platform_version() -> str:
    import platform
    return platform.platform()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"INSTALLED_MSIX_QA_FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
