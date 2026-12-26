import pytest

from firmware_manager.config import (
    Board, CanIds, Settings, boards_from_text, boards_to_text, load_boards, save_boards,
    user_boards_file, validate_boards,
)


def test_builtin_boards_load():
    boards = load_boards()
    ids = [b.id for b in boards]
    assert "vcu" in ids and "dash" in ids
    vcu = next(b for b in boards if b.id == "vcu")
    assert vcu.repo == "sufst/vcu"
    assert (vcu.can.tx_id, vcu.can.rx_id) == (0x7E5, 0x7E6)
    dash = next(b for b in boards if b.id == "dash")
    assert (dash.can.tx_id, dash.can.rx_id) == (0x7E7, 0x7E8)
    assert dash.links == ["can", "usb"]


def test_reserved_ids_rejected():
    with pytest.raises(ValueError, match="trigger"):
        validate_boards([Board(id="r", name="R", repo="x/r", can=CanIds(0x7E4, 0x7E3))])


def test_slot_pool():
    from firmware_manager.config import CAN_NODE_COUNT, can_pair_for_node, node_of

    assert CAN_NODE_COUNT == 13
    assert can_pair_for_node(12) == (0x7FD, 0x7FE)
    assert node_of(0x7E7, 0x7E8) == 1 and node_of(0x667, 0x7E1) is None


def test_can_slot_in_yaml():
    from firmware_manager.config import Board, boards_from_text

    text = boards_to_text([Board(id="pb", name="Pedal box", repo="o/pb", can=CanIds(0x7E9, 0x7EA)),
                           Board(id="x", name="X", repo="o/x", can=CanIds(0x123, 0x124))])
    assert "can_slot: 2" in text and "tx_id: 291" in text  # 0x123
    again = boards_from_text(text)
    assert again[0].can_slot == 2 and (again[0].can.tx_id, again[0].can.rx_id) == (0x7E9, 0x7EA)
    assert again[1].can_slot is None and again[1].can.tx_id == 0x123
    with pytest.raises(ValueError, match="outside"):
        boards_from_text("boards:\n  - {id: a, name: A, repo: o/a, can_slot: 13}\n")


def test_next_node_suggestion():
    from firmware_manager.ui.dialogs import BoardDialog

    b = BoardDialog._suggest_new(load_boards())
    assert (b.can.tx_id, b.can.rx_id) == (0x7E9, 0x7EA)


def test_roundtrip_text():
    boards = load_boards()
    again = boards_from_text(boards_to_text(boards))
    assert [b.to_dict() for b in again] == [b.to_dict() for b in boards]


def test_save_then_load_prefers_user_file():
    boards = load_boards()
    boards.append(Board(id="bms", name="BMS", repo="Agwld/SUFST-BMS", can=CanIds(0x669, 0x7E3)))
    save_boards(boards)
    assert user_boards_file().exists()
    assert [b.id for b in load_boards()][-1] == "bms"


def test_duplicate_can_ids_rejected():
    a = Board(id="a", name="A", repo="x/a", can=CanIds(0x7E5, 0x7E6))
    b = Board(id="b", name="B", repo="x/b", can=CanIds(0x7E5, 0x7E8))
    with pytest.raises(ValueError, match="0x7E5"):
        validate_boards([a, b])


def test_duplicate_ids_rejected():
    a = Board(id="a", name="A", repo="x/a", can=CanIds(1, 2))
    with pytest.raises(ValueError, match="Duplicate"):
        validate_boards([a, Board(id="a", name="A2", repo="x/a", can=CanIds(3, 4))])


def test_settings_roundtrip():
    s = Settings(can_device="kvaser_canlib", can_bitrate=1_000_000, state_repo="o/r")
    s.save()
    t = Settings.load()
    assert t.can_device == "kvaser_canlib" and t.can_bitrate == 1_000_000 and t.state_repo == "o/r"


def test_settings_never_keep_the_simulator_and_seal_the_token_on_windows(tmp_path, monkeypatch):
    import json
    import sys

    from firmware_manager.config import Settings

    monkeypatch.setenv("SUFST_FM_HOME", str(tmp_path))
    s = Settings(backend="simulated", github_token="gho_secret")
    s.save()
    raw = json.loads((tmp_path / "settings.json").read_text())
    assert raw["backend"] == "libopenblt"   # --simulate is for one run
    loaded = Settings.load()
    assert loaded.backend == "libopenblt" and loaded.github_token == "gho_secret"
    if sys.platform == "win32":
        assert raw["github_token"] == "" and "gho_secret" not in json.dumps(raw)
