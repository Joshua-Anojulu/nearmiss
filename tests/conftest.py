"""The whole pipeline, run once for every test that needs it."""
import pytest

from core.pipeline import extract_and_verify, load_studies


@pytest.fixture(scope="session")
def built():
    studies = load_studies()
    return studies, extract_and_verify(studies)
