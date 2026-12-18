"""Extract an amount associated with a deposit label using Tesseract."""
import argparse
import re
import subprocess
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

LABEL = re.compile(r"\b(?:deposit(?:\s+amount)?|jumlah\s+deposit|amaun\s+deposit)\b", re.I)
CURRENCY = r"(?:RM|MYR)"
NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2}"
HEADER = re.compile(r"\b(?:amount|jumlah|amaun)\b", re.I)
CURRENCY_AMOUNT = re.compile(rf"{CURRENCY}\s*({NUMBER})(?![\w.,])", re.I)
AMOUNT = re.compile(rf"(?<![\w.,-])(?:{CURRENCY}\s*)?({NUMBER})(?![\w.,])", re.I)


def find_amount(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    amounts = set()
    for index, line in enumerate(lines):
        label = LABEL.search(line)
        if not label:
            continue
        tail = line[label.end():].lstrip(" :")
        hits = AMOUNT.findall(tail)
        if not hits and index + 1 < len(lines) and tail in ("", "RM", "MYR"):
            match = AMOUNT.fullmatch(lines[index + 1])
            hits = [match[1]] if match else []
        amounts.update(Decimal(hit.replace(",", "")) for hit in hits)
    if not amounts and any(LABEL.search(line) for line in lines):
        for index, line in enumerate(lines):
            if HEADER.search(line) and not LABEL.search(line):
                current = CURRENCY_AMOUNT.findall(line)
                following = lines[index + 1] if index + 1 < len(lines) else ""
                hits = current or CURRENCY_AMOUNT.findall(following)
                amounts.update(Decimal(hit.replace(",", "")) for hit in hits)
    if len(amounts) != 1:
        raise ValueError(f"Expected one unambiguous deposit amount, found {len(amounts)}")
    return amounts.pop()


def extract(path, language):
    from PIL import Image, ImageOps

    with Image.open(path) as source:
        image = ImageOps.autocontrast(ImageOps.grayscale(ImageOps.exif_transpose(source)))
        if image.width < 1600:
            image = image.resize((1600, round(image.height * 1600 / image.width)))
    results = set()
    with TemporaryDirectory() as temp:
        candidate = Path(temp) / "receipt.png"
        image.save(candidate)
        for mode in ("4", "6", "11"):
            text = subprocess.run(
                ["tesseract", str(candidate), "stdout", "-l", language, "--psm", mode],
                capture_output=True, text=True, check=True, timeout=45,
            ).stdout
            try:
                cleaned = re.sub(r"(?<=\d)[.,]\s*(?=\d{2}\b(?![.,]\d))", ".", text)
                results.add(find_amount(cleaned))
            except ValueError as error:
                if "found 0" not in str(error):
                    raise
    if len(results) != 1:
        raise ValueError("Deposit amount could not be confirmed from OCR")
    return results.pop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--language", default="eng")
    args = parser.parse_args()
    try:
        print(f"{extract(args.image, args.language):.2f}")
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f"OCR failed: {error}\n")


if __name__ == "__main__":
    main()
