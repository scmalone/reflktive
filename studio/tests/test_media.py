import io

import pytest

from studio.media import MediaStaging, MediaStagingError


def test_stage_keeps_only_the_display_name_and_stores_bytes_privately(tmp_path):
    staging = MediaStaging(root=tmp_path)

    staged = staging.stage("/synthetic/user/Movies/clip.mov", io.BytesIO(b"video-bytes"))

    assert staged.filename == "clip.mov"
    assert staged.path.parent == tmp_path
    assert str(staged.path.name).startswith(staged.media_id)
    assert staged.path.read_bytes() == b"video-bytes"


def test_staging_holds_one_clip_at_a_time(tmp_path):
    staging = MediaStaging(root=tmp_path)

    first = staging.stage("first.mov", io.BytesIO(b"one"))
    second = staging.stage("second.mov", io.BytesIO(b"two"))

    assert not first.path.exists()
    assert second.path.exists()
    assert list(tmp_path.iterdir()) == [second.path]


def test_clear_removes_the_staged_file(tmp_path):
    staging = MediaStaging(root=tmp_path)
    staged = staging.stage("clip.mov", io.BytesIO(b"bytes"))

    staging.clear()

    assert not staged.path.exists()
    assert staging.current is None
    staging.clear()  # idempotent


def test_prepared_decoder_transfers_once_and_clear_closes_unclaimed_session(tmp_path):
    staging = MediaStaging(root=tmp_path)
    staged = staging.stage("clip.mp4", io.BytesIO(b"bytes"))

    class FakeVideo:
        def __init__(self): self.closed = False
        def close(self): self.closed = True

    stream = FakeVideo()
    frame = b"\xff\xd8frame\xff\xd9"
    staging.prepare(staged.media_id, stream, frame)

    assert staging.take_prepared(staged.media_id) == (stream, frame)
    assert staging.take_prepared(staged.media_id) is None
    assert not stream.closed

    second = FakeVideo()
    staging.prepare(staged.media_id, second, frame)
    staging.clear()

    assert second.closed
    assert staging.current is None


def test_resolve_rejects_an_unknown_or_discarded_media_id(tmp_path):
    staging = MediaStaging(root=tmp_path)
    staged = staging.stage("clip.mov", io.BytesIO(b"bytes"))

    assert staging.resolve(staged.media_id) is staged
    with pytest.raises(MediaStagingError, match="no longer staged"):
        staging.resolve("not-a-real-id")

    staging.clear()
    with pytest.raises(MediaStagingError, match="no longer staged"):
        staging.resolve(staged.media_id)


def test_stage_rejects_an_empty_selection_without_leaving_a_file(tmp_path):
    staging = MediaStaging(root=tmp_path)

    with pytest.raises(MediaStagingError, match="empty"):
        staging.stage("clip.mov", io.BytesIO(b""))
    assert staging.current is None
    assert list(tmp_path.iterdir()) == []

    with pytest.raises(MediaStagingError, match="must be selected"):
        staging.stage("", io.BytesIO(b"bytes"))


def test_stage_refuses_a_file_over_the_limit_and_deletes_the_partial_copy(tmp_path, monkeypatch):
    monkeypatch.setattr("studio.media.MAX_STAGED_BYTES", 4)
    monkeypatch.setattr("studio.media.COPY_CHUNK_BYTES", 2)
    staging = MediaStaging(root=tmp_path)

    with pytest.raises(MediaStagingError, match="staging limit"):
        staging.stage("big.mov", io.BytesIO(b"123456789"))

    assert staging.current is None
    assert list(tmp_path.iterdir()) == []
