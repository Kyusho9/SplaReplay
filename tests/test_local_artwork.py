import json
import wave

import cv2
import numpy as np
import pytest
from PySide6.QtGui import QImage

from splatreplay.battle_player_art import local_player_art
from splatreplay.config import Config
from splatreplay.local_artwork import import_artwork
from splatreplay.voice_bank import effective_sound_mode, pack_sound_bank, pack_sound_folder


def test_badge_reader_accepts_equal_luminance_text_only_on_stable_cards(monkeypatch):
    from splatreplay import battle_player_art as art, equipment

    card = np.full((65, 228, 3), 89, np.uint8)
    # This red text and the gray banner both convert to gray level 89.
    cv2.putText(card, "PLAYER", (42, 40), cv2.FONT_HERSHEY_SIMPLEX, .8, (0, 22, 255), 2)
    assert np.ptp(cv2.cvtColor(card[20:44, 32:196], cv2.COLOR_BGR2GRAY)) == 0
    monkeypatch.setattr(art, "has_label", lambda *_: True)
    monkeypatch.setattr(art, "_card", lambda picture, *_: picture[:65, :228])
    monkeypatch.setattr(equipment, "read_badge", lambda _: ("observed", None))
    frame = np.zeros((534, 949, 3), np.uint8)
    frame[:65, :228] = card
    player = {"team": "enemy", "name": "Player", "lineup_slot": 1}
    def recognize(frames):
        return art.enrich_player_art([player], frames, recognition=True)[0]["badgeSlots"]
    assert recognize([("a", frame), ("b", frame.copy())]) == ["observed"] * 3
    assert recognize([("a", frame), ("a", frame)]) == ["unknown"] * 3
    blank = np.zeros_like(frame)
    assert recognize([("a", blank), ("b", blank)]) == ["unknown"] * 3


@pytest.mark.parametrize(("background", "ink"), [
    ((90, 90, 90), (0, 23, 255)), ((103, 103, 103), (255, 124, 4)), ((241, 241, 241), (48, 48, 48)),
])
def test_short_names_and_nameplates_with_independent_text(background, ink):
    from splatreplay.battle_player_art import _has_card_text

    card = np.full((65, 228, 3), background, np.uint8)
    cv2.putText(card, "i", (112, 38), cv2.FONT_HERSHEY_SIMPLEX, .6, ink, 2)
    assert _has_card_text(card)
    card[:] = background
    cv2.putText(card, "Test", (5, 13), cv2.FONT_HERSHEY_SIMPLEX, .45, ink)
    assert not _has_card_text(card)
    cv2.putText(card, "#123", (5, 60), cv2.FONT_HERSHEY_SIMPLEX, .4, ink)
    assert _has_card_text(card)
    # Smooth lighting variation across the card has high global contrast but no lettering.
    card[:] = np.arange(228, dtype=np.uint8)[None, :, None]
    assert not _has_card_text(card)


def test_moving_badge_slot_does_not_suppress_other_slots(monkeypatch):
    from splatreplay import battle_player_art as art, equipment

    a = np.full((65, 228, 3), 80, np.uint8)
    b = a.copy()
    b[43:63, 160:178] = 230
    monkeypatch.setattr(equipment, "read_badge", lambda _: ("observed", None))
    observations = [("a", a, a), ("b", b, b)]
    assert art._model_badges(observations)["badgeSlots"] == ["unknown", "observed", "observed"]
    result = art._model_badges([*observations, ("c", b.copy(), b.copy())])
    assert result["badgeSlots"] == ["observed"] * 3
    assert set(result["badgeEvidence"]) == {"b", "c"}


def test_mastery_level_requires_distinct_art_and_agreement_in_both_frames(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from splatreplay import equipment

    keys = ["WeaponLevel_Test_Lv01", "WeaponLevel_Test_Lv02"]
    reader = SimpleNamespace(candidate=lambda _: (keys[0], True, 0, True),
                             groups={"WeaponLevel_Test": [0, 1]}, bank={"classes": keys})
    monkeypatch.setattr(equipment, "badge_reader", lambda: reader)
    folder = tmp_path / "badges"
    folder.mkdir()
    patches = []
    for i, key in enumerate(keys):
        icon = np.full((48, 48, 4), (90, 90, 90, 255), dtype=np.uint8)
        icon[18:30, 5:42, :3] = (240, 220, 20)
        icon[2:11, 3:9 + 12 * i, :3] = (5, 180, 250)
        assert cv2.imwrite(str(folder / (key + ".png")), icon)
        patches.append(cv2.GaussianBlur(icon[:, :, :3], (3, 3), .8))
    match = equipment.match_mastery_badge
    assert match([patches[1], patches[1].copy()], tmp_path, {}) == keys[1]
    assert match(patches, tmp_path, {}) is None
    (folder / (keys[0] + ".png")).unlink()
    assert match([patches[1], patches[1].copy()], tmp_path, {}) is None


def test_archived_badges_use_confirmed_ids_and_imported_art(tmp_path, monkeypatch):
    from splatreplay import battle_player_art as art

    game = tmp_path / "match"
    game.mkdir()
    frames = ["match/open1.png", "match/open2.png"]
    for name in frames:
        (tmp_path / name).touch()
    player = {"team": "enemy", "slot": 2, "lineup_slot": 1, "name": "遮阳帽"}
    capture = art._capture_icon(np.zeros((24, 24, 3), np.uint8))
    recorded = [{"slot": i, "icon": capture, "source": "capture"} for i in (1, 2)]
    saved = dict(player, badgeEvidence=frames, badges=recorded, badgeSlots=["observed", "observed", "empty"])
    (game / "player-art.json").write_text(json.dumps(
        {"schema": 1, "source_epoch": "a", "match_id": "match", "players": [saved]}))
    pack = tmp_path / "pack"
    (pack / "badges").mkdir(parents=True)
    icon = pack / "badges/b01.png"
    icon.touch()
    monkeypatch.setattr(art, "_badge_labels", lambda: {"b01": "徽章一"})
    monkeypatch.setattr(art, "_catalog_candidate", lambda path, mtime, team, lineup, slot:
                        "b01" if slot == 1 or path.name == "open1.png" else "b02")
    monkeypatch.setattr(art, "ASSETS", tmp_path)
    without_catalog, = local_player_art(game, [player], "a", pack)
    assert [b["slot"] for b in without_catalog["badges"]] == [1, 2]
    assert all("icon" not in b for b in without_catalog["badges"])
    (tmp_path / "battle_player_templates.npz").touch()
    row, = local_player_art(game, [player], "a", pack)
    assert row["badges"] == [{"slot": 1, "icon": str(icon), "label": "徽章一"},
                             {"slot": 2, "source": "capture", "label": "已佩戴徽章，图案尚未辨认"}]
    assert local_player_art(game, [dict(player, badgeStatus="empty", badges=[])], "a", pack)[0]["badges"] == []
    assert local_player_art(game, [player], "other", pack)[0]["badges"] == []


def test_local_pack_adds_only_imported_display_art_and_optional_audio(tmp_path):
    source = tmp_path / "pack"
    for directory in ("players", "weapons", "badges", "sounds"):
        (source / directory).mkdir(parents=True)
    picture = QImage(12, 12, QImage.Format.Format_ARGB32)
    picture.fill(0xff87abcb)
    for path in ("players/self.png", "weapons/水枪.png", "badges/b01.png"):
        assert picture.save(str(source / path))
    with wave.open(str(source / "sounds" / "drop.wav"), "wb") as output:
        output.setparams((1, 2, 16000, 4800, "NONE", "not compressed"))
        tone = np.sin(np.arange(4800) * .098) * 4000
        output.writeframes(tone.astype("<i2").tobytes())

    player = {"self": True, "main_weapon": "水枪", "weaponIcon": "old", "portraitIcon": "old",
              "species": "squid", "badgeStatus": "observed",
              "badges": [{"key": "b01", "slot": 2, "label": "徽章", "icon": "old"}]}
    blank, = local_player_art(None, [player], "old-epoch", None)
    assert blank["main_weapon"] == "水枪"
    assert blank["weaponIcon"] is blank["portraitIcon"] is blank["species"] is None
    assert blank["badges"] == []

    pack = import_artwork(source, tmp_path / "managed")
    custom, = local_player_art(None, [player], "old-epoch", pack)
    assert custom["portraitIcon"] == str(pack / "players/self.png")
    assert custom["weaponIcon"] == str(pack / "weapons/水枪.png")
    assert custom["badges"][0]["slot"] == 2 and custom["badges"][0]["icon"] == str(pack / "badges/b01.png")
    assert player["weaponIcon"] == "old"
    cfg = Config(transition_sound_mode="pack", artwork_pack_path=str(pack))
    assert effective_sound_mode(cfg) == "pack"
    cue, = pack_sound_bank(pack_sound_folder(cfg))
    assert cue.path == pack / "sounds/drop.wav"
    cfg.artwork_pack_path = ""
    assert effective_sound_mode(cfg) == "builtin"
