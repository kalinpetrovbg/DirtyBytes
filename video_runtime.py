from PIL import Image, ImageChops, ImageStat


VIDEO_EXTENSIONS = {
    ".mp4", ".mov", ".m4v", ".3gp", ".3g2", ".mkv", ".webm", ".avi",
    ".mpg", ".mpeg", ".ts", ".m2ts", ".mts", ".wmv", ".flv", ".ogv", ".vob",
}
VIDEO_FORMATS = "mov,matroska,avi,mpeg,mpegts,asf,flv,ogg"
VIDEO_INTERVALS = {"quick": 10, "balanced": 3, "deep": 1}


class VideoReadError(OSError):
    pass


def frame_image(frame):
    scale = min(1, 768 / max(frame.width, frame.height))
    image = frame.to_image(width=max(1, round(frame.width * scale)),
                           height=max(1, round(frame.height * scale)))
    rotation = frame.rotation % 360
    if rotation:
        image = image.rotate(rotation, resample=Image.Resampling.BILINEAR, expand=True)
    return image


def reject_external_stream(*_):
    raise VideoReadError("The video file references an external resource.")


def video_frames(path, stop, mode="balanced"):
    interval = VIDEO_INTERVALS[mode]
    try:
        import av
    except ImportError as error:
        raise RuntimeError("The video library is missing. Run Setup.cmd.") from error

    try:
        with path.open("rb") as handle, av.open(
            handle, mode="r", io_open=reject_external_stream,
            options={"format_whitelist": VIDEO_FORMATS, "protocol_whitelist": "file"},
        ) as container:
            stream = next((item for item in container.streams.video
                           if not item.disposition & av.stream.Disposition.attached_pic), None)
            if stream is None:
                raise VideoReadError("The file has no video stream.")

            cadence = 1 / float(stream.average_rate or stream.guessed_rate or 30)
            origin = None
            elapsed = -cadence
            next_sample = 0
            previous = None
            last_frame = sampled_frame = None
            for frame in container.decode(stream):
                if stop.is_set():
                    return
                last_frame = frame
                if frame.time is None:
                    elapsed += cadence
                else:
                    if origin is None:
                        origin = frame.time - (elapsed + cadence)
                    elapsed = max(elapsed, frame.time - origin)
                changed = False
                if mode != "quick":
                    thumbnail = frame.to_image(width=32, height=18)
                    if previous is not None:
                        diff = ImageChops.difference(previous, thumbnail)
                        changed = sum(ImageStat.Stat(diff).mean) / 3 >= 35
                    previous = thumbnail
                due = elapsed + 1e-6 >= next_sample
                if due:
                    next_sample = (int((elapsed + 1e-6) / interval) + 1) * interval
                if due or changed:
                    sampled_frame = frame
                    yield frame_image(frame)
            if stop.is_set():
                return
            if last_frame is None:
                raise VideoReadError("The video has no readable frames.")
            if last_frame is not sampled_frame:
                yield frame_image(last_frame)
    except av.error.FFmpegError as error:
        raise VideoReadError("The video cannot be decoded.") from error
