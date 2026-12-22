"""Camera reconnect tests without a live camera, display or ROS graph."""

from unittest.mock import Mock, call

import cv2
import numpy as np

from hri_face_voice import camera


def test_metadata_is_skipped_and_explicit_device_keeps_its_identity(tmp_path):
    folder = tmp_path / 'v4l' / 'by-id'
    folder.mkdir(parents=True)
    image = tmp_path / 'video3'
    image.touch()
    meta = tmp_path / 'video0'
    meta.touch()
    link = folder / 'usb-Integrated_Camera-video-index0'
    link.symlink_to(image)
    (folder / 'usb-Integrated_Camera-video-index1').symlink_to(meta)
    assert camera.camera_path(-1, tmp_path) == link
    assert camera.camera_path(3, tmp_path) == link
    assert camera.camera_path(5, tmp_path) is None


def test_lost_handle_released_and_stream_reopened_at_new_number(tmp_path, monkeypatch):
    old, new = tmp_path / 'video0', tmp_path / 'video2'
    old.touch()
    new.touch()
    device = tmp_path / 'stable'
    device.symlink_to(old)
    first, second = Mock(), Mock()
    image = np.zeros((480, 640, 3), dtype=np.uint8)
    smaller = np.zeros((240, 320, 3), dtype=np.uint8)
    first.read.side_effect = [(True, image), (False, None)]
    second.read.return_value = (True, smaller)
    open_device = Mock(side_effect=[first, second])
    monkeypatch.setattr(camera, 'camera_path', lambda _: device)
    monkeypatch.setattr(cv2, 'VideoCapture', open_device)
    stop = Mock()
    stop.is_set.return_value = stop.wait.return_value = False
    stream = camera.frames(-1, stop, Mock())
    assert next(stream) is image
    assert next(stream) is None
    first.release.assert_called_once()
    device.unlink()
    device.symlink_to(new)
    assert next(stream) is smaller
    assert open_device.call_args_list == [call(str(device), cv2.CAP_V4L2)] * 2
    first.set.assert_any_call(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
    second.set.assert_any_call(cv2.CAP_PROP_FRAME_WIDTH, 320)
    second.set.assert_any_call(cv2.CAP_PROP_FRAME_HEIGHT, 240)
    stream.close()
    second.release.assert_called_once()


def test_camera_appears_after_start_and_retry_stops_promptly(tmp_path, monkeypatch):
    device = tmp_path / 'video3'
    device.touch()
    monkeypatch.setattr(camera, 'camera_path', Mock(side_effect=[None, device]))
    busy = Mock()
    busy.isOpened.return_value = False
    monkeypatch.setattr(cv2, 'VideoCapture', Mock(return_value=busy))
    stop = Mock()
    stop.is_set.return_value = False
    stream = camera.frames(-1, stop, Mock())
    assert next(stream) is None
    cv2.VideoCapture.assert_not_called()
    assert next(stream) is None
    busy.release.assert_called_once()
    stop.is_set.return_value = True
    assert list(stream) == []
    cv2.VideoCapture.assert_called_once()
