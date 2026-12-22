"""Probe the configured support AI using synthetic data, without touching the database."""
import asyncio
import logging

from app.services.support import generate_answer


async def check() -> int:
    # Run the same prompt, curated policy lookup and provider request as chat.
    _, mode, _ = await generate_answer(
        "My fictional UPI payment of INR 10 failed. What information should I provide?",
        [],
        False,
    )
    if mode == "ai_intake":
        print("PASS: The configured support AI generated a response.")
        return 0
    print("FAIL: Support AI returned guided intake. See the warning for the cause.")
    return 1


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
    raise SystemExit(asyncio.run(check()))
