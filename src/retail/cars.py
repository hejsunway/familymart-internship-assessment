"""Track cars and count crossings of a finite line segment."""
import argparse
import json
import math
from pathlib import Path


class CrossingCounter:
    def __init__(self, start, end, margin=5):
        self.start = start
        self.end = end
        self.dx = end[0] - start[0]
        self.dy = end[1] - start[1]
        self.length = math.hypot(self.dx, self.dy)
        if not self.length:
            raise ValueError("Counting line requires two different points")
        self.margin = margin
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
        if distance * old_distance < 0 and frame - old_frame <= 30:
            fraction = old_distance / (old_distance - distance)
            intersection = old_along + fraction * (along - old_along)
            if 0 <= intersection <= self.length:
                self.events[track] = frame
                del self.last[track]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--line", type=float, nargs=4, default=(0.5, 0.40, 0.5, 0.98),
                        metavar=("X1", "Y1", "X2", "Y2"))
    parser.add_argument("--weights", default="yolo11n.pt")
    args = parser.parse_args()
    if not all(0 <= value <= 1 for value in args.line):
        parser.error("--line coordinates must be fractions between 0 and 1")
    if args.output.suffix.lower() != ".mp4" or args.video.resolve() == args.output.resolve():
        parser.error("Choose a separate .mp4 output path")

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
        counter = CrossingCounter(start, end)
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
                    counter.observe(track, ((left + right) / 2, bottom), frames)
            image = result.plot()
            cv2.line(image, start, end, (0, 220, 255), 3)
            cv2.putText(image, f"Cars: {len(counter.events)}", (16, 40),
                        cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 220, 255), 2)
            writer.write(image)
            frames += 1
            if frames % 120 == 0:
                counter.last = {
                    track: item for track, item in counter.last.items() if frames - item[2] <= 30
                }
            valid, frame = capture.read()
    finally:
        capture.release()
        if writer is not None:
            writer.release()
    metrics = {"total_car_count": len(counter.events), "frames": frames, "fps": fps,
               "crossings": [{"track_id": track, "second": round(frame / fps, 3)}
                             for track, frame in counter.events.items()]}
    args.output.with_suffix(".json").write_text(json.dumps(metrics, indent=2) + "\n")


if __name__ == "__main__":
    main()
