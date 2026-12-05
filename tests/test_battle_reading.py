import cv2
import numpy as np
import pytest

from splatreplay import battle_reading


@pytest.mark.parametrize("all_color_names_read", [True, False])
def test_opening_lineup_retries_only_blank_slots_in_grayscale(monkeypatch, all_color_names_read):
    frame = np.zeros((534, 949, 3), dtype=np.uint8)
    slots = [(team, slot) for team in ("ally", "enemy") for slot in range(1, 5)]
    names = [f"Player {index}" for index in range(8)]
    roster = [{"team": team, "name": name} for (team, _), name in zip(slots, names)]
    color_indices = set(range(8)) if all_color_names_read else {0, 1, 4, 5}
    gray_answers = {2: names[2], 3: names[0], 6: names[6], 7: names[6]}
    colors = {}
    grays = {}
    for index, (x, y) in enumerate((x, y) for x in (14, 721) for y in (144, 218, 292, 366)):
        pixel = (12 + 24 * index, 48 + 24 * index, 84 + 24 * index)
        frame[y:y+62, x:x+215] = pixel
        colors[pixel] = index
        gray = int(cv2.cvtColor(frame[y:y+1, x:x+1], cv2.COLOR_BGR2GRAY)[0, 0])
        grays[(gray, gray, gray)] = index

    gray_batches = []

    def read_panels(cards):
        pixels = [tuple(int(channel) for channel in card[0, 0]) for card in cards]
        if all(pixel in colors for pixel in pixels):
            return [[names[index]] if index in color_indices else [] for index in map(colors.get, pixels)]
        gray_slots = [grays[pixel] for pixel in pixels]
        gray_batches.append(gray_slots)
        return [[gray_answers[index]] for index in gray_slots]

    monkeypatch.setattr(battle_reading, "has_label", lambda _picture, _label: True)
    monkeypatch.setattr(battle_reading, "panel_readings", read_panels)
    frames = ((file, frame) for file in ("opening-1", "opening-2"))

    lineup = battle_reading.opening_lineup(frames, roster)

    expected = color_indices if all_color_names_read else color_indices | {2}
    assert lineup == {slots[index]: (names[index], ["opening-1", "opening-2"]) for index in expected}
    assert gray_batches == ([] if all_color_names_read else [[2, 3, 6, 7], [2, 3, 6, 7]])
