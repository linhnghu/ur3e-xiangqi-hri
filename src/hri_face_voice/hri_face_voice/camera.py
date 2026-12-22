"""V4L2 frame capture that survives USB re-enumeration."""

from pathlib import Path

import cv2


def camera_path(index, dev=Path('/dev')):
    """Prefer a persistent path. A webcam can return at a new video number."""
    requested = dev / f'video{index}' if index >= 0 else None
    for directory in ('by-id', 'by-path'):
        for link in sorted((dev / 'v4l' / directory).glob('*-video-index0')):
            if link.exists() and (requested is None or link.resolve() == requested):
                return link
    if requested is not None:
        return requested if requested.exists() else None
    for device in sorted(dev.glob('video[0-9]*')):
        # USB webcams also expose metadata nodes which cannot stream pixels.
        node = Path('/sys/class/video4linux') / device.name / 'index'
        try:
            if node.read_text().strip() == '0':
                return device
        except OSError:
            continue
    return None


def frames(index, stop, logger):
    """Yield None during outages. Retry the same camera, never retain a stale handle."""
    path = None
    width, height = 640, 480
    while not stop.is_set():
        path = path or camera_path(index)
        device = str(path) if path else (f'/dev/video{index}' if index >= 0 else 'webcam')
        camera = None
        try:
            if path and path.exists():
                camera = cv2.VideoCapture(str(path), cv2.CAP_V4L2)
                if camera.isOpened():
                    # Avoid uncompressed USB traffic. Unsupported settings are optional.
                    camera.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
                    camera.set(cv2.CAP_PROP_FRAME_WIDTH, width)
                    camera.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
                    camera.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                    first = True
                    while not stop.is_set():
                        ok, frame = camera.read()
                        if not ok or frame is None or stop.is_set():
                            # The face detector already resizes to 320 pixels.
                            # Reduce USB traffic after a frame loss.
                            width, height = 320, 240
                            break
                        if first:
                            h, w = frame.shape[:2]
                            logger.info(f'Webcam {path.resolve()} đã có hình {w}×{h}')
                            first = False
                        yield frame
                        if stop.wait(0.10):
                            return
        except (OSError, cv2.error) as exc:
            logger.warning(f'Lỗi webcam {device} · {exc}', throttle_duration_sec=10.0)
        finally:
            if camera is not None:
                camera.release()
        if stop.is_set():
            return
        logger.warning(f'Không nhận được hình từ {device}. Đang kết nối lại.', throttle_duration_sec=5.0)
        yield None
        stop.wait(1.0)
