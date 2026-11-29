import json
import wave

import numpy as np
from PySide6.QtGui import QImage

from splatreplay.battle_player_art import local_player_art
from splatreplay.config import Config
from splatreplay.local_artwork import import_artwork
from splatreplay.voice_bank import effective_sound_mode, pack_sound_bank, pack_sound_folder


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
