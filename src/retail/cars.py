"""Track cars and count crossings of a finite line segment."""
import argparse
import hashlib
import json
import math
from pathlib import Path


class CrossingCounter:
    def __init__(self, start, end, *, fps, margin=5, max_gap_seconds=1.0):
        self.start = start
        self.end = end
        self.dx = end[0] - start[0]
        self.dy = end[1] - start[1]
        self.length = math.hypot(self.dx, self.dy)
        if not self.length:
            raise ValueError("Counting line requires two different points")
        self.margin = margin
        self.max_gap_frames = max(1, round(max_gap_seconds * fps))
        self.last = {}
        self.events = {}

    def observe(self, track, point, frame):
        if track in self.events:
            return
        x, y = point[0] - self.start[0], point[1] - self.start[1]
        distance = (self.dx * y - self.dy * x) / self.length
        if abs(distance) <= self.margin:
            return
        along = (self.dx * x + self.dy * y) / self.length
        previous = self.last.get(track)
        self.last[track] = distance, along, frame
        if previous is None:
            return
        old_distance, old_along, old_frame = previous
        if distance * old_distance < 0 and frame - old_frame <= self.max_gap_frames:
            fraction = old_distance / (old_distance - distance)
            intersection = old_along + fraction * (along - old_along)
            if 0 <= intersection <= self.length:
                self.events[track] = frame
                del self.last[track]


def load_review(path, video):
    review = json.loads(path.read_text())
    with video.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    if digest != review["sha256"]:
        raise ValueError("Review file belongs to a different source video")
    return review


def crossing_event(track, frame, fps, review):
    second = frame / fps
    event = {"track_id": track, "second": round(second, 3), "counted": True}
    for exclusion in review.get("exclude", []):
        if exclusion["start"] <= second <= exclusion["end"]:
            event.update(counted=False, reason=exclusion["reason"])
    return event


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--line", type=float, nargs=4, default=(0.5, 0.40, 0.5, 0.98),
                        metavar=("X1", "Y1", "X2", "Y2"))
    parser.add_argument("--review", type=Path, help="Clip-specific verified crossing exclusions")
    parser.add_argument("--weights", default="yolo11n.pt")
    args = parser.parse_args()
    if not all(0 <= value <= 1 for value in args.line):
        parser.error("--line coordinates must be fractions between 0 and 1")
    if args.output.suffix.lower() != ".mp4" or args.video.resolve() == args.output.resolve():
        parser.error("Choose a separate .mp4 output path")

    review = load_review(args.review, args.video) if args.review else {}

    import cv2
    from ultralytics import YOLO

    model = YOLO(args.weights)
    car_ids = [index for index, label in model.names.items() if label == "car"]
    if not car_ids:
        parser.error("Weights require a car class")
    capture = cv2.VideoCapture(str(args.video))
    writer = None
    try:
        fps = capture.get(cv2.CAP_PROP_FPS)
        valid, frame = capture.read()
        if not valid or not math.isfinite(fps) or fps <= 0:
            parser.error("Could not read video frames and frame rate")
        height, width = frame.shape[:2]
        x1, y1, x2, y2 = args.line
        start = round(x1 * (width - 1)), round(y1 * (height - 1))
        end = round(x2 * (width - 1)), round(y2 * (height - 1))
        counter = CrossingCounter(start, end, fps=fps)
        crossings = []
        args.output.parent.mkdir(parents=True, exist_ok=True)
        writer = cv2.VideoWriter(str(args.output), cv2.VideoWriter_fourcc(*"mp4v"),
                                 fps, (width, height))
        if not writer.isOpened():
            parser.error("Could not open MP4 output")
        frames = 0
        while valid:
            result = model.track(frame, persist=True, tracker="bytetrack.yaml",
                                 classes=car_ids, verbose=False)[0]
            boxes = result.boxes
            if boxes.id is not None:
                for track, box in zip(boxes.id.int().tolist(), boxes.xyxy.tolist()):
                    left, top, right, bottom = box
                    already_counted = track in counter.events
                    counter.observe(track, ((left + right) / 2, bottom), frames)
                    if not already_counted and track in counter.events:
                        crossings.append(crossing_event(track, frames, fps, review))
            image = result.plot()
            cv2.line(image, start, end, (0, 220, 255), 3)
            label = f"Cars: {sum(event['counted'] for event in crossings)}"
            font = cv2.FONT_HERSHEY_SIMPLEX
            scale = max(0.75, width / 1100)
            thickness = max(2, round(scale * 2))
            (text_width, text_height), baseline = cv2.getTextSize(label, font, scale, thickness)
            cv2.rectangle(image, (12, 12), (text_width + 36, text_height + baseline + 32),
                          (20, 20, 20), cv2.FILLED)
            cv2.putText(image, label, (24, text_height + 22), font, scale,
                        (255, 255, 255), thickness, cv2.LINE_AA)
            writer.write(image)
            frames += 1
            if frames % 120 == 0:
                counter.last = {
                    track: item for track, item in counter.last.items() if frames - item[2] <= counter.max_gap_frames
                }
            valid, frame = capture.read()
    finally:
        capture.release()
        if writer is not None:
            writer.release()
    total = sum(event["counted"] for event in crossings)
    metrics = {"total_car_count": total, "detector_crossing_count": len(crossings),
               "frames": frames, "fps": fps, "crossings": crossings}
    if review:
        reference = review["reference_count"]
        metrics["manual_reference_count"] = reference
        metrics["absolute_count_error"] = abs(total - reference)
        for exclusion in review.get("exclude", []):
            matches = sum(exclusion["start"] <= event["second"] <= exclusion["end"]
                          for event in crossings)
            if matches != 1:
                parser.exit(1, f"Expected one crossing in reviewed exclusion, found {matches}\n")
    args.output.with_suffix(".json").write_text(json.dumps(metrics, indent=2) + "\n")


if __name__ == "__main__":
    main()
