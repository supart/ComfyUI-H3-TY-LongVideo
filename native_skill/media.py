import math

from comfy_api.latest._input_impl.video_types import conformed_frame_indices


def normalize_video_frames(frames, fps=24.0):
    """Preserve source timing in the native text generator's 24 FPS IMAGE input."""
    fps = float(fps)
    if not math.isfinite(fps) or fps <= 0:
        raise ValueError("Video FPS must be a finite positive number.")
    if frames.ndim != 4 or frames.shape[0] == 0:
        raise ValueError("Video frames must be a non-empty IMAGE batch.")
    if fps == 24.0:
        return frames
    return frames[conformed_frame_indices(frames.shape[0], fps, 24)]
