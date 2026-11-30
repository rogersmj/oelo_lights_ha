"""Run the shipped card's browser regressions without contacting a controller.

Install test/requirements-browser.txt and run `python -m playwright install chromium`
before invoking this script.
"""

from pathlib import Path

from playwright.sync_api import sync_playwright


def main() -> int:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            page.goto(Path(__file__).with_name("test_pattern_card.html").resolve().as_uri())
            page.wait_for_function("Array.isArray(window.testResults)", timeout=15_000)
            results = page.evaluate("window.testResults")
            for result in results:
                status = "PASS" if result["passed"] else "FAIL"
                print(f"{status} {result['name']}")
                if result.get("error"):
                    print(result["error"])
            for error in page_errors:
                print(f"PAGE ERROR {error}")
            return int(not results or bool(page_errors) or any(not result["passed"] for result in results))
        finally:
            browser.close()


if __name__ == "__main__":
    raise SystemExit(main())
