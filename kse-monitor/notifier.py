import os
import time
import requests


def _retry_delay(resp, attempt: int, max_delay: float = 60.0) -> float:
    """Determine backoff seconds from Retry-After header or exponential default."""
    retry_after = resp.headers.get("Retry-After") if resp is not None else None
    if retry_after:
        try:
            delay = float(retry_after)
            if delay > 0:
                return min(delay, max_delay)
        except ValueError:
            pass
    # Exponential backoff: 5s, 15s, 30s (capped to max_delay)
    return min(5.0 * (3 ** attempt), 30.0, max_delay)


def send_ntfy_with_status(
    server: str,
    topic: str,
    title: str,
    message: str,
    priority: int = 3,
    tags: list = None,
    token: str = None,
    max_attempts: int = 4,
    max_429_attempts: int = 2,
) -> str:
    """Send a notification via ntfy.sh.

    Returns one of: 'ok', 'rate_limited', or 'failed'.
    """
    url = f"{server.rstrip('/')}/{topic}"
    headers = {
        "Title": title.encode("ascii", "replace").decode(),
        "Priority": str(priority),
        "Tags": ",".join(tags) if tags else "",
    }
    auth_token = (token if token is not None else os.environ.get("NTFY_TOKEN", "")).strip()
    if auth_token and "${" not in auth_token:
        headers["Authorization"] = f"Bearer {auth_token}"

    rate_limit_hits = 0

    for attempt in range(max_attempts):
        try:
            resp = requests.post(
                url,
                data=message.encode("utf-8"),
                headers=headers,
                timeout=30,
            )
            if resp.status_code == 429:
                rate_limit_hits += 1
                if rate_limit_hits < max_429_attempts and attempt < max_attempts - 1:
                    delay = _retry_delay(resp, attempt, max_delay=15.0)
                    print(
                        f"ntfy returned HTTP 429 "
                        f"(attempt {attempt + 1}/{max_attempts}); retrying in {delay:.0f}s..."
                    )
                    time.sleep(delay)
                    continue
                print(
                    f"ntfy rate-limited (HTTP 429) after {rate_limit_hits} "
                    f"attempt(s) on {server.rstrip('/')}"
                )
                return "rate_limited"

            if 500 <= resp.status_code < 600:
                if attempt < max_attempts - 1:
                    delay = _retry_delay(resp, attempt)
                    print(
                        f"ntfy returned HTTP {resp.status_code} "
                        f"(attempt {attempt + 1}/{max_attempts}); retrying in {delay:.0f}s..."
                    )
                    time.sleep(delay)
                    continue
            resp.raise_for_status()
            return "ok"
        except Exception as e:
            status = getattr(getattr(e, "response", None), "status_code", None)
            if status == 429:
                rate_limit_hits += 1
                if rate_limit_hits < max_429_attempts and attempt < max_attempts - 1:
                    delay = _retry_delay(getattr(e, "response", None), attempt, max_delay=15.0)
                    print(
                        f"ntfy returned HTTP 429 "
                        f"(attempt {attempt + 1}/{max_attempts}); retrying in {delay:.0f}s..."
                    )
                    time.sleep(delay)
                    continue
                print(
                    f"ntfy rate-limited (HTTP 429) after {rate_limit_hits} "
                    f"attempt(s) on {server.rstrip('/')}"
                )
                return "rate_limited"
            if attempt < max_attempts - 1:
                # Do not retry permanent 4xx errors other than 429
                if status is not None and 400 <= status < 500:
                    print(f"ntfy send failed: {e}")
                    return "failed"
                delay = _retry_delay(getattr(e, "response", None), attempt)
                print(
                    f"ntfy send error ({e}) "
                    f"(attempt {attempt + 1}/{max_attempts}); retrying in {delay:.0f}s..."
                )
                time.sleep(delay)
                continue
            print(f"ntfy send failed: {e}")
            return "failed"

    return "failed"


def send_ntfy(server: str, topic: str, title: str, message: str,
              priority: int = 3, tags: list = None, token: str = None,
              max_attempts: int = 4) -> bool:
    """Send a notification via ntfy.sh with retry/backoff and optional Bearer auth."""
    return (
        send_ntfy_with_status(
            server,
            topic,
            title,
            message,
            priority=priority,
            tags=tags,
            token=token,
            max_attempts=max_attempts,
        )
        == "ok"
    )


def _fmt_price(val) -> str:
    return f"{val:,.2f}" if val is not None else "N/A"


def format_interval_update(data: dict, timestamp: str) -> tuple[str, str]:
    """Interval update. Returns (title, body)."""
    lines = [f"\U0001f4ca KSE Market Update \u2014 {timestamp}", ""]

    kse = data["kse100"]
    if "error" in kse:
        lines.append(f"\u26a0\ufe0f KSE 100: Error \u2014 {kse['error']}")
    else:
        kse_change = kse.get("change") if kse.get("change") is not None else 0
        kse_pct = kse.get("change_pct") if kse.get("change_pct") is not None else 0
        arrow = "\U0001f7e2" if kse_change >= 0 else "\U0001f534"
        lines.append("\U0001f4c8 KSE 100 Index")
        lines.append(
            f"  {arrow} Price: {_fmt_price(kse.get('price'))} | "
            f"Change: {kse_change:+.2f} ({kse_pct:+.2f}%)"
        )
        if kse.get("volume"):
            lines.append(f"  \U0001f4ca Volume: {kse['volume']:,}")
        if kse.get("high") is not None and kse.get("low") is not None:
            lines.append(
                f"  \u2b06\ufe0f High: {kse['high']:,.2f} | "
                f"\u2b07\ufe0f Low: {kse['low']:,.2f}"
            )
        lines.append("")

    if data["stocks"]:
        lines.append("\U0001f4c9 Your Stocks")
        for s in data["stocks"]:
            if "error" in s:
                lines.append(f"  \u26a0\ufe0f {s['name']} ({s['symbol']}): {s['error']}")
            else:
                chg = s.get("change") if s.get("change") is not None else 0
                pct = s.get("change_pct") if s.get("change_pct") is not None else 0
                arrow = "\U0001f7e2" if chg >= 0 else "\U0001f534"
                sign = "+" if chg >= 0 else ""
                lines.append(
                    f"  {arrow} {s['name']} ({s['symbol']}): "
                    f"{_fmt_price(s.get('price'))} | {sign}{chg:.2f} ({sign}{pct:.2f}%)"
                )
                if s.get("high") is not None or s.get("low") is not None:
                    lines.append(
                        f"    \u2b06\ufe0f High: {_fmt_price(s.get('high'))} | "
                        f"\u2b07\ufe0f Low: {_fmt_price(s.get('low'))}"
                    )
        lines.append("")

    title = f"KSE Market Update \u2014 {timestamp}"
    return title, "\n".join(lines)


def format_eod_summary(data: dict, timestamp: str,
                       label: str = "EOD") -> tuple[str, str]:
    """End-of-session summary. Returns (title, body).
    label: 'EOD' for final close, 'Midday' for Friday Jumma break.
    """
    emoji = "\U0001f3c1" if label == "EOD" else "\U0001f55b"
    lines = [f"{emoji} {label} Summary \u2014 {timestamp}", ""]

    kse = data["kse100"]
    if "error" in kse:
        lines.append(f"\u26a0\ufe0f KSE 100: Error \u2014 {kse['error']}")
    else:
        kse_change = kse.get("change") if kse.get("change") is not None else 0
        kse_pct = kse.get("change_pct") if kse.get("change_pct") is not None else 0
        lines.append(f"\U0001f4c8 KSE 100 Index \u2014 {label}")
        lines.append(f"  \U0001f4ca Close: {_fmt_price(kse.get('price'))}")
        lines.append(f"  Change: {kse_change:+.2f} ({kse_pct:+.2f}%)")
        if kse.get("volume"):
            lines.append(f"  \U0001f4ca Volume: {kse['volume']:,}")
        if kse.get("high") is not None and kse.get("low") is not None:
            lines.append(
                f"  \u2b06\ufe0f Day High: {kse['high']:,.2f} | "
                f"\u2b07\ufe0f Day Low: {kse['low']:,.2f}"
            )
        lines.append("")

    if data["stocks"]:
        lines.append(f"\U0001f4c9 Your Portfolio \u2014 {label}")
        lines.append("")
        gainers = [s for s in data["stocks"]
                   if "error" not in s and (s.get("change") or 0) > 0]
        losers = [s for s in data["stocks"]
                  if "error" not in s and (s.get("change") or 0) < 0]

        for s in data["stocks"]:
            if "error" in s:
                lines.append(
                    f"  \u26a0\ufe0f {s['name']} ({s['symbol']}): {s['error']}"
                )
            else:
                chg = s.get("change") if s.get("change") is not None else 0
                pct = s.get("change_pct") if s.get("change_pct") is not None else 0
                arrow = "\U0001f7e2" if chg >= 0 else "\U0001f534"
                sign = "+" if chg >= 0 else ""
                lines.append(
                    f"  {arrow} {s['name']} ({s['symbol']}): "
                    f"{_fmt_price(s.get('price'))} | {sign}{chg:.2f} ({sign}{pct:.2f}%)"
                )
                if s.get("high") is not None or s.get("low") is not None:
                    vol = f" | \U0001f4ca Vol: {s['volume']:,}" if s.get("volume") else ""
                    lines.append(
                        f"    \u2b06\ufe0f High: {_fmt_price(s.get('high'))} | "
                        f"\u2b07\ufe0f Low: {_fmt_price(s.get('low'))}{vol}"
                    )
        lines.append("")
        lines.append(
            f"\U0001f4ca Summary: {len(gainers)} gainers | {len(losers)} losers"
        )

    lines.append("")
    lines.append("\U0001f305 See you next session! \U0001f4c8")

    title = f"KSE {label} Summary \u2014 {timestamp}"
    return title, "\n".join(lines)
