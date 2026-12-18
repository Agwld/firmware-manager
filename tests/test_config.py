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
    assert vcu.can.tx_id == 0x667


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
    a = Board(id="a", name="A", repo="x/a", can=CanIds(0x667, 0x7E1))
    b = Board(id="b", name="B", repo="x/b", can=CanIds(0x667, 0x7E2))
    with pytest.raises(ValueError, match="0x667"):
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
