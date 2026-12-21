"""End-to-end Streamlit checks. A stub prevents even constructing a real API client."""

from pathlib import Path

import openai
import pytest
from streamlit.testing.v1 import AppTest

APP = Path(__file__).parents[1] / "app.py"


@pytest.fixture
def page(monkeypatch: pytest.MonkeyPatch) -> AppTest:
    def forbidden(*args, **kwargs):
        pytest.fail("A paid client was constructed during a free run")

    monkeypatch.setattr(openai.OpenAI, "__init__", forbidden)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    app = AppTest.from_file(str(APP), default_timeout=30)
    app.secrets["ENABLE_PAID_DEMO"] = False
    return app


def test_free_results_include_exact_evidence_and_downloads(page: AppTest) -> None:
    page.run()
    assert not page.exception and not page.text_area and not page.text_input
    assert len(page.selectbox[0].options) == 5
    assert page.radio[0].value == "Structured rules"
    assert page.button[0].label == "Find trials"
    page.button[0].click().run()
    assert not page.exception and not page.error
    assert len(page.dataframe) == len(page.get("download_button")) == 5
    for table in page.dataframe:
        rows = table.value.to_dict("records")
        assert rows and all(row["Exact evidence"] in row["Full criterion"] for row in rows)
    # Changing the profile must remove results from the previous search.
    page.selectbox[0].select_index(1).run()
    assert not page.get("download_button")
    page.radio[0].set_value("Keyword baseline").run()
    page.button[0].click().run()
    assert not page.exception and page.warning and page.get("download_button")


def test_key_alone_never_exposes_paid_mode(page: AppTest) -> None:
    page.secrets["OPENAI_API_KEY"] = "unused-test-placeholder"
    page.run()
    assert page.radio[0].options == ["Structured rules", "Keyword baseline"]
    page.button[0].click().run()
    assert not page.exception and not page.error


def test_paid_mode_requires_explicit_confirmation_for_each_profile(page: AppTest) -> None:
    page.secrets["ENABLE_PAID_DEMO"] = True
    page.secrets["OPENAI_API_KEY"] = "unused-test-placeholder"
    page.run()
    page.radio[0].set_value("Astra · paid").run()
    assert not page.exception and page.button[0].disabled
    page.checkbox[0].check().run()
    assert not page.button[0].disabled
    page.selectbox[0].select_index(1).run()
    assert not page.exception and page.button[0].disabled
