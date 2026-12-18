"""Extract an amount associated with a deposit label using Tesseract."""
import argparse
import re
import subprocess
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

TRANSACTION = re.compile(
    r"\b(?:record|rekod urusan)\s*[^\w\n]{1,5}\s*(deposit|transfer|withdrawal|pindahan|pengeluaran)\b",
    re.I,
)
DEPOSIT_FIELD = re.compile(r"^(?:deposit(?:\s+amount)?|(?:jumlah|amaun)\s+deposit)\b", re.I)
AMOUNT_HEADER = re.compile(r"^(?:amount|jumlah|amaun)(?:\W+(?:date|tarikh|time|masa)\b|\W*$)", re.I)
CURRENCY = r"(?:RM|MYR)"
NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2}"
TABLE_AMOUNT = re.compile(rf"^{CURRENCY}\s*({NUMBER})(?=\s|$)", re.I)
FIELD_AMOUNT = re.compile(rf"(?:{CURRENCY}\s*)?({NUMBER})", re.I)


class DepositOCRFailure(ValueError):
    pass


class ConflictingAmounts(DepositOCRFailure):
    pass


class NonDepositReceipt(DepositOCRFailure):
    pass


def find_amount(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    transactions = {
        index: match[1].casefold()
        for index, line in enumerate(lines) if (match := TRANSACTION.search(line))
    }
    kinds = set(transactions.values())
    if any(kind != "deposit" for kind in kinds):
        raise NonDepositReceipt("Transaction type is not a deposit")

    amounts = set()
    for index, line in enumerate(lines):
        following = lines[index + 1] if index + 1 < len(lines) else ""
        field = DEPOSIT_FIELD.match(line)
        if field:
            tail = line[field.end():].strip(" :")
            match = FIELD_AMOUNT.fullmatch(tail or following)
        elif AMOUNT_HEADER.match(line) and any(0 < index - row <= 5 for row in transactions):
            match = TABLE_AMOUNT.match(following)
        else:
            continue
        if match:
            amounts.add(Decimal(match[1].replace(",", "")))

    if len(amounts) > 1:
        raise ConflictingAmounts("Receipt has conflicting deposit amounts")
    if not amounts:
        raise DepositOCRFailure("Deposit amount field was not found")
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
            except (ConflictingAmounts, NonDepositReceipt):
                raise
            except DepositOCRFailure:
                continue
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
