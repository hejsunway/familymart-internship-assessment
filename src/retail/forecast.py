"""Evaluate monthly sales models on rolling three-month holdouts."""
import argparse
import csv
import json
import math
from calendar import monthrange
from datetime import datetime
from pathlib import Path
from statistics import mean


def monthly_totals(rows, date_column, sales_column, date_format):
    totals = {}
    observed_days = {}
    for row in rows:
        date = datetime.strptime(str(row[date_column]).strip(), date_format)
        month = date.year * 12 + date.month - 1
        sales = float(str(row[sales_column]).replace(",", ""))
        if not math.isfinite(sales):
            raise ValueError("Sales must be finite")
        totals[month] = totals.get(month, 0) + sales
        observed_days.setdefault(month, set()).add(date.day)
    months = sorted(totals)
    if len(months) < 7:
        raise ValueError("Provide at least seven complete months")
    if months != list(range(months[0], months[-1] + 1)):
        raise ValueError("Input contains missing months. Resolve gaps before forecasting.")
    incomplete = [
        month_label(month) for month in months
        if len(observed_days[month]) != monthrange(month // 12, month % 12 + 1)[1]
    ]
    if incomplete:
        raise ValueError(f"Missing daily observations in: {', '.join(incomplete)}")
    return months, [totals[month] for month in months]


def month_label(month):
    year, index = divmod(month, 12)
    return f"{year:04}-{index + 1:02}"


def exponential_smoothing(values, alpha):
    level = values[0]
    for value in values[1:]:
        level += alpha * (value - level)
    return [level] * 3


def seasonal_growth(history):
    previous_year = sum(history[-24:-12])
    growth = sum(history[-12:]) / previous_year if previous_year > 0 else 1.0
    return [value * growth for value in history[-12:-9]]


def evaluate(values):
    models = {"last_month": lambda history: [history[-1]] * 3}
    for alpha in (0.2, 0.5, 0.8):
        models[f"ses_{alpha}"] = lambda history, alpha=alpha: exponential_smoothing(
            history, alpha
        )
    if len(values) >= 18:
        models["seasonal_naive"] = lambda history: history[-12:-9]
    if len(values) >= 30:
        models["seasonal_growth"] = seasonal_growth

    first_origin = 4
    if "seasonal_growth" in models:
        first_origin = 24
    elif "seasonal_naive" in models:
        first_origin = 12
    origins = list(range(len(values) - 3, first_origin - 1, -3))[:7][::-1]
    tuning_origins, final_origin = origins[:-1], origins[-1]
    if not tuning_origins:
        winner = "ses_0.5"
        tuning = None
    else:
        tuning = {name: score(model, values, tuning_origins) for name, model in models.items()}
        winner = min(tuning, key=lambda name: tuning[name]["mae"])
    holdout = {name: score(model, values, [final_origin]) for name, model in models.items()}
    fitted = models[winner]
    return winner, tuning, holdout, fitted(values[:final_origin]), fitted(values)


def score(model, values, origins):
    errors = [
        predicted - actual
        for origin in origins
        for predicted, actual in zip(model(values[:origin]), values[origin:origin + 3])
    ]
    return {
        "mae": mean(map(abs, errors)),
        "rmse": math.sqrt(mean(error ** 2 for error in errors)),
        "windows": len(origins),
    }


def read_rows(path, sheet):
    if path.suffix.lower() == ".xlsx":
        from openpyxl import load_workbook

        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            cells = (workbook[sheet] if sheet else workbook.active).values
            headers = next(cells)
            return [dict(zip(headers, row)) for row in cells if any(x is not None for x in row)]
        finally:
            workbook.close()
    with path.open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--date", default="Date")
    parser.add_argument("--sales", default="Sales")
    parser.add_argument("--date-format", default="%Y-%m-%d")
    parser.add_argument("--sheet")
    args = parser.parse_args()
    months, values = monthly_totals(
        read_rows(args.input, args.sheet), args.date, args.sales, args.date_format
    )
    model, validation, holdout, holdout_forecast, forecast = evaluate(values)
    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / "forecast.csv").open("w", newline="") as target:
        writer = csv.writer(target, lineterminator="\n")
        writer.writerow(["Month", "Forecast"])
        for month, prediction in enumerate(forecast, months[-1] + 1):
            writer.writerow([month_label(month), round(prediction, 2)])
    with (args.output / "holdout.csv").open("w", newline="") as target:
        writer = csv.writer(target, lineterminator="\n")
        writer.writerow(["Month", "Actual", "Forecast"])
        for month, actual, prediction in zip(months[-3:], values[-3:], holdout_forecast):
            writer.writerow([month_label(month), actual, round(prediction, 2)])
    metrics = {"model": model, "validation": validation, "holdout": holdout}
    (args.output / "metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")


if __name__ == "__main__":
    main()
