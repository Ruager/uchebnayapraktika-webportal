"""Оценка среднего и пиковой интенсивности HTTP-запросов веб-портала."""

from __future__ import annotations

import argparse
import json
import math


SECONDS_PER_DAY = 86_400


def estimate(daily_users: int, requests_per_user: float, peak_factor: float, reserve: float) -> dict[str, float]:
    if daily_users <= 0 or requests_per_user <= 0 or peak_factor < 1 or reserve < 0:
        raise ValueError("users and requests must be positive; peak factor >= 1; reserve >= 0")
    daily_requests = daily_users * requests_per_user
    average_rps = daily_requests / SECONDS_PER_DAY
    peak_rps = average_rps * peak_factor
    design_rps = peak_rps * (1 + reserve)
    return {
        "daily_requests": daily_requests,
        "average_requests_per_second": average_rps,
        "peak_requests_per_second": peak_rps,
        "design_requests_per_second": design_rps,
        "design_requests_per_second_rounded_up": math.ceil(design_rps),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--users", type=int, default=20_000, help="active users per day (scenario input)")
    parser.add_argument("--requests-per-user", type=float, default=40, help="requests per active user per day")
    parser.add_argument("--peak-factor", type=float, default=5, help="ratio of peak to daily average")
    parser.add_argument("--reserve", type=float, default=0.30, help="capacity reserve as a fraction")
    args = parser.parse_args()
    try:
        result = estimate(args.users, args.requests_per_user, args.peak_factor, args.reserve)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
