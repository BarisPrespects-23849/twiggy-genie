"""Hindi that was spoken into the web app reaches the server in Latin letters. The rules that must not miss
anything, the ones for allergies and for yes and no, have to understand that spelling. The web app's own test
(frontend/src/lib/voice/voice.test.ts) checks that it writes exactly these sentences."""

import json
from pathlib import Path

import pytest

from app.genie import consent, safety

SAID = json.loads((Path(__file__).parent / "fixtures" / "spoken_hindi.json").read_text("utf-8"))


@pytest.mark.parametrize("said", [s for s in SAID if "avoid" in s], ids=lambda s: s["roman"])
def test_a_spoken_allergy_is_understood(said):
    assert set(said["avoid"]) <= set(safety.scan(said["roman"]).exclude)


@pytest.mark.parametrize("said", [s for s in SAID if "answer" in s], ids=lambda s: s["roman"])
def test_a_spoken_yes_or_no_is_understood(said):
    assert consent.read(said["roman"])[0] == said["answer"]
